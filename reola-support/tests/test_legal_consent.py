"""Tests for the Legal Consent Button feature: TermsAcceptanceLog model,
public endpoints (GET /api/static-pages/{slug}, POST /api/terms-acceptance
in server/routes/chat/rest.py), and the admin viewer route
(server/routes/admin/legal_consents.py)."""
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import database as db
from server.clock import utcnow
from server.routes.admin import legal_consents as legal_consents_routes


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    db.TermsAcceptanceLog.delete().execute()
    db.StaticPage.delete().execute()
    db.Bot.delete().execute()
    db.Agent.delete().execute()
    db.AuditLog.delete().execute()
    yield


@pytest.fixture
def client():
    import server.main as m
    return TestClient(m.app)


# ── GET /api/static-pages/{slug} ─────────────────────────────────────────────

def test_get_static_page_content_returns_published_page(client):
    db.StaticPage.create(slug="terms-of-service", title="Terms", body="Full terms text.", is_published=True)
    r = client.get("/api/static-pages/terms-of-service")
    assert r.status_code == 200
    body = r.json()
    assert body["title"] == "Terms"
    assert body["body"] == "Full terms text."


def test_get_static_page_content_404_for_unpublished(client):
    db.StaticPage.create(slug="draft-page", title="Draft", body="Not ready.", is_published=False)
    r = client.get("/api/static-pages/draft-page")
    assert r.status_code == 404


def test_get_static_page_content_404_for_unknown_slug(client):
    r = client.get("/api/static-pages/does-not-exist")
    assert r.status_code == 404


# ── POST /api/terms-acceptance ───────────────────────────────────────────────

def test_terms_acceptance_records_accepted_decision(client):
    r = client.post("/api/terms-acceptance", json={
        "visitor_id": "v_accept_1", "bot_id": 5, "option_label": "I Agree",
        "content_mode": "static_page", "static_page_slug": "terms-of-service",
        "content_snapshot": "Full terms text.", "accepted": True,
    })
    assert r.status_code == 200
    row = db.TermsAcceptanceLog.get(db.TermsAcceptanceLog.visitor_id == "v_accept_1")
    assert row.accepted is True
    assert row.bot_id == 5
    assert row.option_label == "I Agree"
    assert row.content_mode == "static_page"
    assert row.static_page_slug == "terms-of-service"
    assert row.content_snapshot == "Full terms text."
    assert row.ip_address


def test_terms_acceptance_records_declined_decision(client):
    r = client.post("/api/terms-acceptance", json={
        "visitor_id": "v_decline_1", "content_mode": "custom_text",
        "content_snapshot": "By continuing you agree...", "accepted": False,
    })
    assert r.status_code == 200
    row = db.TermsAcceptanceLog.get(db.TermsAcceptanceLog.visitor_id == "v_decline_1")
    assert row.accepted is False
    assert row.content_mode == "custom_text"


def test_terms_acceptance_requires_visitor_id(client):
    r = client.post("/api/terms-acceptance", json={"accepted": True})
    assert r.status_code == 400


def test_terms_acceptance_invalid_content_mode_falls_back_to_static_page(client):
    r = client.post("/api/terms-acceptance", json={
        "visitor_id": "v_badmode", "content_mode": "not_a_real_mode", "accepted": True,
    })
    assert r.status_code == 200
    row = db.TermsAcceptanceLog.get(db.TermsAcceptanceLog.visitor_id == "v_badmode")
    assert row.content_mode == "static_page"


def test_terms_acceptance_rate_limited_after_20_in_24h(client):
    # 20 rows already recorded for this IP within the last 24h.
    now = utcnow()
    for i in range(20):
        db.TermsAcceptanceLog.create(
            visitor_id=f"v_flood_{i}", ip_address="testclient", accepted=True,
            created_at=now - timedelta(minutes=1),
        )
    r = client.post("/api/terms-acceptance", json={"visitor_id": "v_flood_21", "accepted": True})
    assert r.status_code == 429


def test_terms_acceptance_old_records_dont_count_toward_rate_limit(client):
    now = utcnow()
    for i in range(20):
        db.TermsAcceptanceLog.create(
            visitor_id=f"v_old_{i}", ip_address="testclient", accepted=True,
            created_at=now - timedelta(hours=25),
        )
    r = client.post("/api/terms-acceptance", json={"visitor_id": "v_fresh", "accepted": True})
    assert r.status_code == 200


# ── Admin viewer route ────────────────────────────────────────────────────────

def test_list_terms_acceptances_returns_rows_newest_first():
    admin = db.Agent.create(username="lc_admin1", password_hash="x", role="admin")
    db.TermsAcceptanceLog.create(visitor_id="v1", accepted=True)
    db.TermsAcceptanceLog.create(visitor_id="v2", accepted=False)
    result = legal_consents_routes.list_terms_acceptances(admin=admin)
    assert len(result) == 2
    assert result[0]["visitor_id"] == "v2"  # most recent first


def test_clear_terms_acceptances_deletes_all_and_audits():
    admin = db.Agent.create(username="lc_admin2", password_hash="x", role="admin")
    db.TermsAcceptanceLog.create(visitor_id="v1", accepted=True)
    db.TermsAcceptanceLog.create(visitor_id="v2", accepted=False)
    result = legal_consents_routes.clear_terms_acceptances(admin=admin)
    assert result == {"ok": True, "deleted": 2}
    assert db.TermsAcceptanceLog.select().count() == 0
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "terms_acceptances_clear"


def test_manage_botflow_permission_required_for_viewer_route():
    from server.auth import require_permission
    agent = db.Agent.create(username="lc_perm1", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_botflow")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403
