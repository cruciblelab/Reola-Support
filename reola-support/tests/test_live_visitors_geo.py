"""Tests for the Live Visitors geography enrichment (routes/admin/insights.py
GET /live-visitors + ws_manager.ConnectionManager.visitor_ip): a visitor with
an open conversation reuses its already-resolved country/city (no repeat
lookup); a pure "browsing" visitor (no conversation yet) falls back to a
live geoip lookup off the locally-tracked IP; and a visitor this process
never saw the IP for (e.g. connected to another worker) gets blank geo
rather than an error."""
import pytest

from server import database as db
from server import ws_manager as wm
from server.routes.admin import insights as insights_routes


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.Conversation.delete().execute()
    db.Agent.delete().execute()
    wm.manager._visitors.clear()
    wm.manager._visitor_ips.clear()
    wm.manager._visitor_connected_at.clear()
    yield
    db.Conversation.delete().execute()
    wm.manager._visitors.clear()
    wm.manager._visitor_ips.clear()
    wm.manager._visitor_connected_at.clear()


def _agent():
    return db.Agent.create(username=f"live_geo_agent_{db.Agent.select().count()}", password_hash="x", role="agent")


def _mark_live(visitor_id, ip=""):
    wm.manager._visitors[visitor_id] = {object()}
    wm.manager._visitor_connected_at[visitor_id] = "2026-01-01T00:00:00"
    if ip:
        wm.manager._visitor_ips[visitor_id] = ip


def test_visitor_ip_returns_tracked_ip():
    _mark_live("v1", ip="203.0.113.9")
    assert wm.manager.visitor_ip("v1") == "203.0.113.9"


def test_visitor_ip_blank_when_untracked():
    assert wm.manager.visitor_ip("no-such-visitor") == ""


def test_live_visitors_reuses_conversation_geo_without_new_lookup(monkeypatch):
    from server import geoip
    calls = []
    monkeypatch.setattr(geoip, "lookup", lambda ip: calls.append(ip) or {"country": "SHOULD-NOT-BE-USED", "city": ""})

    db.Conversation.create(visitor_id="v2", status="open", country="Turkey", city="Istanbul")
    _mark_live("v2", ip="203.0.113.10")

    agent = _agent()
    result = insights_routes.live_visitors(agent=agent)
    row = next(r for r in result if r["visitor_id"] == "v2")
    assert row["country"] == "Turkey"
    assert row["city"] == "Istanbul"
    assert calls == []  # geoip.lookup never called -- conv's stored geo was reused


def test_live_visitors_falls_back_to_geoip_lookup_for_browsing_visitor(monkeypatch):
    from server import geoip
    monkeypatch.setattr(geoip, "lookup", lambda ip: {"country": "Germany", "city": "Berlin"})

    _mark_live("v3", ip="203.0.113.11")

    agent = _agent()
    result = insights_routes.live_visitors(agent=agent)
    row = next(r for r in result if r["visitor_id"] == "v3")
    assert row["conversation_id"] is None
    assert row["status"] == "browsing"
    assert row["country"] == "Germany"
    assert row["city"] == "Berlin"


def test_live_visitors_blank_geo_when_ip_untracked(monkeypatch):
    from server import geoip
    monkeypatch.setattr(geoip, "lookup", lambda ip: {"country": "SHOULD-NOT-BE-CALLED", "city": ""})

    _mark_live("v4", ip="")  # no IP known to this process

    agent = _agent()
    result = insights_routes.live_visitors(agent=agent)
    row = next(r for r in result if r["visitor_id"] == "v4")
    assert row["country"] == ""
    assert row["city"] == ""
