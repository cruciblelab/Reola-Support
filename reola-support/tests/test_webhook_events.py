"""Regression tests for the expanded webhook event coverage: conversation
close (admin single/bulk + public API), agent assignment (admin manual +
automation auto-assign), and rating submission each fire the matching
webhook_sender.fire_event call. fire_event is patched on the *consuming*
module's own namespace (each does `from ...webhook_sender import fire_event`,
a name binding — patching webhook_sender.fire_event itself wouldn't affect
the already-bound name in these modules)."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from server import database as db
from server.config import config
import server.main as m
from server.routes.admin import conversations as conversations_routes
from server.routes.admin._schemas import AssignRequest, CloseRequest


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.Conversation.delete().execute()
    db.Agent.delete().execute()
    db.ApiKey.delete().execute()
    yield
    db.Conversation.delete().execute()
    db.ApiKey.delete().execute()
    db.Agent.delete().execute()


def _agent(**over):
    defaults = dict(username=f"wh_evt_agent_{db.Agent.select().count()}", password_hash="x", role="admin")
    defaults.update(over)
    return db.Agent.create(**defaults)


# ── admin single assign/close ─────────────────────────────────────────────────

def test_assign_conversation_fires_agent_assigned_event(monkeypatch):
    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(conversations_routes, "fire_event", _fake)

    agent = _agent()
    conv = db.Conversation.create(visitor_id="v_evt_1", status="open")
    asyncio.run(conversations_routes.assign_conversation(AssignRequest(conversation_id=conv.id), agent=agent))

    assert any(e == "agent_assigned" and d["conversation_id"] == conv.id for e, d in calls)


def test_close_conversation_fires_conversation_closed_event(monkeypatch):
    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(conversations_routes, "fire_event", _fake)

    agent = _agent()
    conv = db.Conversation.create(visitor_id="v_evt_2", status="open")
    asyncio.run(conversations_routes.close_conversation(CloseRequest(conversation_id=conv.id), agent=agent))

    assert any(e == "conversation_closed" and d["conversation_id"] == conv.id for e, d in calls)


# ── bulk close/assign ──────────────────────────────────────────────────────────

def test_bulk_close_fires_conversation_closed_per_conversation(monkeypatch):
    from server.routes.admin._schemas import BulkActionRequest

    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(conversations_routes, "fire_event", _fake)

    agent = _agent()
    conv1 = db.Conversation.create(visitor_id="v_evt_3", status="open")
    conv2 = db.Conversation.create(visitor_id="v_evt_4", status="open")
    asyncio.run(conversations_routes.bulk_action(
        BulkActionRequest(conversation_ids=[conv1.id, conv2.id], action="close"), agent=agent))

    fired_ids = {d["conversation_id"] for e, d in calls if e == "conversation_closed"}
    assert fired_ids == {conv1.id, conv2.id}


def test_bulk_assign_fires_agent_assigned_per_conversation(monkeypatch):
    from server.routes.admin._schemas import BulkActionRequest

    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(conversations_routes, "fire_event", _fake)

    agent = _agent()
    conv1 = db.Conversation.create(visitor_id="v_evt_5", status="open")
    asyncio.run(conversations_routes.bulk_action(
        BulkActionRequest(conversation_ids=[conv1.id], action="assign"), agent=agent))

    assert any(e == "agent_assigned" and d["conversation_id"] == conv1.id for e, d in calls)


# ── public API close ───────────────────────────────────────────────────────────

def test_public_api_close_fires_conversation_closed_event(monkeypatch):
    import json
    import server.routes.public_api as public_api_module
    from server import api_keys as api_keys_lib

    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(public_api_module, "fire_event", _fake)

    full_secret, prefix, key_hash = api_keys_lib.generate_key()
    db.ApiKey.create(name="evt-test", key_prefix=prefix, key_hash=key_hash,
                      scopes=json.dumps(["read", "write"]), is_enabled=True)
    conv = db.Conversation.create(visitor_id="v_evt_6", status="open")

    client = TestClient(m.app)
    r = client.post(f"/api/v1/conversations/{conv.id}/close", headers={"X-API-Key": full_secret})
    assert r.status_code == 200
    assert any(e == "conversation_closed" and d["conversation_id"] == conv.id for e, d in calls)


# ── rating submission ──────────────────────────────────────────────────────────

def test_submit_rating_fires_rating_submitted_event(monkeypatch):
    import server.routes.chat.rest as rest_module

    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(rest_module, "fire_event", _fake)

    conv = db.Conversation.create(visitor_id="v_evt_7", status="closed")
    client = TestClient(m.app)
    r = client.post(f"/api/rating/{conv.id}", json={"score": 5, "comment": "great", "visitor_id": "v_evt_7"})
    assert r.status_code == 200
    assert any(e == "rating_submitted" and d["conversation_id"] == conv.id and d["score"] == 5 for e, d in calls)


# ── automation auto-assign ──────────────────────────────────────────────────────

def test_automation_assign_agent_action_fires_agent_assigned_event(monkeypatch):
    from server import automation_actions

    calls = []
    async def _fake(event_type, data):
        calls.append((event_type, data))
    monkeypatch.setattr(automation_actions, "fire_event", _fake)

    agent = _agent(role="agent")
    conv = db.Conversation.create(visitor_id="v_evt_8", status="open")
    matched = [{"id": 1, "name": "Auto-assign rule",
                "actions": [{"type": "assign_agent", "agent_id": agent.id}]}]
    asyncio.run(automation_actions.run_actions(conv, matched, reply_already_sent=True))

    assert any(e == "agent_assigned" and d["conversation_id"] == conv.id and d["agent"]["id"] == agent.id
               for e, d in calls)
