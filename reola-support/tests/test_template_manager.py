"""
Tests for server/template_manager.py — the built-in local template catalog,
applying a built-in template (including the unknown-key error path), 3rd-
party import (SSRF-guard rejection + the official/third_party trust
boundary), revert, and update_available()'s permanently-False behavior now
that there's no remote catalog to diff against. Modeled on
tests/test_license_manager.py's monkeypatch + asyncio.run pattern. Also
includes a source-level regression test for widget.js's base/skin <style>
append order (no JS test harness exists in this repo).
"""
import asyncio
import hashlib
import pathlib

import pytest

from server import database as db
from server import template_manager as tm
from server.builtin_templates import BUILTIN_TEMPLATES


def _fake_target(url="http://93.184.216.34/theme.css", host="example.com"):
    return tm.ssrf_guard.SafeTarget(url=url, host_header=host, sni_hostname=None)


async def _async_target(url):
    return _fake_target()


class _FakeStreamCtx:
    def __init__(self, resp=None, raise_exc=None):
        self._resp = resp
        self._raise_exc = raise_exc

    async def __aenter__(self):
        if self._raise_exc:
            raise self._raise_exc
        return self._resp

    async def __aexit__(self, *a):
        return False


class _FakeStreamResp:
    def __init__(self, body: bytes, encoding="utf-8"):
        self._body = body
        self.encoding = encoding

    def raise_for_status(self):
        pass

    async def aiter_bytes(self):
        yield self._body


class _FakeStreamClient:
    """Fake httpx.AsyncClient supporting only the .stream() call template_manager
    actually uses for URL-fetch imports."""

    def __init__(self, resp=None, raise_exc=None):
        self._resp = resp
        self._raise_exc = raise_exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, headers=None, extensions=None):
        return _FakeStreamCtx(self._resp, self._raise_exc)


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledTemplate.delete().execute()
    yield
    db.InstalledTemplate.delete().execute()


# ── get_catalog: built-in local data, no network involved ───────────────────

def test_get_catalog_returns_all_eleven_builtin_templates():
    result = asyncio.run(tm.get_catalog())
    assert len(result["templates"]) == 11
    assert result["templates"] == BUILTIN_TEMPLATES


def test_get_catalog_includes_expected_keys():
    result = asyncio.run(tm.get_catalog())
    keys = {t["key"] for t in result["templates"]}
    assert keys == {
        "classic", "modern-beyaz", "midnight", "sunrise-gradient", "minimal-mono",
        "bubblegum", "corporate-navy", "forest", "neon-cyber", "soft-sand", "royal-plum",
    }


def test_get_catalog_entries_have_preview_image_url():
    result = asyncio.run(tm.get_catalog())
    by_key = {t["key"]: t["preview_image_url"] for t in result["templates"]}
    assert by_key["midnight"] == "/static/template-previews/midnight.svg"


def test_get_catalog_force_refresh_still_returns_same_data():
    """force_refresh is a no-op now (kept only for call-site compatibility)
    since there's no cache to bypass."""
    result = asyncio.run(tm.get_catalog(force_refresh=True))
    assert len(result["templates"]) == 11


# ── get_installed ─────────────────────────────────────────────────────────────

def test_get_installed_none_when_no_row():
    assert tm.get_installed() is None


def test_get_installed_includes_widget_and_admin_css():
    db.InstalledTemplate.create(
        template_key="midnight", name="Midnight", source="official",
        widget_css=".widget{color:red}", admin_css=":root{--x:1}",
    )
    installed = tm.get_installed()
    assert installed["widget_css"] == ".widget{color:red}"
    assert installed["admin_css"] == ":root{--x:1}"


def test_get_installed_includes_widget_and_admin_js():
    db.InstalledTemplate.create(
        template_key="midnight", name="Midnight", source="official",
        widget_js="console.log('w')", admin_js="console.log('a')",
    )
    installed = tm.get_installed()
    assert installed["widget_js"] == "console.log('w')"
    assert installed["admin_js"] == "console.log('a')"


# ── apply_template ────────────────────────────────────────────────────────────

def test_apply_template_success_writes_installed_row():
    result = asyncio.run(tm.apply_template("midnight"))
    assert result["template_key"] == "midnight"
    assert result["source"] == "official"
    assert result["is_paid"] is False
    assert result["version_label"] == "1.0"
    row = db.InstalledTemplate.select().first()
    assert row.template_key == "midnight"


def test_apply_template_writes_widget_and_admin_css_from_builtin_catalog():
    match = next(t for t in BUILTIN_TEMPLATES if t["key"] == "royal-plum")
    result = asyncio.run(tm.apply_template("royal-plum"))
    assert result["widget_css"] == match["widget_css"]
    assert result["admin_css"] == match["admin_css"]


def test_apply_template_sha256_matches_widget_plus_admin_css():
    match = next(t for t in BUILTIN_TEMPLATES if t["key"] == "forest")
    expected = hashlib.sha256((match["widget_css"] + match["admin_css"]).encode("utf-8")).hexdigest()
    result = asyncio.run(tm.apply_template("forest"))
    assert result["version_sha256"] == expected


def test_apply_template_classic_has_empty_css():
    result = asyncio.run(tm.apply_template("classic"))
    assert result["template_key"] == "classic"
    assert result["widget_css"] == ""
    assert result["admin_css"] == ""


def test_apply_template_unknown_key_raises():
    with pytest.raises(tm.TemplateError):
        asyncio.run(tm.apply_template("does-not-exist"))
    assert db.InstalledTemplate.select().count() == 0


def test_apply_template_unlock_key_argument_is_accepted_and_ignored():
    """Nothing is paid, so an unlock_key must never be required or even
    inspected -- it's accepted only for call-site compatibility with
    routes/admin/templates.py and TemplateApplyRequest."""
    result = asyncio.run(tm.apply_template("midnight", unlock_key="whatever"))
    assert result["template_key"] == "midnight"


# ── import_third_party ────────────────────────────────────────────────────────

def test_import_third_party_paste_writes_third_party_source():
    result = asyncio.run(tm.import_third_party(widget_css=".w{color:blue}", name="My Theme"))
    assert result["source"] == "third_party"
    assert result["widget_css"] == ".w{color:blue}"
    assert result["template_key"] == ""


def test_import_third_party_requires_some_content():
    with pytest.raises(tm.TemplateError):
        asyncio.run(tm.import_third_party())
    assert db.InstalledTemplate.select().count() == 0


def test_import_third_party_js_only_is_accepted():
    """JS-only paste (no CSS) must still count as "some content" -- the
    presence check must not silently require CSS."""
    result = asyncio.run(tm.import_third_party(widget_js="console.log(1)", name="Scripted"))
    assert result["source"] == "third_party"
    assert result["widget_js"] == "console.log(1)"


def test_import_third_party_writes_js_fields():
    result = asyncio.run(tm.import_third_party(
        widget_css=".w{}", widget_js="console.log('w')", admin_js="console.log('a')", name="x",
    ))
    assert result["widget_js"] == "console.log('w')"
    assert result["admin_js"] == "console.log('a')"


# ── zip package import ───────────────────────────────────────────────────────
# A 3rd-party import's content always travels as a single zip package, not as
# four separately-pasted fields -- _zip() builds one in memory per test.

def _zip(**members) -> bytes:
    import io as _io
    import zipfile as _zipfile
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w") as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_parse_template_zip_reads_all_four_members():
    parsed = tm.parse_template_zip(_zip(**{
        "widget.css": ".w{}", "admin.css": ".a{}", "widget.js": "1", "admin.js": "2",
    }))
    assert parsed == {"widget_css": ".w{}", "admin_css": ".a{}", "widget_js": "1", "admin_js": "2"}


def test_parse_template_zip_css_only_leaves_js_empty():
    parsed = tm.parse_template_zip(_zip(**{"widget.css": ".w{}"}))
    assert parsed["widget_css"] == ".w{}"
    assert parsed["widget_js"] == ""
    assert parsed["admin_js"] == ""


def test_parse_template_zip_rejects_non_zip():
    with pytest.raises(tm.TemplateError):
        tm.parse_template_zip(b"not a zip")


def test_parse_template_zip_rejects_empty_package():
    with pytest.raises(tm.TemplateError):
        tm.parse_template_zip(_zip(**{"readme.txt": "nothing recognized"}))


def test_parse_template_zip_rejects_oversized_member():
    too_big = "x" * (tm._TEMPLATE_CSS_MAX_CHARS + 1)
    with pytest.raises(tm.TemplateError):
        tm.parse_template_zip(_zip(**{"widget.css": too_big}))


def test_import_third_party_zip_writes_all_fields():
    zip_bytes = _zip(**{"widget.css": ".w{}", "admin.js": "console.log('a')"})
    result = asyncio.run(tm.import_third_party(zip_bytes=zip_bytes, name="Packaged"))
    assert result["source"] == "third_party"
    assert result["widget_css"] == ".w{}"
    assert result["admin_js"] == "console.log('a')"
    assert result["widget_js"] == ""


def test_import_third_party_zip_takes_priority_over_direct_kwargs():
    zip_bytes = _zip(**{"widget.css": "from-zip"})
    result = asyncio.run(tm.import_third_party(zip_bytes=zip_bytes, widget_css="from-kwarg", name="x"))
    assert result["widget_css"] == "from-zip"


def test_import_third_party_url_fetch_success(monkeypatch):
    resp = _FakeStreamResp(b".w{color:green}")
    monkeypatch.setattr(tm.httpx, "AsyncClient", lambda timeout=10: _FakeStreamClient(resp=resp))
    monkeypatch.setattr(tm.ssrf_guard, "build_safe_target", _async_target)
    result = asyncio.run(tm.import_third_party(source_url="https://example.com/theme.css"))
    assert result["source"] == "third_party"
    assert result["widget_css"] == ".w{color:green}"


def test_import_third_party_ssrf_blocked_url_rejected(monkeypatch):
    async def _async_none(url):
        return None

    monkeypatch.setattr(tm.ssrf_guard, "build_safe_target", _async_none)
    with pytest.raises(tm.TemplateError):
        asyncio.run(tm.import_third_party(source_url="http://127.0.0.1/x"))
    assert db.InstalledTemplate.select().count() == 0


def test_import_third_party_url_fetch_failure_raises_template_error(monkeypatch):
    monkeypatch.setattr(
        tm.httpx, "AsyncClient",
        lambda timeout=10: _FakeStreamClient(raise_exc=RuntimeError("timeout")),
    )
    monkeypatch.setattr(tm.ssrf_guard, "build_safe_target", _async_target)
    with pytest.raises(tm.TemplateError):
        asyncio.run(tm.import_third_party(source_url="https://example.com/theme.css"))


def test_import_third_party_url_fetch_too_large_rejected(monkeypatch):
    """The 200KB cap applies to URL-fetched content too, not just the
    Pydantic-validated pasted-CSS fields -- a URL can't be used to bypass it
    and stream an unbounded body into memory."""
    big_body = b"a" * (tm._MAX_IMPORT_FETCH_BYTES + 1)
    monkeypatch.setattr(
        tm.httpx, "AsyncClient",
        lambda timeout=10: _FakeStreamClient(resp=_FakeStreamResp(big_body)),
    )
    monkeypatch.setattr(tm.ssrf_guard, "build_safe_target", _async_target)
    with pytest.raises(tm.TemplateError):
        asyncio.run(tm.import_third_party(source_url="https://example.com/theme.css"))
    assert db.InstalledTemplate.select().count() == 0


def test_import_third_party_url_fetch_dials_pinned_ip_with_host_and_sni(monkeypatch):
    """Pins the actual fix: the request must go to build_safe_target's pinned
    IP/URL with the original hostname carried via Host header + SNI -- not
    back to the raw, re-resolvable source URL."""
    captured = {}

    class _CapturingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url, headers=None, extensions=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["extensions"] = extensions
            return _FakeStreamCtx(_FakeStreamResp(b".w{}"))

    async def _target(url):
        return tm.ssrf_guard.SafeTarget(
            url="https://93.184.216.34:443/theme.css",
            host_header="example.com",
            sni_hostname="example.com",
        )

    monkeypatch.setattr(tm.httpx, "AsyncClient", lambda timeout=10: _CapturingClient())
    monkeypatch.setattr(tm.ssrf_guard, "build_safe_target", _target)
    asyncio.run(tm.import_third_party(source_url="https://example.com/theme.css"))
    assert captured["url"] == "https://93.184.216.34:443/theme.css"
    assert captured["headers"]["Host"] == "example.com"
    assert captured["extensions"]["sni_hostname"] == "example.com"


def test_import_third_party_never_writes_official_source():
    """No parameter combination can produce source='official' -- this is the
    trust boundary the marketplace UI's badges/warnings are built on."""
    asyncio.run(tm.import_third_party(widget_css=".x{}", admin_css=".y{}", name="x"))
    row = db.InstalledTemplate.select().first()
    assert row.source == "third_party"


# ── revert_to_default ─────────────────────────────────────────────────────────

def test_revert_to_default_removes_row():
    db.InstalledTemplate.create(template_key="midnight", name="Midnight", source="official")
    tm.revert_to_default()
    assert db.InstalledTemplate.select().count() == 0


def test_revert_to_default_noop_when_nothing_installed():
    tm.revert_to_default()  # must not raise
    assert db.InstalledTemplate.select().count() == 0


# ── update_available ──────────────────────────────────────────────────────────
# Static local data has no separate upstream version to drift behind, so
# this is always False now regardless of what's installed.

def test_update_available_always_false():
    assert tm.update_available() is False
    db.InstalledTemplate.create(template_key="midnight", name="Midnight", source="official", version_sha256="abc")
    assert tm.update_available() is False


# ── singleton invariant ───────────────────────────────────────────────────────

def test_installed_template_stays_singleton_across_repeated_calls():
    asyncio.run(tm.apply_template("midnight"))
    asyncio.run(tm.apply_template("sunrise-gradient"))
    asyncio.run(tm.import_third_party(widget_css=".b{}", name="Custom"))
    asyncio.run(tm.apply_template("forest"))
    assert db.InstalledTemplate.select().count() == 1


# ── widget.js: base structural style must be appended before the skin ──────

def test_widget_base_style_appended_before_template_skin_style():
    """The base structural <style> must hit document.head strictly before
    the #st-template-skin tag, so a template's rules (appended second) win
    over the base's same-selector rules by CSS cascade order alone, with no
    !important needed anywhere in the base stylesheet."""
    widget_js = (pathlib.Path(__file__).resolve().parent.parent / "server" / "static" / "widget.js").read_text()
    base_append_idx = widget_js.index("document.head.appendChild(style);")
    skin_create_idx = widget_js.index('var templateSkinStyle = document.createElement("style");')
    skin_append_idx = widget_js.index("document.head.appendChild(templateSkinStyle);")
    assert base_append_idx < skin_create_idx < skin_append_idx
