"""
Cache for the Settings table.

The public /api/config endpoint reads all override settings on every visitor
page load, and those rows change rarely, so we cache them. Two coherence modes:

  • No Redis (single process): a short TTL plus explicit invalidate() on write.
    invalidate() is instant locally; the TTL bounds staleness anyway.

  • Redis (multi-worker / multi-server): a shared version counter. invalidate()
    bumps it; every worker notices the bump on its next read and refetches. This
    makes an admin settings change propagate to ALL workers immediately, instead
    of each waiting out its own local TTL. Costs one tiny Redis GET per read,
    which is fine for this (it's a per-page-load hot path, not per-message).
"""
from __future__ import annotations
import time
import threading

from . import redis_bus

_TTL = 30.0  # seconds (used when Redis is not available)
_lock = threading.Lock()
_cache: dict | None = None
_expires_at: float = 0.0
_cache_version = None  # the redis version stamp this cache was built against


def _fetch() -> dict:
    # Import here to avoid a circular import at module load time.
    from .database import Setting
    return {s.key: s.value for s in Setting.select()}


def get_settings() -> dict:
    """Return {key: value} for all Setting rows, cached. Refetches when the
    shared Redis version changes (cross-worker) or the local TTL expires."""
    global _cache, _expires_at, _cache_version
    now = time.monotonic()
    remote_version = redis_bus.get_version("settings")  # None if no Redis

    with _lock:
        if _cache is not None:
            if remote_version is not None:
                # Redis mode: valid as long as nobody bumped the version.
                if remote_version == _cache_version:
                    return _cache
            elif now < _expires_at:
                # TTL mode: valid until it expires.
                return _cache

    data = _fetch()
    with _lock:
        _cache = data
        _expires_at = time.monotonic() + _TTL
        _cache_version = remote_version
    return data


def invalidate() -> None:
    """Drop the cache immediately (call after writing settings). Also bumps the
    shared Redis version so other workers refetch on their next read."""
    global _cache, _expires_at, _cache_version
    redis_bus.bump_version("settings")
    with _lock:
        _cache = None
        _expires_at = 0.0
        _cache_version = None
