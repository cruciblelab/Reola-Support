"""
Tests for server/routes/admin/languages.py: manage_languages permission
gating, the acknowledged_warning 400 enforcement on /languages/import, and
the revert route. There is no more GET /languages catalog/apply flow
(English, Turkish, and German ship as normal built-in locale files instead
of a catalog an admin browses and applies from here) -- GET /languages now
just returns the currently-installed 3rd-party override, if any.
"""
import asyncio
import json

import pytest
from fastapi import HTTPException

from server import database as db
from server import language_manager as lm
from server.auth import require_permission
from server.routes.admin import languages as languages_routes
from server.routes.admin._schemas import LanguageImportRequest


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledLanguagePack.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()
    yield
    db.InstalledLanguagePack.delete().execute()


def _admin():
    return db.Agent.create(username=f"lang_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── manage_languages permission gating ───────────────────────────────────────

def test_manage_languages_denied_without_permission():
    agent = db.Agent.create(username="lang_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_languages")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_languages_allowed_for_admin_role():
    agent = db.Agent.create(username="lang_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_languages")
    assert dep(agent=agent) is agent


def test_manage_languages_allowed_with_explicit_permission():
    agent = db.Agent.create(
        username="lang_perm_explicit", password_hash="x", role="agent",
        permissions=json.dumps(["manage_languages"]),
    )
    dep = require_permission("manage_languages")
    assert dep(agent=agent) is agent


# ── GET /languages ────────────────────────────────────────────────────────────

def test_list_languages_returns_none_when_nothing_installed():
    admin = _admin()
    result = languages_routes.list_languages(admin=admin)
    assert result == {"installed": None}


def test_list_languages_returns_installed_third_party_pack():
    admin = _admin()
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party")
    result = languages_routes.list_languages(admin=admin)
    assert result["installed"]["lang_key"] == "fr"


# ── POST /languages/import ───────────────────────────────────────────────────

def test_import_language_route_400_without_acknowledged_warning():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(languages_routes.import_language(
            LanguageImportRequest(lang_key="fr", strings_json='{"a":"b"}', acknowledged_warning=False), admin=admin
        ))
    assert exc.value.status_code == 400
    assert db.InstalledLanguagePack.select().count() == 0


def test_import_language_route_succeeds_with_acknowledged_warning():
    admin = _admin()
    result = asyncio.run(languages_routes.import_language(
        LanguageImportRequest(lang_key="fr", strings_json='{"btn_save":"Enregistrer"}', name="Français", acknowledged_warning=True),
        admin=admin,
    ))
    assert result["source"] == "third_party"
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "language_import"


def test_import_language_route_400_on_invalid_json():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(languages_routes.import_language(
            LanguageImportRequest(lang_key="fr", strings_json="not json", acknowledged_warning=True), admin=admin
        ))
    assert exc.value.status_code == 400


# ── DELETE /languages/installed ───────────────────────────────────────────────

def test_revert_language_route_removes_row_and_audits():
    admin = _admin()
    db.InstalledLanguagePack.create(lang_key="fr", name="Français", source="third_party")
    result = languages_routes.revert_language(admin=admin)
    assert result == {"ok": True}
    assert db.InstalledLanguagePack.select().count() == 0
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "language_revert"
