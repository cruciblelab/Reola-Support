"""
Generic sliding-window rate limiter for public, unauthenticated endpoints.

Two backends behind one `allow()` call:
  • Redis (when configured) — a single shared window across every worker and
    every server, so a limit of "20 / 10 min" really means 20 cluster-wide.
    This is what makes the limits correct under multi-process / multi-server.
  • In-memory (fallback) — the original per-process sliding window, used when
    Redis isn't configured or is unreachable. Correct for a single process;
    weakens proportionally to the number of processes (each counts its own).

Callers don't need to know which backend is active — `allow()` picks at runtime
and silently falls back to in-memory if a Redis call fails, so a Redis blip
degrades protection rather than breaking the endpoint.
"""
from __future__ import annotations
import time
import random
from threading import Lock

from . import redis_bus

# ── In-memory backend ─────────────────────────────────────────────────────────
_store: dict[str, list[float]] = {}
_lock = Lock()


def _allow_memory(key: str, max_count: int, window_seconds: float) -> bool:
    now = time.monotonic()
    with _lock:
        ts = [t for t in _store.get(key, []) if now - t < window_seconds]
        if len(ts) >= max_count:
            _store[key] = ts
            return False
        ts.append(now)
        _store[key] = ts
        return True


# ── Redis backend ─────────────────────────────────────────────────────────────
# Atomic sliding window via a sorted set of timestamps. Done as a Lua script so
# the trim → count → add sequence can't race between concurrent requests.
_LUA_SLIDING = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local maxc = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= maxc then
  return 0
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, math.ceil(window))
return 1
"""


def _allow_redis(client, key: str, max_count: int, window_seconds: float) -> bool:
    now_ms = int(time.time() * 1000)
    window_ms = int(window_seconds * 1000)
    member = f"{now_ms}-{random.randint(0, 1_000_000)}"
    res = client.eval(_LUA_SLIDING, 1, f"rl:{key}", now_ms, window_ms, max_count, member)
    return bool(res)


# ── Public API ────────────────────────────────────────────────────────────────
def allow(key: str, max_count: int, window_seconds: float) -> bool:
    """Return True if another action under `key` is allowed right now (and
    record it). False if the limit for the current window is already reached.

    Uses Redis when available for a cluster-wide window; otherwise an in-process
    window. A Redis failure falls back to the in-memory backend for that call.
    """
    client = redis_bus.get_client()
    if client is not None:
        try:
            return _allow_redis(client, key, max_count, window_seconds)
        except Exception:
            # Redis hiccup — don't fail the request, fall back to local window.
            return _allow_memory(key, max_count, window_seconds)
    return _allow_memory(key, max_count, window_seconds)
