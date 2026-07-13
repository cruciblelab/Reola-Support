"""Regression test for the one call site that actually triggers a push in
production: a new visitor message on a conversation assigned to an agent
who has no admin-panel WS connection at all (routes/chat/visitor_ws.py).
Drives the real /ws/visitor/{id} endpoint via TestClient (single visitor
socket, no agent socket involved, so this doesn't hit the cross-socket
hang test_assigned_agent_presence.py's docstring warns about)."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from server import database as db
from server import web_push
import server.main as m


def _client():
    return TestClient(m.app)


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.Agent.delete().execute()
    yield
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.Agent.delete().execute()


def test_new_message_on_assigned_conversation_triggers_push_when_agent_offline(monkeypatch):
    agent = db.Agent.create(username="wp_trigger_agent", password_hash="x", role="agent")
    visitor_id = "v4_" + "e" * 32
    db.Conversation.create(visitor_id=visitor_id, status="assigned", assigned_to=agent)

    calls = []
    done = threading.Event()

    async def _fake_notify(agent_id, title, body, url=""):
        calls.append((agent_id, title, body, url))
        done.set()

    monkeypatch.setattr(web_push, "notify_agent_if_offline", _fake_notify)

    client = _client()
    with client.websocket_connect(f"/ws/visitor/{visitor_id}") as ws:
        ws.send_json({"type": "message", "content": "Hello, I need help"})
        # Drain the server's own acks/broadcasts back to this same socket
        # (message ack etc.) so the connection stays alive long enough for
        # the server-side asyncio.create_task to actually run.
        try:
            ws.receive_json()
        except Exception:
            pass

    done.wait(timeout=5)
    assert calls, "notify_agent_if_offline was never called for the assigned agent"
    assert calls[0][0] == agent.id


def test_no_push_attempted_when_conversation_unassigned(monkeypatch):
    visitor_id = "v4_" + "f" * 32
    db.Conversation.create(visitor_id=visitor_id, status="open")

    calls = []

    async def _fake_notify(*a, **kw):
        calls.append(a)

    monkeypatch.setattr(web_push, "notify_agent_if_offline", _fake_notify)

    client = _client()
    with client.websocket_connect(f"/ws/visitor/{visitor_id}") as ws:
        ws.send_json({"type": "message", "content": "Anyone there?"})
        try:
            ws.receive_json()
        except Exception:
            pass
        time.sleep(0.2)

    assert calls == []
