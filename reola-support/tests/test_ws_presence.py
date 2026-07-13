"""Tests for the optional cross-process presence registry (ws_presence.py) and
ConnectionManager's union of local + Redis presence. Uses a tiny in-memory fake
Redis (the real one isn't available in CI) and swaps ws_presence.ORIGIN to
stand in for different worker processes writing to the same store."""
import time
import pytest

from server import ws_presence, redis_bus


class _FakeRedis:
    """Just the ZSET + hash ops ws_presence uses, in memory."""
    def __init__(self):
        self.z = {}   # key -> {member: score}
        self.h = {}   # key -> {field: value}

    def zadd(self, key, mapping):
        self.z.setdefault(key, {}).update(mapping)

    def zrem(self, key, member):
        self.z.get(key, {}).pop(member, None)

    def zrangebyscore(self, key, mn, mx):
        hi = float("inf") if mx == "+inf" else float(mx)
        return [m for m, s in self.z.get(key, {}).items() if mn <= s <= hi]

    def zremrangebyscore(self, key, mn, mx):
        d = self.z.get(key, {})
        for m in [m for m, s in d.items() if mn <= s <= mx]:
            d.pop(m, None)

    def expire(self, key, ttl):
        pass

    def hset(self, key, field=None, value=None, mapping=None):
        h = self.h.setdefault(key, {})
        if mapping:
            h.update(mapping)
        elif field is not None:
            h[field] = value

    def hdel(self, key, field):
        self.h.get(key, {}).pop(field, None)

    def hgetall(self, key):
        return dict(self.h.get(key, {}))


@pytest.fixture()
def fake(monkeypatch):
    r = _FakeRedis()
    monkeypatch.setattr(redis_bus, "get_client", lambda: r)
    monkeypatch.setattr(redis_bus, "enabled", lambda: True)
    yield r


# ── active / inactive ─────────────────────────────────────────────────────────

def test_inactive_returns_none(monkeypatch):
    monkeypatch.setattr(redis_bus, "get_client", lambda: None)
    monkeypatch.setattr(redis_bus, "enabled", lambda: False)
    assert ws_presence.active() is False
    assert ws_presence.agent_count() is None
    assert ws_presence.online_agent_ids() is None
    assert ws_presence.visitor_online("v1") is None
    assert ws_presence.live_visitors() is None


# ── single process ────────────────────────────────────────────────────────────

def test_mark_and_query_agents(fake):
    ws_presence.mark_agent(5, True)
    ws_presence.mark_agent(9, True)
    assert ws_presence.online_agent_ids() == {5, 9}
    assert ws_presence.agent_count() == 2
    ws_presence.mark_agent(5, False)
    assert ws_presence.online_agent_ids() == {9}


def test_visitor_id_with_colon_roundtrips(fake):
    # The email channel uses visitor_ids like "email:foo@bar" — the \x00
    # separator must not be confused by the colon.
    ws_presence.mark_visitor("email:foo@bar.test", True, "2026-01-01T00:00:00")
    assert ws_presence.visitor_online("email:foo@bar.test") is True
    assert ws_presence.visitor_count() == 1
    assert ws_presence.live_visitors()["email:foo@bar.test"] == "2026-01-01T00:00:00"
    ws_presence.mark_visitor("email:foo@bar.test", False)
    assert ws_presence.visitor_online("email:foo@bar.test") is False


# ── cross-process aggregation ─────────────────────────────────────────────────

def test_agents_aggregate_across_processes(fake, monkeypatch):
    # Worker A reports agent 1; worker B reports agent 2 and (also) agent 1.
    monkeypatch.setattr(ws_presence, "ORIGIN", "workerA")
    ws_presence.mark_agent(1, True)
    monkeypatch.setattr(ws_presence, "ORIGIN", "workerB")
    ws_presence.mark_agent(2, True)
    ws_presence.mark_agent(1, True)
    # Distinct union across both workers.
    assert ws_presence.online_agent_ids() == {1, 2}
    assert ws_presence.agent_count() == 2
    # Agent 1 leaving worker B still leaves it online via worker A.
    ws_presence.mark_agent(1, False)  # removes only workerB:1
    assert ws_presence.online_agent_ids() == {1, 2}


def test_stale_members_are_excluded(fake):
    ws_presence.mark_agent(7, True)
    # Backdate its score past the staleness window.
    key = list(fake.z.keys())[0]
    member = list(fake.z[key].keys())[0]
    fake.z[key][member] = time.time() - (ws_presence.STALE_SECONDS + 10)
    assert ws_presence.online_agent_ids() == set()


def test_heartbeat_refreshes_and_prunes(fake):
    # A stale member from a dead worker + our own live agents.
    fake.z["pres:agents"] = {"deadworker\x003": time.time() - 999}
    ws_presence.heartbeat([1, 2], [("v1", "2026-01-01T00:00:00")])
    assert ws_presence.online_agent_ids() == {1, 2}   # 3 pruned, 1/2 fresh
    assert ws_presence.visitor_online("v1") is True


# ── ConnectionManager union with local ────────────────────────────────────────

def test_manager_unions_local_and_remote(fake, monkeypatch):
    from server.ws_manager import ConnectionManager
    m = ConnectionManager()
    # Remote worker reports agent 2; local process holds agent 1 (no real socket).
    monkeypatch.setattr(ws_presence, "ORIGIN", "remote")
    ws_presence.mark_agent(2, True)
    monkeypatch.setattr(ws_presence, "ORIGIN", "local")
    m._agents[1] = object()  # simulate a local socket
    assert set(m.online_agents()) == {1, 2}
    assert m.agent_count() == 2
    # A visitor live only on the remote worker still reads as online locally.
    ws_presence.mark_visitor("v-remote", True)
    assert m.visitor_online("v-remote") is True
