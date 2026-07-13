"""
Optional Redis backplane for shared state across processes / servers.

Design goal: Redis is OPTIONAL. A small single-VPS deployment can run with no
Redis at all — every consumer of this module must degrade gracefully to its own
in-process behaviour when get_client() returns None. Set server.redis_url (or
the REDIS_URL env var) to switch shared state (rate limits, cache-version
stamps, and the WebSocket pub/sub delivery backplane) onto Redis so multiple
workers / servers stay coherent.

This module exposes a *synchronous* client (used by the rate limiter, which is
called from both sync and async code paths). The async pub/sub client for the
cross-process WS delivery backplane lives in server/ws_backplane.py.
"""
from __future__ import annotations
import sys
import logging
import threading
from typing import Optional

from .config import config

_log = logging.getLogger("reola_support")

_lock = threading.Lock()
_client = None          # the live redis.Redis instance, or None
_initialised = False    # have we attempted connection yet?
_warned = False


def _try_connect():
    global _client, _warned
    url = (config.server.redis_url or "").strip()
    if not url:
        return None
    try:
        import redis  # redis-py
    except ImportError:
        if not _warned:
            _log.warning("REDIS_URL is set but the 'redis' package is not "
                         "installed — falling back to in-memory state.")
            _warned = True
        return None
    try:
        client = redis.Redis.from_url(
            url,
            socket_timeout=2,
            socket_connect_timeout=2,
            decode_responses=True,
            health_check_interval=30,
        )
        client.ping()  # fail fast if unreachable
        _log.info("Redis connected — shared state enabled.")
        return client
    except Exception as e:
        if not _warned:
            _log.warning("could not connect to Redis (%s); falling back to "
                         "in-memory state.", e)
            _warned = True
        return None


def get_client():
    """Return the shared Redis client, or None when Redis is not configured /
    reachable. Callers MUST handle None by using their in-process fallback.

    Connection is attempted once and cached. If that first attempt fails we
    cache None for the process lifetime rather than retrying on every call,
    which would add latency to a hot path; a restart re-attempts.
    """
    global _client, _initialised
    if _initialised:
        return _client
    with _lock:
        if _initialised:
            return _client
        _client = _try_connect()
        _initialised = True
    return _client


def enabled() -> bool:
    return get_client() is not None


def acquire_lock(name: str, ttl_seconds: int) -> bool:
    """Best-effort distributed lock for "only one worker should do this".

    Returns True if THIS caller may proceed. With Redis, exactly one caller
    wins the SET NX per TTL window. Without Redis (or on a Redis error) it
    returns True — the single-process assumption holds, and the protected work
    is expected to be idempotent so redundant runs are harmless, just wasteful.
    """
    client = get_client()
    if client is None:
        return True
    try:
        return bool(client.set(f"lock:{name}", "1", nx=True, ex=ttl_seconds))
    except Exception:
        return True


def refresh_lock(name: str, ttl_seconds: int) -> bool:
    """Extend a lock THIS process already holds. acquire_lock() can't serve
    that purpose: the holder calling it again sees the key exists and gets
    False, incorrectly conceding leadership to itself. This instead resets
    the TTL and reports whether the key still existed — a holder refreshing
    on a cadence shorter than the TTL keeps leadership; a crashed holder
    simply stops refreshing and the lock expires for someone else.

    Without Redis (or on a Redis error) returns True, matching
    acquire_lock's single-process assumption.
    """
    client = get_client()
    if client is None:
        return True
    try:
        return bool(client.expire(f"lock:{name}", ttl_seconds))
    except Exception:
        return True


def release_lock(name: str) -> None:
    """Voluntarily give up a lock so another worker can take over
    immediately instead of waiting out the TTL. No-op without Redis."""
    client = get_client()
    if client is None:
        return
    try:
        client.delete(f"lock:{name}")
    except Exception:
        pass


def bump_version(name: str) -> None:
    """Increment a shared version counter (used for cross-worker cache
    invalidation). No-op without Redis."""
    client = get_client()
    if client is None:
        return
    try:
        client.incr(f"ver:{name}")
    except Exception:
        pass


def get_version(name: str):
    """Read a shared version counter, or None if Redis is unavailable."""
    client = get_client()
    if client is None:
        return None
    try:
        return client.get(f"ver:{name}")
    except Exception:
        return None
