"""
Tests for server/routes/admin/templates.py: manage_templates permission
gating, the acknowledged_warning 400 enforcement on /templates/import, and
the "zero paid templates means nobody ever 403s on apply" invariant. Calls
the route functions directly (admin=...), the same convention used by
tests/test_analytics.py and tests/test_api_keys.py.
"""
import asyncio
import io
import json
import zipfile

import pytest
from fastapi import HTTPException, UploadFile

from server import database as db
from server import template_manager as tm
from server.auth import require_permission
from server.routes.admin import templates as templates_routes
from server.routes.admin._schemas import TemplateApplyRequest


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledTemplate.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()
    yield
    db.InstalledTemplate.delete().execute()


def _admin():
    return db.Agent.create(username=f"tmpl_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── manage_templates permission gating ───────────────────────────────────────

def test_manage_templates_denied_without_permission():
    agent = db.Agent.create(username="tmpl_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_templates")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_templates_allowed_for_admin_role():
    agent = db.Agent.create(username="tmpl_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_templates")
    assert dep(agent=agent) is agent


def test_manage_templates_allowed_with_explicit_permission():
    agent = db.Agent.create(
        username="tmpl_perm_explicit", password_hash="x", role="agent",
        permissions=json.dumps(["manage_templates"]),
    )
    dep = require_permission("manage_templates")
    assert dep(agent=agent) is agent


# ── GET /templates ────────────────────────────────────────────────────────────

def test_list_templates_returns_all_builtin_and_installed_and_update_available():
    admin = _admin()
    db.InstalledTemplate.create(template_key="midnight", name="Midnight", source="official", version_sha256="old")

    result = asyncio.run(templates_routes.list_templates(admin=admin))
    assert len(result["templates"]) == 11
    assert result["installed"]["template_key"] == "midnight"
    assert result["update_available"] is False


def test_list_templates_no_catalog_error_for_local_data():
    admin = _admin()
    result = asyncio.run(templates_routes.list_templates(admin=admin))
    assert result["catalog_error"] is None


# ── POST /templates/{key}/apply ──────────────────────────────────────────────

def test_apply_template_route_success_audits():
    admin = _admin()
    result = asyncio.run(templates_routes.apply_template(
        "midnight", TemplateApplyRequest(), admin=admin
    ))
    assert result["template_key"] == "midnight"
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "template_apply"


def test_apply_template_route_free_template_needs_no_unlock_key():
    """Zero paid templates means nobody ever 403s on apply: a free template
    must apply successfully with an empty unlock_key."""
    admin = _admin()
    result = asyncio.run(templates_routes.apply_template(
        "classic", TemplateApplyRequest(), admin=admin
    ))
    assert result["template_key"] == "classic"


def test_apply_template_route_400_for_unknown_key():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(templates_routes.apply_template(
            "does-not-exist", TemplateApplyRequest(), admin=admin
        ))
    assert exc.value.status_code == 400


# ── POST /templates/import ───────────────────────────────────────────────────
# A 3rd-party import's content always travels as a single zip package (see
# template_manager.parse_template_zip) -- _zip_upload() builds one in memory
# and wraps it in a real UploadFile the same way FastAPI's File(...) would.

def _make_template_zip(**members) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _zip_upload(**members):
    return UploadFile(file=io.BytesIO(_make_template_zip(**members)), filename="template.zip")


def test_import_template_route_400_without_acknowledged_warning():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(templates_routes.import_template(
            file=_zip_upload(**{"widget.css": ".w{}"}), acknowledged_warning=False, admin=admin,
        ))
    assert exc.value.status_code == 400
    assert db.InstalledTemplate.select().count() == 0


def test_import_template_route_succeeds_with_acknowledged_warning():
    admin = _admin()
    result = asyncio.run(templates_routes.import_template(
        source_url="", file=_zip_upload(**{"widget.css": ".w{color:blue}"}),
        name="Custom", acknowledged_warning=True, admin=admin,
    ))
    assert result["source"] == "third_party"
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "template_import"


def test_import_template_route_400_on_empty_content():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(templates_routes.import_template(
            source_url="", name="", acknowledged_warning=True, file=None, admin=admin,
        ))
    assert exc.value.status_code == 400


def test_import_template_route_with_js_fields_round_trips():
    admin = _admin()
    result = asyncio.run(templates_routes.import_template(
        source_url="", file=_zip_upload(**{"widget.js": "console.log('w')", "admin.js": "console.log('a')"}),
        name="Scripted", acknowledged_warning=True, admin=admin,
    ))
    assert result["widget_js"] == "console.log('w')"
    assert result["admin_js"] == "console.log('a')"


# ── DELETE /templates/installed ──────────────────────────────────────────────

def test_revert_template_route_removes_row_and_audits():
    admin = _admin()
    db.InstalledTemplate.create(template_key="midnight", name="Midnight", source="official")
    result = templates_routes.revert_template(admin=admin)
    assert result == {"ok": True}
    assert db.InstalledTemplate.select().count() == 0
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "template_revert"
