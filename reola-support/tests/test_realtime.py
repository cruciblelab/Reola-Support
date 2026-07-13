"""
Realtime delivery tests (Faz 2): broadcast must not suffer head-of-line
blocking, and a stuck socket must never hold up a broadcast or shutdown.
"""
import asyncio
import time


class _FakeWS:
    def __init__(self, behavior="ok"):
        self.behavior = behavior
        self.received = []
        self.closed = None

    async def send_text(self, text):
        if self.behavior == "slow":
            await asyncio.sleep(5)        # far longer than the send timeout
        elif self.behavior == "boom":
            raise RuntimeError("dead socket")
        self.received.append(text)

    async def close(self, code=1000):
        if self.behavior == "slow":
            await asyncio.sleep(5)
        self.closed = code


def test_broadcast_has_no_head_of_line_blocking():
    from server import ws_manager as wm
    wm._SEND_TIMEOUT = 0.3

    async def run():
        m = wm.ConnectionManager()
        fast1, fast2 = _FakeWS(), _FakeWS()
        slow, dead = _FakeWS("slow"), _FakeWS("boom")
        m._agents = {1: fast1, 2: slow, 3: dead, 4: fast2}

        t0 = time.monotonic()
        await m.broadcast_to_agents({"type": "ping"})
        dt = time.monotonic() - t0

        assert dt < 1.0, f"slow socket blocked the broadcast ({dt:.2f}s)"
        assert fast1.received and fast2.received, "fast sockets missed the message"
        assert 2 not in m._agents and 3 not in m._agents, "slow/dead not pruned"
        assert 1 in m._agents and 4 in m._agents, "fast sockets wrongly pruned"

    asyncio.run(run())


def test_graceful_shutdown_closes_and_clears():
    from server import ws_manager as wm
    wm._SEND_TIMEOUT = 0.3

    async def run():
        m = wm.ConnectionManager()
        ok, stuck = _FakeWS(), _FakeWS("slow")
        m._visitors = {"v": {ok}}
        m._agents = {1: stuck}

        t0 = time.monotonic()
        await m.close_all()
        dt = time.monotonic() - t0

        assert dt < 1.0, f"stuck socket blocked shutdown ({dt:.2f}s)"
        assert ok.closed == 1001, "clean socket not closed with going-away code"
        assert m._visitors == {} and m._agents == {}, "registries not cleared"

    asyncio.run(run())


def test_visitor_ws_rejects_malformed_visitor_id():
    """visitor_id is fully client-supplied; a malformed one must be rejected
    before any per-visitor state (the lock map in chat.py) is allocated for
    it, otherwise an attacker could grow that map without bound by opening
    one socket per random id."""
    import asyncio
    from server.routes import chat

    class _FakeWS:
        def __init__(self):
            self.closed_code = None

        async def close(self, code=1000):
            self.closed_code = code

    ws = _FakeWS()
    asyncio.run(chat.visitor_ws(ws, "not-a-valid-id"))
    assert ws.closed_code == 4400
    assert "not-a-valid-id" not in chat._visitor_conv_locks
