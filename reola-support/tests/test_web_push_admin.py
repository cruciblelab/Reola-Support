"""Tests for server/routes/admin/web_push.py: subscribe/unsubscribe scoping
to the calling agent's own rows only (one agent can never touch another's
subscription even by replaying its endpoint), and the test-notification
route's error surface when nothing is registered / delivery fails
everywhere."""
import pytest
from fastapi import HTTPException

from server import database as db
from server import web_push as web_push_engine
from server.routes.admin import web_push as web_push_routes
from server.routes.admin._schemas import PushSubscribeRequest, PushSubscribeKeys, PushUnsubscribeRequest


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.PushSubscription.delete().execute()
    db.Agent.delete().execute()
    db.Setting.delete().where(
        db.Setting.key.in_([web_push_engine._PRIVATE_KEY_SETTING, web_push_engine._PUBLIC_KEY_SETTING])
    ).execute()
    yield
    db.PushSubscription.delete().execute()
    db.Setting.delete().where(
        db.Setting.key.in_([web_push_engine._PRIVATE_KEY_SETTING, web_push_engine._PUBLIC_KEY_SETTING])
    ).execute()


def _agent():
    return db.Agent.create(username=f"wp_route_agent_{db.Agent.select().count()}", password_hash="x", role="agent")


def _keys():
    return PushSubscribeKeys(
        p256dh="BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM",
        auth="tBHItJI5svbpez7KI4CCXg",
    )


# ── vapid-public-key ──────────────────────────────────────────────────────────

def test_vapid_public_key_route_returns_key():
    agent = _agent()
    result = web_push_routes.get_vapid_public_key(agent=agent)
    assert result["public_key"]


# ── subscribe / list / unsubscribe ────────────────────────────────────────────

def test_subscribe_creates_row():
    agent = _agent()
    req = PushSubscribeRequest(endpoint="https://push.example.test/x", keys=_keys(), user_agent="Chrome/1")
    result = web_push_routes.subscribe(req, agent=agent)
    assert result == {"ok": True}
    row = db.PushSubscription.get(db.PushSubscription.endpoint == "https://push.example.test/x")
    assert row.agent_id == agent.id
    assert row.user_agent == "Chrome/1"


def test_subscribe_same_endpoint_reassigns_to_new_agent():
    """A browser re-subscribing under a different logged-in agent (shared
    computer) must move the registration, not duplicate/conflict on the
    unique endpoint."""
    agent1 = _agent()
    agent2 = _agent()
    endpoint = "https://push.example.test/shared"
    web_push_routes.subscribe(PushSubscribeRequest(endpoint=endpoint, keys=_keys()), agent=agent1)
    web_push_routes.subscribe(PushSubscribeRequest(endpoint=endpoint, keys=_keys()), agent=agent2)
    assert db.PushSubscription.select().where(db.PushSubscription.endpoint == endpoint).count() == 1
    row = db.PushSubscription.get(db.PushSubscription.endpoint == endpoint)
    assert row.agent_id == agent2.id


def test_list_subscriptions_scoped_to_current_agent():
    agent1 = _agent()
    agent2 = _agent()
    web_push_routes.subscribe(PushSubscribeRequest(endpoint="https://push.example.test/a1", keys=_keys()), agent=agent1)
    web_push_routes.subscribe(PushSubscribeRequest(endpoint="https://push.example.test/a2", keys=_keys()), agent=agent2)
    result = web_push_routes.list_subscriptions(agent=agent1)
    assert len(result) == 1


def test_unsubscribe_removes_own_row():
    agent = _agent()
    endpoint = "https://push.example.test/mine"
    web_push_routes.subscribe(PushSubscribeRequest(endpoint=endpoint, keys=_keys()), agent=agent)
    result = web_push_routes.unsubscribe(PushUnsubscribeRequest(endpoint=endpoint), agent=agent)
    assert result == {"ok": True}
    assert db.PushSubscription.select().count() == 0


def test_unsubscribe_cannot_remove_another_agents_row():
    agent1 = _agent()
    agent2 = _agent()
    endpoint = "https://push.example.test/not-yours"
    web_push_routes.subscribe(PushSubscribeRequest(endpoint=endpoint, keys=_keys()), agent=agent1)
    web_push_routes.unsubscribe(PushUnsubscribeRequest(endpoint=endpoint), agent=agent2)
    # Still there -- agent2's delete was scoped to agent2's own rows and matched nothing.
    assert db.PushSubscription.select().where(db.PushSubscription.endpoint == endpoint).count() == 1


# ── test notification ─────────────────────────────────────────────────────────

def test_send_test_400_when_no_subscriptions():
    agent = _agent()
    with pytest.raises(HTTPException) as exc:
        web_push_routes.send_test(agent=agent)
    assert exc.value.status_code == 400


def test_send_test_502_when_delivery_fails_everywhere(monkeypatch):
    agent = _agent()
    web_push_routes.subscribe(PushSubscribeRequest(endpoint="https://push.example.test/dead", keys=_keys()), agent=agent)
    monkeypatch.setattr(web_push_engine, "notify_agent", lambda *a, **kw: 0)
    with pytest.raises(HTTPException) as exc:
        web_push_routes.send_test(agent=agent)
    assert exc.value.status_code == 502


def test_send_test_succeeds(monkeypatch):
    agent = _agent()
    web_push_routes.subscribe(PushSubscribeRequest(endpoint="https://push.example.test/live", keys=_keys()), agent=agent)
    monkeypatch.setattr(web_push_engine, "notify_agent", lambda *a, **kw: 1)
    result = web_push_routes.send_test(agent=agent)
    assert result == {"ok": True, "sent": 1}
