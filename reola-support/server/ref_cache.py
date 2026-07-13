"""
Generic version of the TTL + Redis-version-stamp cache pattern pioneered in
settings_cache.py, for small read-mostly reference tables (Department,
SLAPolicy, ...) that are read on nearly every conversation-related request
but written only through a handful of admin CRUD endpoints.

settings_cache.py itself is left untouched (it's a single, already-tested
cache with its own call sites) — this is for new cache instances so they
don't each reimplement the same locking/TTL/version-stamp logic.

Same two coherence modes as settings_cache.py:
  • No Redis (single process): a short TTL plus explicit invalidate().
  • Redis (multi-worker): a shared version counter so a write on one worker
    is visible to all workers on their next read, not bounded by the TTL.
"""
from __future__ import annotations
import time
import threading
from typing import Callable, Generic, Optional, TypeVar

from . import redis_bus

T = TypeVar("T")

_DEFAULT_TTL = 30.0  # seconds (used when Redis is not available)


class RefCache(Generic[T]):
    """A single cached value, refetched via `fetch` on expiry/invalidation.

    `name` must be unique across all RefCache/settings_cache instances — it's
    the Redis version-counter key.
    """

    def __init__(self, name: str, fetch: Callable[[], T], ttl: float = _DEFAULT_TTL):
        self._name = name
        self._fetch = fetch
        self._ttl = ttl
        self._lock = threading.Lock()
        self._cache: Optional[T] = None
        self._expires_at: float = 0.0
        self._cache_version = None

    def get(self) -> T:
        now = time.monotonic()
        remote_version = redis_bus.get_version(self._name)  # None if no Redis

        with self._lock:
            if self._cache is not None:
                if remote_version is not None:
                    if remote_version == self._cache_version:
                        return self._cache
                elif now < self._expires_at:
                    return self._cache

        data = self._fetch()
        with self._lock:
            self._cache = data
            self._expires_at = time.monotonic() + self._ttl
            self._cache_version = remote_version
        return data

    def invalidate(self) -> None:
        redis_bus.bump_version(self._name)
        with self._lock:
            self._cache = None
            self._expires_at = 0.0
            self._cache_version = None
