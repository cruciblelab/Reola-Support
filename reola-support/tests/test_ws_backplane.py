"""
Cross-process WebSocket delivery backplane (server/ws_backplane.py +
ConnectionManager's publish/dispatch split).

No real Redis is used: a fake publisher records the (op, payload) envelopes a
process WOULD emit, and dispatch_remote() replays them against a SECOND
manager instance to model "the socket lives on another process". This proves
the two halves compose — publish carries the intent, dispatch resolves it
against the remote process's own sockets — without a Redis dependency in CI.
"""
import asyncio


class _FakeWS:
    def __init__(self):
        self.received = []

    async def send_text(self, text):
        self.received.append(text)


def _mgr():
    from server import ws_manager as wm
    return wm.ConnectionManager()


# ── Single-process default: publisher is None, delivery is purely local ──────

def test_no_publisher_means_no_emit_and_local_delivery_still_works():
    async def run():
        m = _mgr()
        ws = _FakeWS()
        m._visitors = {"v1": {ws}}
        # _publish defaults to None → _emit is a no-op, nothing raises.
        delivered = await m.send_to_visitor("v1", {"type": "ping"})
        assert delivered is True
        assert ws.received, "local visitor socket missed the frame"

    asyncio.run(run())


# ── Publisher wiring: public methods emit the right op + payload ─────────────

def test_public_methods_emit_expected_envelopes():
    async def run():
        m = _mgr()
        emitted = []
        m.set_publisher(lambda op, payload: emitted.append((op, payload)))

        # Give each method something local to deliver to as well.
        m._agents = {7: _FakeWS()}
        m._visitors = {"v": {_FakeWS()}}
        m._watching = {5: {7}}

        await m.send_to_visitor("v", {"a": 1})
        await m.send_to_agent(7, {"a": 2})
        await m.broadcast_to_agents({"a": 3})
        await m.broadcast_to_visitors({"a": 4})
        await m.broadcast_to_watchers(5, {"a": 5})
        await m.broadcast_to_watchers_except(5, {"a": 6}, 99)
        await m.broadcast_to_agents_not_watching(5, {"a": 7})

        ops = [op for op, _ in emitted]
        assert ops == [
            "send_to_visitor", "send_to_agent", "broadcast_to_agents",
            "broadcast_to_visitors", "broadcast_to_watchers",
            "broadcast_to_watchers_except", "broadcast_to_agents_not_watching",
        ]
        # Spot-check a couple of payloads carry their routing args.
        assert dict(emitted)["send_to_visitor"] == {"visitor_id": "v", "data": {"a": 1}}
        assert dict(emitted)["broadcast_to_watchers_except"] == {
            "conversation_id": 5, "data": {"a": 6}, "except_agent_id": 99}

    asyncio.run(run())


# ── The other process: dispatch_remote delivers to ITS sockets, no re-emit ───

def test_dispatch_remote_delivers_to_local_sockets_without_republishing():
    async def run():
        remote = _mgr()
        # The remote process installs a publisher too; dispatch_remote must NOT
        # call it (that would loop the message back onto the bus forever).
        remote_emitted = []
        remote.set_publisher(lambda op, payload: remote_emitted.append((op, payload)))

        v_ws, a_ws = _FakeWS(), _FakeWS()
        remote._visitors = {"v9": {v_ws}}
        remote._agents = {3: a_ws}
        remote._watching = {12: {3}}

        await remote.dispatch_remote("send_to_visitor", {"visitor_id": "v9", "data": {"x": 1}})
        await remote.dispatch_remote("broadcast_to_watchers", {"conversation_id": 12, "data": {"x": 2}})

        assert len(v_ws.received) == 1, "remote visitor socket didn't get the published frame"
        assert len(a_ws.received) == 1, "remote watching-agent socket didn't get the published frame"
        assert remote_emitted == [], "dispatch_remote must not re-publish (would loop)"

    asyncio.run(run())


def test_two_process_visitor_to_agent_roundtrip():
    """The scenario the backplane exists for: visitor on process A, agent on
    process B. A publishes; B's dispatch delivers to the agent's real socket."""
    async def run():
        proc_a, proc_b = _mgr(), _mgr()
        bus = []
        proc_a.set_publisher(lambda op, p: bus.append((op, p)))

        agent_ws = _FakeWS()
        proc_b._agents = {1: agent_ws}
        proc_b._watching = {42: {1}}

        # Visitor (on A) sends a message that fans out to watchers of conv 42.
        # A has no local watcher, so local delivery reaches nobody...
        await proc_a.broadcast_to_watchers(42, {"type": "message", "id": 1})
        assert agent_ws.received == [], "sanity: agent isn't on process A"

        # ...but the intent was published; process B replays it locally.
        for op, payload in bus:
            await proc_b.dispatch_remote(op, payload)
        assert len(agent_ws.received) == 1, "agent on process B never got the visitor's message"

    asyncio.run(run())


# ── Backplane module lifecycle degrades cleanly with no Redis ────────────────

def test_backplane_start_is_noop_without_redis(monkeypatch):
    from server import ws_backplane
    monkeypatch.setattr(ws_backplane, "_redis_url", lambda: "")

    async def run():
        m = _mgr()
        await ws_backplane.start(m)          # must not raise, must not set a publisher
        assert m._publish is None
        await ws_backplane.publish("send_to_agent", {"agent_id": 1, "data": {}})  # no-op
        await ws_backplane.stop()            # idempotent, safe

    asyncio.run(run())
