"""
Tiny in-process cache + URL matcher for page/dwell-time proactive bot triggers.

Mirrors bot_matcher.py's pattern: a short-TTL cache of enabled triggers (read
on every /api/config request otherwise), explicitly invalidated whenever an
admin writes to /api/admin/proactive-triggers*.

Matching itself (which URL the visitor is on, how long they've been there) is
evaluated client-side in widget.js — an idle visitor typically has no open
WebSocket connection, so there's nothing server-side to evaluate this against
in real time. url_matches() is exposed here anyway so the admin "test a
pattern" affordance and any future server-side use share one implementation
with the JS port in widget.js.
"""
from __future__ import annotations
import re
import time
import threading

_TTL = 30.0  # seconds
_lock = threading.Lock()
_cache: list[dict] | None = None
_expires_at: float = 0.0


def _load_enabled_triggers() -> list[dict]:
    global _cache, _expires_at
    now = time.monotonic()
    with _lock:
        if _cache is not None and now < _expires_at:
            return _cache

    # Import here to avoid a circular import at module load time.
    from .database import ProactiveTrigger

    triggers = [
        {
            "id": tr.id,
            "name": tr.name,
            "url_pattern": tr.url_pattern,
            "time_on_page_seconds": tr.time_on_page_seconds,
            "message_text": tr.message_text,
            "sender_name": tr.sender_name,
        }
        for tr in ProactiveTrigger.select().where(ProactiveTrigger.is_enabled == True)
        if tr.message_text.strip()
    ]

    with _lock:
        _cache = triggers
        _expires_at = time.monotonic() + _TTL
    return triggers


def invalidate() -> None:
    """Drop the cache immediately (call after writing proactive triggers)."""
    global _cache, _expires_at
    with _lock:
        _cache = None
        _expires_at = 0.0


def enabled_triggers() -> list[dict]:
    """Public-config-ready list of every enabled trigger with a non-empty
    message. Each dict deliberately excludes is_enabled/timestamps — those
    are admin-only bookkeeping, not anything the widget needs."""
    return _load_enabled_triggers()


def url_matches(pattern: str, path: str) -> bool:
    """Glob-style match: '*' matches any run of characters, everything else
    is literal. Kept deliberately simple (no '?'/character classes) since
    the only authoring surface is a plain text input in the admin UI."""
    pattern = (pattern or "*").strip() or "*"
    regex = "^" + "".join(
        ".*" if part == "*" else re.escape(part)
        for part in re.split(r"(\*)", pattern)
    ) + "$"
    return re.match(regex, path or "") is not None
