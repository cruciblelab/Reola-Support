"""Customer-side widget-template system: a built-in local catalog (see
server/builtin_templates.py) an admin browses and applies, plus importing a
3rd-party template pasted/uploaded/fetched in directly.

Used to be a marketplace that fetched its catalog and paid content over
HTTP from reola_license_server (TTL + Setting-blob + Redis-version-stamp
caching, unlock-key redemption, etc.) -- that entire fetch/cache layer is
gone now that the catalog is plain local Python data with no paid tier.
The 3rd-party import path is unaffected: it was always locally-driven
(an admin pasting/uploading/pointing at a URL), never license-server
dependent.
"""
from __future__ import annotations
import io
import hashlib
import zipfile
import httpx

from .clock import utcnow
from . import ssrf_guard
from .builtin_templates import BUILTIN_TEMPLATES

_MAX_IMPORT_FETCH_BYTES = 200_000  # matches the Pydantic cap on pasted CSS

# A 3rd-party import's content always travels as a single zip package rather
# than as four separately-pasted fields (see import_third_party() below) --
# these caps are tighter than the license-server admin's equivalent used to
# have on purpose: this content comes from whatever the importing admin
# points it at, not from an already-authenticated license-server admin, so
# it's held to the same per-field limits the old pasted-text fields enforced.
TEMPLATE_ZIP_MAX_BYTES = 1 * 1024 * 1024
_TEMPLATE_CSS_MAX_CHARS = 200_000
_TEMPLATE_JS_MAX_CHARS = 100_000
_TEMPLATE_ZIP_MEMBERS = {
    "widget.css": ("widget_css", _TEMPLATE_CSS_MAX_CHARS),
    "admin.css": ("admin_css", _TEMPLATE_CSS_MAX_CHARS),
    "widget.js": ("widget_js", _TEMPLATE_JS_MAX_CHARS),
    "admin.js": ("admin_js", _TEMPLATE_JS_MAX_CHARS),
}


class TemplateError(ValueError):
    pass


def parse_template_zip(data: bytes) -> dict:
    """Reads a 3rd-party template package (.zip) in memory and returns
    {"widget_css", "admin_css", "widget_js", "admin_js"} (each "" if that
    member wasn't in the archive). Fixed-member-name approach, tighter
    per-field caps since this content comes from whatever the importing
    admin points it at, not an already-authenticated license-server admin."""
    if len(data) > TEMPLATE_ZIP_MAX_BYTES:
        raise TemplateError(f"Package exceeds the {TEMPLATE_ZIP_MAX_BYTES // (1024 * 1024)}MB upload limit")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise TemplateError("Not a valid zip archive")

    result = {"widget_css": "", "admin_css": "", "widget_js": "", "admin_js": ""}
    found_any = False
    with zf:
        by_basename = {}
        for info in zf.infolist():
            if info.is_dir():
                continue
            basename = info.filename.rsplit("/", 1)[-1].lower()
            if basename in _TEMPLATE_ZIP_MEMBERS and basename not in by_basename:
                by_basename[basename] = info
        for basename, (field, max_chars) in _TEMPLATE_ZIP_MEMBERS.items():
            info = by_basename.get(basename)
            if not info:
                continue
            if info.file_size > max_chars * 4:
                raise TemplateError(f"{basename} inside the package exceeds the size limit")
            content = zf.read(info).decode("utf-8", errors="replace")
            if len(content) > max_chars:
                raise TemplateError(f"{basename} inside the package exceeds the {max_chars} character limit")
            result[field] = content
            found_any = True

    if not found_any:
        raise TemplateError(
            "The package didn't contain any of widget.css, admin.css, widget.js, admin.js"
        )
    return result


async def get_catalog(force_refresh: bool = False) -> dict:
    """The built-in template catalog. Kept async (and force_refresh, unused,
    for signature compatibility with callers) since it used to be a network
    fetch -- it's just static local data now, so there's nothing to cache
    or fail."""
    return {"templates": BUILTIN_TEMPLATES}


def get_installed() -> dict | None:
    """The single currently-applied template, or None if the instance is
    still on the built-in default (no row ever written)."""
    from .database import InstalledTemplate
    row = InstalledTemplate.select().first()
    if not row:
        return None
    return {
        "template_key": row.template_key,
        "name": row.name,
        "source": row.source,
        "is_paid": row.is_paid,
        "version_label": row.version_label,
        "version_sha256": row.version_sha256,
        "widget_css": row.widget_css,
        "admin_css": row.admin_css,
        "widget_js": row.widget_js,
        "admin_js": row.admin_js,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
    }


def _replace_installed(**fields) -> None:
    from .database import InstalledTemplate, database
    with database.atomic():
        InstalledTemplate.delete().execute()
        InstalledTemplate.create(applied_at=utcnow(), **fields)


async def _broadcast_template_changed() -> None:
    from .ws_manager import manager as _ws_manager
    installed = get_installed() or {}
    await _ws_manager.broadcast_to_agents({
        "type": "template_changed",
        "installed": installed,
        "config": {
            "template_key": installed.get("template_key", ""),
            "template_admin_css": installed.get("admin_css", ""),
            "template_admin_js": installed.get("admin_js", ""),
        },
    })
    await _ws_manager.broadcast_to_visitors({
        "type": "template_changed",
        "config": {
            "template_key": installed.get("template_key", ""),
            "template_widget_css": installed.get("widget_css", ""),
            "template_widget_js": installed.get("widget_js", ""),
        },
    })


async def apply_template(key: str, unlock_key: str = "") -> dict:
    """Look `key` up in the built-in catalog and make it the installed
    template. unlock_key is accepted-and-ignored for call-site compatibility
    (routes/admin/templates.py and TemplateApplyRequest still pass it) --
    there is no paid tier, so nothing is ever actually locked."""
    match = next((t for t in BUILTIN_TEMPLATES if t["key"] == key), None)
    if match is None:
        raise TemplateError(f"Unknown template: {key}")

    _replace_installed(
        template_key=match["key"],
        name=match["name"],
        source="official",
        is_paid=False,
        version_label="1.0",
        version_sha256=hashlib.sha256(
            (match["widget_css"] + match["admin_css"]).encode("utf-8")
        ).hexdigest(),
        widget_css=match["widget_css"] or "",
        admin_css=match["admin_css"] or "",
        widget_js="",
        admin_js="",
    )
    await _broadcast_template_changed()
    return get_installed()


async def _fetch_capped_text(client: httpx.AsyncClient, url: str, headers: dict, extensions: dict) -> str:
    """Stream the response so an oversized body is rejected mid-download
    rather than after it's already been buffered in memory — the same cap
    (_MAX_IMPORT_FETCH_BYTES) the Pydantic schema enforces on pasted CSS, but
    that schema never sees content fetched live from a URL."""
    async with client.stream("GET", url, headers=headers, extensions=extensions) as resp:
        resp.raise_for_status()
        chunks = []
        total = 0
        async for chunk in resp.aiter_bytes():
            total += len(chunk)
            if total > _MAX_IMPORT_FETCH_BYTES:
                raise TemplateError("That URL's response is too large (max 200KB).")
            chunks.append(chunk)
        return b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")


async def import_third_party(*, source_url: str = "", zip_bytes: bytes = b"", widget_css: str = "",
                              admin_css: str = "", widget_js: str = "", admin_js: str = "", name: str = "") -> dict:
    """Install an admin-supplied template that did NOT come from the built-in
    catalog. Always writes source="third_party" — there is no parameter here
    that can produce "official", which is the trust boundary the import
    warning/badges in the admin UI are built on.

    zip_bytes is the primary path (the admin UI's "Upload Package" tab): a
    template's content travels together as one package, not four separately
    pasted fields, so when a zip is given it's parsed and its members take
    priority over any of the four content kwargs passed alongside it. The
    plain widget_css/admin_css/widget_js/admin_js kwargs still exist for
    callers that already have parsed content in hand (tests, and the
    source_url path below, which is CSS-only by construction -- there's no
    code path where a 3rd party's URL can inject JS without the admin
    explicitly uploading a package with it)."""
    source_url = (source_url or "").strip()
    widget_css = widget_css or ""
    admin_css = admin_css or ""
    widget_js = widget_js or ""
    admin_js = admin_js or ""

    if zip_bytes:
        parsed = parse_template_zip(zip_bytes)
        widget_css = parsed["widget_css"]
        admin_css = parsed["admin_css"]
        widget_js = parsed["widget_js"]
        admin_js = parsed["admin_js"]
    elif source_url:
        # build_safe_target (not the simpler url_is_safe) pins the fetch to the
        # exact IP that was validated, so a host that flips its DNS answer
        # between the check and the request (DNS rebinding) can't slip an
        # internal address past the guard.
        target = await ssrf_guard.build_safe_target(source_url)
        if target is None:
            raise TemplateError(
                "That URL can't be used — it resolves to a private, loopback, "
                "or otherwise disallowed address."
            )
        headers = {"Host": target.host_header} if target.host_header else {}
        extensions = {"sni_hostname": target.sni_hostname} if target.sni_hostname else {}
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                widget_css = await _fetch_capped_text(client, target.url, headers, extensions)
        except TemplateError:
            raise
        except Exception as e:
            raise TemplateError(f"Could not fetch CSS from that URL: {e}")

    if not widget_css.strip() and not admin_css.strip() and not widget_js.strip() and not admin_js.strip():
        raise TemplateError("Provide a source URL, or upload a template package (.zip).")

    _replace_installed(
        template_key="",
        name=(name or "").strip() or "Custom template",
        source="third_party",
        is_paid=False,
        version_label="",
        version_sha256=hashlib.sha256((widget_css + admin_css + widget_js + admin_js).encode("utf-8")).hexdigest(),
        widget_css=widget_css,
        admin_css=admin_css,
        widget_js=widget_js,
        admin_js=admin_js,
    )
    await _broadcast_template_changed()
    return get_installed()


def revert_to_default() -> None:
    """Drop the installed-template row entirely — the widget/admin fall back
    to their built-in (Classic-equivalent, zero-CSS-diff) baseline look."""
    from .database import InstalledTemplate
    InstalledTemplate.delete().execute()


def update_available() -> bool:
    """Always False: the catalog is static local Python data shipped with
    the product itself, so there is no separate upstream version for an
    installed official template to ever drift behind."""
    return False
