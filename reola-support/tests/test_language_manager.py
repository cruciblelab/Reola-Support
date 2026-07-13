"""
Tests for server/language_manager.py — 3rd-party JSON import (the
official/third_party trust boundary), revert, is_allowed_lang() (now
including "de" as a built-in), and merged_strings_for(). There is no more
catalog/apply-an-official-pack concept: German ships as a normal built-in
locale file (server/static/locales/de.json) instead of a marketplace pack,
so those tests are gone along with catalog caching/TTL and unlock-key
redemption, which no longer exist in this module.
"""
import asyncio
import json

import pytest

from server import database as db
from server import language_manager as lm


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledLanguagePack.delete().execute()
    yield
    db.InstalledLanguagePack.delete().execute()


# ── get_installed ─────────────────────────────────────────────────────────────

def test_get_installed_none_when_no_row():
    assert lm.get_installed() is None


def test_get_installed_includes_strings_json():
    db.InstalledLanguagePack.create(
        lang_key="fr", name="Français", source="third_party", strings_json='{"btn_save":"Enregistrer"}',
    )
    installed = lm.get_installed()
    assert installed["strings_json"] == '{"btn_save":"Enregistrer"}'


# ── import_third_party ────────────────────────────────────────────────────────

def test_import_third_party_writes_third_party_source():
    result = asyncio.run(lm.import_third_party(lang_key="fr", strings_json='{"btn_save":"Enregistrer"}', name="Français"))
    assert result["source"] == "third_party"
    assert result["lang_key"] == "fr"


def test_import_third_party_requires_lang_key():
    with pytest.raises(lm.LanguageError):
        asyncio.run(lm.import_third_party(lang_key="", strings_json='{"a":"b"}'))
    assert db.InstalledLanguagePack.select().count() == 0


def test_import_third_party_requires_valid_json():
    with pytest.raises(lm.LanguageError):
        asyncio.run(lm.import_third_party(lang_key="fr", strings_json="not json"))


def test_import_third_party_requires_nonempty_strings():
    with pytest.raises(lm.LanguageError):
        asyncio.run(lm.import_third_party(lang_key="fr", strings_json="{}"))


def test_import_third_party_rejects_non_object_json():
    with pytest.raises(lm.LanguageError):
        asyncio.run(lm.import_third_party(lang_key="fr", strings_json="[1,2,3]"))


def test_import_third_party_never_writes_official_source():
    """No parameter combination can produce source='official' -- this is the
    trust boundary the admin UI's badges/warnings are built on."""
    asyncio.run(lm.import_third_party(lang_key="fr", strings_json='{"a":"b"}', name="x"))
    row = db.InstalledLanguagePack.select().first()
    assert row.source == "third_party"


def test_import_third_party_stays_singleton_across_repeated_calls():
    asyncio.run(lm.import_third_party(lang_key="fr", strings_json='{"a":"b"}'))
    asyncio.run(lm.import_third_party(lang_key="es", strings_json='{"a":"c"}'))
    assert db.InstalledLanguagePack.select().count() == 1


# ── revert_to_default ─────────────────────────────────────────────────────────

def test_revert_to_default_removes_row():
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party")
    lm.revert_to_default()
    assert db.InstalledLanguagePack.select().count() == 0


def test_revert_to_default_noop_when_nothing_installed():
    lm.revert_to_default()  # must not raise
    assert db.InstalledLanguagePack.select().count() == 0


# ── is_allowed_lang / merged_strings_for ─────────────────────────────────────

def test_is_allowed_lang_true_for_builtin_languages():
    """en, tr, and de are all normal built-in locale files now (see
    server/static/locales/) -- de used to require an installed marketplace
    pack, it no longer does."""
    assert lm.is_allowed_lang("en") is True
    assert lm.is_allowed_lang("tr") is True
    assert lm.is_allowed_lang("de") is True


def test_is_allowed_lang_false_for_unknown_with_nothing_installed():
    assert lm.is_allowed_lang("fr") is False


def test_is_allowed_lang_true_once_matching_third_party_pack_installed():
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party")
    assert lm.is_allowed_lang("fr") is True
    assert lm.is_allowed_lang("es") is False


def test_merged_strings_for_none_when_nothing_installed():
    assert lm.merged_strings_for("fr") is None


def test_merged_strings_for_none_when_installed_targets_different_lang():
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party", strings_json='{"a":"b"}')
    assert lm.merged_strings_for("es") is None


def test_merged_strings_for_returns_dict_when_matching():
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party", strings_json='{"btn_save":"Enregistrer"}')
    assert lm.merged_strings_for("fr") == {"btn_save": "Enregistrer"}


def test_merged_strings_for_malformed_json_returns_none():
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party", strings_json="not json")
    assert lm.merged_strings_for("fr") is None


# ── de.json built-in locale file ─────────────────────────────────────────────

def test_de_locale_file_is_valid_json_superset_of_en():
    import pathlib
    locales = pathlib.Path(__file__).resolve().parent.parent / "server" / "static" / "locales"
    en = json.loads((locales / "en.json").read_text(encoding="utf-8"))
    de = json.loads((locales / "de.json").read_text(encoding="utf-8"))
    missing = set(en.keys()) - set(de.keys())
    assert missing == set()
