"""Customer-side language-pack overrides: importing a 3rd-party translation
pack pasted in directly by an admin, and merging it over the product's
built-in locale files.

There used to be a marketplace here (catalog caching, applying an official
pack fetched from reola_license_server) mirroring template_manager.py's
shape -- that's gone now. German shipped as one of the marketplace's two
stock packs; it's now just a normal built-in locale file
(server/static/locales/de.json), the same as English and Turkish, so there
is no more "official pack" concept left to apply. The 3rd-party import path
is unaffected: it was always a locally-pasted admin action, never
license-server dependent.
"""
from __future__ import annotations
import json
import hashlib

from .clock import utcnow


class LanguageError(ValueError):
    pass


def get_installed() -> dict | None:
    """The single currently-applied language pack override, or None if the
    instance is still on its built-in locale files with no override."""
    from .database import InstalledLanguagePack
    row = InstalledLanguagePack.select().first()
    if not row:
        return None
    return {
        "lang_key": row.lang_key,
        "name": row.name,
        "source": row.source,
        "is_paid": row.is_paid,
        "version_label": row.version_label,
        "version_sha256": row.version_sha256,
        "strings_json": row.strings_json,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
    }


def _replace_installed(**fields) -> None:
    from .database import InstalledLanguagePack, database
    with database.atomic():
        InstalledLanguagePack.delete().execute()
        InstalledLanguagePack.create(applied_at=utcnow(), **fields)


async def _broadcast_language_changed() -> None:
    from .ws_manager import manager as _ws_manager
    installed = get_installed() or {}
    payload = {"type": "language_changed", "installed": installed}
    await _ws_manager.broadcast_to_agents(payload)
    await _ws_manager.broadcast_to_visitors(payload)


async def import_third_party(*, lang_key: str, strings_json: str, name: str = "") -> dict:
    """Install an admin-pasted language pack that did NOT come from the
    built-in locale files. Always writes source="third_party" — same trust
    boundary as template_manager.import_third_party, no parameter here can
    produce "official"."""
    lang_key = (lang_key or "").strip().lower()
    if not lang_key:
        raise LanguageError("A language code is required (e.g. \"fr\").")
    if len(lang_key) > 16:
        raise LanguageError("Language code is too long.")
    try:
        strings = json.loads(strings_json or "{}")
    except Exception as e:
        raise LanguageError(f"Strings must be valid JSON: {e}")
    if not isinstance(strings, dict):
        raise LanguageError("Strings JSON must be a flat object of key/value pairs.")
    if not strings:
        raise LanguageError("Provide at least one translated string.")

    normalized = json.dumps(strings)
    _replace_installed(
        lang_key=lang_key,
        name=(name or "").strip() or lang_key,
        source="third_party",
        is_paid=False,
        version_label="",
        version_sha256=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        strings_json=normalized,
    )
    await _broadcast_language_changed()
    return get_installed()


def revert_to_default() -> None:
    """Drop the installed-language-pack row entirely — the admin panel and
    widget fall back to whichever built-in locale file Settings.language
    already points at."""
    from .database import InstalledLanguagePack
    InstalledLanguagePack.delete().execute()


def is_allowed_lang(lang: str) -> bool:
    """A language is servable/settable if it's one of the three built-in
    locale files, or it's the language a 3rd-party pack is currently
    installed under — shared by main.py's GET /api/locale/<lang> and
    routes/admin/content.py's site-settings PUT, so a customer can't set
    Settings.language to a pack's key from one call site while the other
    silently rejects it."""
    if lang in ("en", "tr", "de"):
        return True
    installed = get_installed()
    return bool(installed and installed.get("lang_key") == lang)


def merged_strings_for(lang_key: str) -> dict | None:
    """If the installed override matches `lang_key`, return its strings dict
    (or None if nothing is installed / the installed pack targets a
    different language). Read by GET /api/locale/<lang> in main.py to layer
    a 3rd-party pack's translations over the built-in locale JSON."""
    installed = get_installed()
    if not installed or installed.get("lang_key") != lang_key:
        return None
    try:
        strings = json.loads(installed.get("strings_json") or "{}")
    except Exception:
        return None
    return strings if isinstance(strings, dict) else None
