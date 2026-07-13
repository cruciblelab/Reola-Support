"""
Tests for the locale-merge behavior in main.py's _allowed_lang()/
get_locale() and content.py's site-settings language validation, both
delegating to language_manager.is_allowed_lang() so a customer can set
Settings.language to en/tr/de (all three are normal built-in locale files
now) or to an installed 3rd-party pack's key, from either call site.
"""
import json

import pytest

from server import database as db
from server import language_manager as lm
from server import main as main_module
from server.routes.admin import content as content_routes
from server.routes.admin._schemas import AppSettingsUpdate


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledLanguagePack.delete().execute()
    db.Setting.delete().where(db.Setting.key == "language").execute()
    yield
    db.InstalledLanguagePack.delete().execute()
    db.Setting.delete().where(db.Setting.key == "language").execute()


def _admin():
    return db.Agent.create(username=f"locale_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── main.py: _allowed_lang / get_locale ──────────────────────────────────────

def test_allowed_lang_true_for_builtin():
    assert main_module._allowed_lang("en") is True
    assert main_module._allowed_lang("tr") is True
    assert main_module._allowed_lang("de") is True


def test_allowed_lang_false_for_unknown_with_nothing_installed():
    assert main_module._allowed_lang("fr") is False


def test_allowed_lang_true_once_matching_pack_installed():
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party")
    assert main_module._allowed_lang("fr") is True


def test_get_locale_falls_back_to_english_for_disallowed_lang():
    resp = main_module.get_locale("xx")
    body = json.loads(resp.body)
    # en.json's own content, whatever it is -- just confirm it's not empty
    # and matches what get_locale("en") itself returns.
    resp_en = main_module.get_locale("en")
    assert body == json.loads(resp_en.body)


def test_get_locale_serves_builtin_german_file_directly():
    """de.json ships as a normal built-in locale file now -- no installed
    pack override is needed to get German content."""
    resp = main_module.get_locale("de")
    body = json.loads(resp.body)
    assert body.get("btn_save")


def test_get_locale_merges_installed_pack_over_english_base():
    db.InstalledLanguagePack.create(
        lang_key="fr", name="Français", source="third_party",
        strings_json='{"btn_save": "Enregistrer"}',
    )
    resp = main_module.get_locale("fr")
    body = json.loads(resp.body)
    assert body["btn_save"] == "Enregistrer"
    # A key the pack doesn't define still falls back to English rather than
    # being missing entirely.
    resp_en = main_module.get_locale("en")
    body_en = json.loads(resp_en.body)
    assert body["nav_conversations"] == body_en["nav_conversations"]


def test_get_locale_partial_override_of_builtin_tr_falls_back_to_builtin_tr():
    """Overriding "tr" with a 3rd-party pack falls back to the *built-in*
    Turkish translation for any key the pack itself leaves out, not to
    English -- proving built-in > pack > English precedence for gaps."""
    resp_tr = main_module.get_locale("tr")
    body_tr = json.loads(resp_tr.body)

    db.InstalledLanguagePack.create(
        lang_key="tr", name="Türkçe (custom)", source="third_party",
        strings_json='{"btn_save": "KAYDET-OZEL"}',
    )
    resp = main_module.get_locale("tr")
    body = json.loads(resp.body)
    assert body["btn_save"] == "KAYDET-OZEL"
    assert body["nav_conversations"] == body_tr["nav_conversations"]


# ── content.py: PUT /settings language validation ────────────────────────────

def test_update_settings_accepts_builtin_languages():
    admin = _admin()
    import asyncio
    asyncio.run(content_routes.update_site_settings(AppSettingsUpdate(language="tr"), admin=admin))
    assert db.Setting.get(db.Setting.key == "language").value == "tr"


def test_update_settings_accepts_builtin_german():
    admin = _admin()
    import asyncio
    asyncio.run(content_routes.update_site_settings(AppSettingsUpdate(language="de"), admin=admin))
    assert db.Setting.get(db.Setting.key == "language").value == "de"


def test_update_settings_rejects_unknown_language_falls_back_to_en():
    admin = _admin()
    import asyncio
    asyncio.run(content_routes.update_site_settings(AppSettingsUpdate(language="fr"), admin=admin))
    assert db.Setting.get(db.Setting.key == "language").value == "en"


def test_update_settings_accepts_installed_third_party_language():
    admin = _admin()
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party")
    import asyncio
    asyncio.run(content_routes.update_site_settings(AppSettingsUpdate(language="fr"), admin=admin))
    assert db.Setting.get(db.Setting.key == "language").value == "fr"
