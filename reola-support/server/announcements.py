"""Tiny in-process cache of published Announcement rows for /api/config.

Mirrors proactive.py's pattern exactly (short-TTL cache, explicit invalidate()
called by the admin route on every write) but is intentionally a separate
module/cache from proactive.py — Announcements (News/Notifications) are a
distinct content system from page/dwell-time proactive trigger messages and
must not share matching, caching, or client-side dedup state with them.

Bubble re-show throttling (display_rule/throttle_hours) is evaluated entirely
client-side in widget.js using its own localStorage key; this module only
decides which announcements are currently "live" (published and inside their
starts_at/ends_at window).
"""
from __future__ import annotations
import time
import threading

from .clock import utcnow

_TTL = 30.0  # seconds
_lock = threading.Lock()
_cache: list[dict] | None = None
_expires_at: float = 0.0


def _load_live_announcements() -> list[dict]:
    global _cache, _expires_at
    now = time.monotonic()
    with _lock:
        if _cache is not None and now < _expires_at:
            return _cache

    # Import here to avoid a circular import at module load time.
    from .database import Announcement

    server_now = utcnow()
    items = [
        {
            "id": a.id,
            "kind": a.kind,
            "title": a.title,
            "body": a.body,
            "icon_emoji": a.icon_emoji,
            "show_as_bubble": a.show_as_bubble,
            "url_pattern": a.url_pattern,
            "time_on_page_seconds": a.time_on_page_seconds,
            "display_rule": a.display_rule,
            "throttle_hours": a.throttle_hours,
        }
        for a in Announcement.select().where(Announcement.is_published == True)
                              .order_by(Announcement.sort_order, Announcement.id.desc())
        if (a.starts_at is None or a.starts_at <= server_now)
        and (a.ends_at is None or a.ends_at >= server_now)
    ]

    with _lock:
        _cache = items
        _expires_at = time.monotonic() + _TTL
    return items


def invalidate() -> None:
    """Drop the cache immediately (call after writing announcements)."""
    global _cache, _expires_at
    with _lock:
        _cache = None
        _expires_at = 0.0


def live_announcements() -> list[dict]:
    """Public-config-ready list of every currently published, in-window
    announcement. Each dict excludes is_published/created_by/timestamps —
    those are admin-only bookkeeping, not anything the widget needs."""
    return _load_live_announcements()
