"""Tests for the public Status Page feature: business logic
(server/status_page.py), the admin CRUD surface
(server/routes/admin/status_page.py), and the public /status route
(server/routes/portal.py).
"""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import database as db
from server import status_page as sp
from server.routes.admin import status_page as sp_routes
from server.routes.admin._schemas import (
    StatusComponentCreate, StatusComponentUpdate, StatusIncidentCreate, StatusIncidentUpdateRequest,
)


def _clear_tables():
    db.StatusIncidentUpdate.delete().execute()
    db.StatusIncidentComponent.delete().execute()
    db.StatusIncident.delete().execute()
    db.StatusComponent.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


def _admin():
    return db.Agent.create(username="status_admin", password_hash="x", role="admin")


# ── server/status_page.py business logic ─────────────────────────────────────

def test_overall_status_is_operational_with_no_components():
    assert sp.overall_status([]) == "operational"


def test_overall_status_is_worst_across_components():
    db.StatusComponent.create(name="Website", status="operational")
    db.StatusComponent.create(name="API", status="degraded")
    db.StatusComponent.create(name="Email", status="major_outage")
    assert sp.overall_status() == "major_outage"


def test_overall_status_ignores_lower_severity():
    db.StatusComponent.create(name="Website", status="degraded")
    db.StatusComponent.create(name="API", status="maintenance")
    # degraded ranks above maintenance in _SEVERITY_ORDER
    assert sp.overall_status() == "degraded"


def test_create_incident_rejects_bad_status_and_impact():
    with pytest.raises(ValueError):
        sp.create_incident(title="X", status="bogus", impact="minor", component_ids=[], body="")
    with pytest.raises(ValueError):
        sp.create_incident(title="X", status="investigating", impact="bogus", component_ids=[], body="")


def test_create_incident_links_components_and_posts_first_update():
    c1 = db.StatusComponent.create(name="Website", status="operational")
    c2 = db.StatusComponent.create(name="API", status="operational")
    incident = sp.create_incident(
        title="Elevated latency", status="investigating", impact="minor",
        component_ids=[c1.id, c2.id], body="Looking into it.",
    )
    linked = {c.id for c in sp.incident_components(incident.id)}
    assert linked == {c1.id, c2.id}
    updates = sp.incident_updates(incident.id)
    assert len(updates) == 1
    assert updates[0].body == "Looking into it."
    assert incident.resolved_at is None


def test_create_incident_resolved_immediately_sets_resolved_at():
    incident = sp.create_incident(title="X", status="resolved", impact="minor", component_ids=[], body="")
    assert incident.resolved_at is not None


def test_post_incident_update_appends_and_moves_status():
    incident = sp.create_incident(title="X", status="investigating", impact="minor", component_ids=[], body="start")
    sp.post_incident_update(incident.id, status="identified", body="found the cause")
    fresh = db.StatusIncident.get(db.StatusIncident.id == incident.id)
    assert fresh.status == "identified"
    assert fresh.resolved_at is None
    updates = sp.incident_updates(incident.id)
    assert len(updates) == 2
    assert updates[0].body == "found the cause"  # newest first


def test_post_incident_update_to_resolved_sets_resolved_at_once():
    incident = sp.create_incident(title="X", status="investigating", impact="minor", component_ids=[], body="start")
    sp.post_incident_update(incident.id, status="resolved", body="fixed")
    fresh = db.StatusIncident.get(db.StatusIncident.id == incident.id)
    assert fresh.resolved_at is not None
    first_resolved_at = fresh.resolved_at
    sp.post_incident_update(incident.id, status="resolved", body="confirmed still fixed")
    fresh2 = db.StatusIncident.get(db.StatusIncident.id == incident.id)
    assert fresh2.resolved_at == first_resolved_at  # never re-stamped


def test_post_incident_update_rejects_unknown_incident():
    with pytest.raises(ValueError):
        sp.post_incident_update(999999, status="investigating", body="x")


def test_active_and_resolved_incidents_partition_correctly():
    db.StatusIncident.create(title="Active one", status="investigating")
    db.StatusIncident.create(title="Resolved one", status="resolved")
    active_titles = {i.title for i in sp.active_incidents()}
    resolved_titles = {i.title for i in sp.recent_resolved_incidents()}
    assert active_titles == {"Active one"}
    assert resolved_titles == {"Resolved one"}


def test_deleting_incident_cascades_link_and_update_rows():
    c = db.StatusComponent.create(name="Website", status="operational")
    incident = sp.create_incident(title="X", status="investigating", impact="minor", component_ids=[c.id], body="start")
    incident_id = incident.id
    db.StatusIncident.delete().where(db.StatusIncident.id == incident_id).execute()
    assert db.StatusIncidentComponent.select().where(db.StatusIncidentComponent.incident_id == incident_id).count() == 0
    assert db.StatusIncidentUpdate.select().where(db.StatusIncidentUpdate.incident_id == incident_id).count() == 0


# ── admin CRUD routes ─────────────────────────────────────────────────────────

def test_admin_create_component_rejects_bad_status():
    admin = _admin()
    with pytest.raises(HTTPException):
        sp_routes.create_component(
            StatusComponentCreate(name="X", status="not_a_real_status"), admin=admin)


def test_admin_create_list_update_delete_component():
    admin = _admin()
    created = sp_routes.create_component(
        StatusComponentCreate(name="Website", description="Main site", status="operational", order=1),
        admin=admin)
    assert created["name"] == "Website"

    listed = sp_routes.list_components(admin=admin)
    assert len(listed) == 1

    sp_routes.update_component(
        created["id"], StatusComponentUpdate(status="degraded"), admin=admin)
    fresh = db.StatusComponent.get(db.StatusComponent.id == created["id"])
    assert fresh.status == "degraded"

    sp_routes.delete_component(created["id"], admin=admin)
    assert db.StatusComponent.select().count() == 0


def test_admin_update_unknown_component_404s():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        sp_routes.update_component(999999, StatusComponentUpdate(status="degraded"), admin=admin)
    assert exc.value.status_code == 404


def test_admin_create_incident_and_add_update_and_delete():
    admin = _admin()
    comp = sp_routes.create_component(
        StatusComponentCreate(name="API"), admin=admin)
    created = sp_routes.create_incident(
        StatusIncidentCreate(title="API errors", status="investigating", impact="major",
                              component_ids=[comp["id"]], body="Investigating spike in 500s."),
        admin=admin)
    assert created["status"] == "investigating"
    assert created["component_ids"] == [comp["id"]]
    assert len(created["updates"]) == 1

    updated = sp_routes.add_incident_update(
        created["id"], StatusIncidentUpdateRequest(status="resolved", body="Rolled back the bad deploy."),
        admin=admin)
    assert updated["status"] == "resolved"
    assert updated["resolved_at"] is not None
    assert len(updated["updates"]) == 2

    sp_routes.delete_incident(created["id"], admin=admin)
    assert db.StatusIncident.select().count() == 0


def test_admin_add_update_to_unknown_incident_404s():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        sp_routes.add_incident_update(
            999999, StatusIncidentUpdateRequest(status="investigating", body="x"), admin=admin)
    assert exc.value.status_code == 404


# ── public /status route ─────────────────────────────────────────────────────

@pytest.fixture
def client():
    import server.main as m
    from server import ratelimit
    ratelimit._store.clear()
    yield TestClient(m.app)
    ratelimit._store.clear()


def test_public_status_page_shows_overall_and_components(client):
    db.StatusComponent.create(name="Website", status="operational")
    db.StatusComponent.create(name="Email channel", status="degraded")
    resp = client.get("/status")
    assert resp.status_code == 200
    assert "System Status" in resp.text
    assert "Degraded performance" in resp.text
    assert "Website" in resp.text
    assert "Email channel" in resp.text


def test_public_status_page_incident_update_badge_uses_incident_status_colors_not_component_ones(client):
    """A regression check for a real bug found during browser verification:
    incident-timeline updates carry incident-lifecycle statuses
    (investigating/identified/monitoring/resolved), not component-health
    statuses (operational/degraded/...) — reusing the component color map
    made "investigating" render with the same green "ok" class as
    "operational", which is backwards (an open, uninvestigated incident
    should read as urgent, not fine)."""
    incident = sp.create_incident(title="Outage", status="investigating", impact="critical",
                                   component_ids=[], body="Just started.")
    resp = client.get("/status")
    # The still-open "investigating" update must NOT get the green "ok" badge.
    assert 'st-status-badge ok">investigating' not in resp.text
    assert 'st-status-badge crit">investigating' in resp.text

    sp.post_incident_update(incident.id, status="resolved", body="Fixed.")
    resp2 = client.get("/status")
    assert 'st-status-badge ok">resolved' in resp2.text


def test_public_status_page_lists_active_incident_and_hides_resolved_separately(client):
    incident = sp.create_incident(title="Checkout errors", status="investigating", impact="major",
                                   component_ids=[], body="We are on it.")
    sp.create_incident(title="Old outage", status="resolved", impact="minor", component_ids=[], body="fixed")
    resp = client.get("/status")
    assert "Active incidents" in resp.text
    assert "Checkout errors" in resp.text
    assert "Recently resolved" in resp.text
    assert "Old outage" in resp.text


def test_public_status_page_with_no_components_or_incidents_renders_empty_state(client):
    resp = client.get("/status")
    assert resp.status_code == 200
    assert "No components configured yet." in resp.text
    assert "All systems operational" in resp.text


def test_status_page_appears_in_sitemap(client):
    resp = client.get("/sitemap.xml")
    assert "/status" in resp.text
