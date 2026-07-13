"""
A visitor whose conversation is durably assigned to a specific agent
(Conversation.assigned_to/status) should be told when THAT agent's WS
connects/disconnects, even while other agents stay online and the
pre-existing global "any agent online/offline" broadcast (which only fires
on the 0<->1 transition) stays silent.

Drives server.routes.chat.agent_ws directly with fake WebSocket objects
(same approach as tests/test_realtime.py) instead of FastAPI's TestClient.
TestClient gives each websocket_connect() its own private thread + event
loop (see starlette.testclient.WebSocketTestSession._run), so cross-socket
sends (an agent's disconnect handler pushing into a *visitor's* queue) hang
forever once more than one socket has cycled through it — a test-harness
artifact, not a real bug (production uvicorn runs every connection on one
shared loop). Calling the route coroutine directly avoids that entirely.
"""
import asyncio
import json

import pytest
from fastapi import WebSocketDisconnect


class _FakeAgentWS:
    """Accepts, then immediately disconnects — just enough to drive both
    the connect-phase and the except-WebSocketDisconnect phase of agent_ws
    in a single await."""

    async def accept(self):
        pass

    async def receive_text(self):
        raise WebSocketDisconnect()

    async def send_text(self, text):
        # broadcast_to_agents fans out to every live agent socket,
        # including this connection's own — must tolerate that.
        pass

    async def close(self, code=1000):
        pass


class _FakeVisitorWS:
    def __init__(self):
        self.received = []

    async def send_text(self, text):
        self.received.append(json.loads(text))

    async def close(self, code=1000):
        pass


class _FakeOnlineAgentSocket:
    """A second agent's already-connected socket — just needs to survive
    broadcast_to_agents' fan-out (manager._fanout calls send_text on every
    live agent socket, including this stand-in one)."""

    async def send_text(self, text):
        pass

    async def close(self, code=1000):
        pass


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.Agent.delete().execute()
    from server import ws_manager as wm
    wm.manager._visitors.clear()
    wm.manager._agents.clear()


def _make_agent(username):
    from server import database as db, auth
    agent = db.Agent.create(username=username, password_hash="x", role="agent")
    return agent, auth.create_token(agent.id, agent.role)


def _register_visitor(visitor_id):
    from server import ws_manager as wm
    fake_ws = _FakeVisitorWS()
    wm.manager._visitors[visitor_id] = {fake_ws}
    return fake_ws


def test_assigned_agent_gets_targeted_signals_others_dont():
    from server import database as db
    from server.routes.chat import agent_ws

    agent1, token1 = _make_agent("a1")
    agent2, _token2 = _make_agent("a2")
    visitor_id = "v_" + "c" * 32
    db.Conversation.create(visitor_id=visitor_id, status="assigned", assigned_to=agent1)
    fake_visitor_ws = _register_visitor(visitor_id)

    async def run():
        # agent2 is already "online" (no assignment to our conversation) so
        # that agent1 connecting/disconnecting is NOT the 0<->1 transition —
        # the global broadcast must stay silent and only the targeted
        # signal should reach the visitor.
        from server import ws_manager as wm
        wm.manager._agents[agent2.id] = _FakeOnlineAgentSocket()

        await agent_ws(_FakeAgentWS(), token1)

    asyncio.run(run())

    types = [m["type"] for m in fake_visitor_ws.received]
    assert "agent_online" not in types, "global broadcast fired despite agent2 already online"
    assert "agent_offline" not in types, "global broadcast fired despite agent2 still online"
    assert types.count("assigned_agent_online") == 1
    assert types.count("assigned_agent_offline") == 1


def test_unassigned_agent_sends_no_targeted_signal():
    from server import database as db
    from server.routes.chat import agent_ws

    agent1, token1 = _make_agent("a1")
    other_agent, _ = _make_agent("a2")
    visitor_id = "v_" + "d" * 32
    # Conversation assigned to a DIFFERENT agent than the one connecting.
    db.Conversation.create(visitor_id=visitor_id, status="assigned", assigned_to=other_agent)
    fake_visitor_ws = _register_visitor(visitor_id)

    async def run():
        await agent_ws(_FakeAgentWS(), token1)

    asyncio.run(run())

    types = [m["type"] for m in fake_visitor_ws.received]
    assert "assigned_agent_online" not in types
    assert "assigned_agent_offline" not in types
    # agent1 was the only agent: this IS the 0->1->0 transition, so the
    # global broadcast still fires as before.
    assert types.count("agent_online") == 1
    assert types.count("agent_offline") == 1
