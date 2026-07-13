"""Tests for server/routes/admin/compliance.py: retention config CRUD +
audit logging, run-now, legal hold CRUD (including the 404 on removing a
hold that doesn't exist), and the DSAR export route."""
import pytest
from fastapi import HTTPException

from server import database as db
from server.routes.admin import compliance as compliance_routes
from server.routes.admin._schemas import RetentionPolicyUpdate, LegalHoldCreate
from server.clock import utcnow
from datetime import timedelta


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.Conversation.delete().execute()
    db.LegalHold.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()
    db.Setting.delete().execute()
    from server.settings_cache import invalidate
    invalidate()
    yield
    db.Conversation.delete().execute()
    db.LegalHold.delete().execute()


def _agent():
    return db.Agent.create(username=f"comp_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── retention policy ───────────────────────────────────────────────────────────

def test_get_retention_policy_defaults():
    agent = _agent()
    cfg = compliance_routes.get_retention_policy(admin=agent)
    assert cfg["enabled"] is False


def test_update_retention_policy_writes_audit_log():
    agent = _agent()
    cfg = compliance_routes.update_retention_policy(
        RetentionPolicyUpdate(enabled=True, days=90), admin=agent)
    assert cfg["enabled"] is True
    assert cfg["days"] == 90
    log = db.AuditLog.get(db.AuditLog.action == "update_retention_policy")
    assert "days=90" in log.details


def test_run_retention_now_purges_and_audits():
    agent = _agent()
    conv = db.Conversation.create(visitor_id="v-admin-purge", status="closed")
    db.Conversation.update(updated_at=utcnow() - timedelta(days=400)).where(db.Conversation.id == conv.id).execute()
    compliance_routes.update_retention_policy(RetentionPolicyUpdate(days=365), admin=agent)
    result = compliance_routes.run_retention_now(admin=agent)
    assert result["purged_visitors"] == 1
    assert db.Conversation.select().where(db.Conversation.visitor_id == "v-admin-purge").count() == 0
    assert db.AuditLog.get(db.AuditLog.action == "run_retention_purge")


# ── legal holds ────────────────────────────────────────────────────────────────

def test_create_list_delete_legal_hold():
    agent = _agent()
    created = compliance_routes.create_legal_hold(
        LegalHoldCreate(visitor_id="v-hold", reason="dispute"), admin=agent)
    assert created["visitor_id"] == "v-hold"

    listed = compliance_routes.list_legal_holds(admin=agent)
    assert len(listed) == 1
    assert listed[0]["visitor_id"] == "v-hold"

    result = compliance_routes.delete_legal_hold("v-hold", admin=agent)
    assert result == {"ok": True}
    assert compliance_routes.list_legal_holds(admin=agent) == []


def test_create_legal_hold_rejects_blank_visitor_id():
    agent = _agent()
    with pytest.raises(HTTPException) as exc:
        compliance_routes.create_legal_hold(LegalHoldCreate(visitor_id="   "), admin=agent)
    assert exc.value.status_code == 400


def test_delete_legal_hold_404_when_absent():
    agent = _agent()
    with pytest.raises(HTTPException) as exc:
        compliance_routes.delete_legal_hold("no-such-visitor", admin=agent)
    assert exc.value.status_code == 404


# ── DSAR export ────────────────────────────────────────────────────────────────

def test_export_visitor_route_returns_snapshot_and_audits():
    agent = _agent()
    db.Conversation.create(visitor_id="v-export-route", status="closed")
    result = compliance_routes.export_visitor("v-export-route", admin=agent)
    assert result["visitor_id"] == "v-export-route"
    assert result["item_count"] == 1
    assert db.AuditLog.get(db.AuditLog.action == "export_visitor_data")
