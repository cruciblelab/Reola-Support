"""Data retention policy + legal holds + DSAR export — the enterprise/
compliance layer. Reuses visitor_data.py's snapshot/delete core (the same
code the manual "delete visitor data" admin routes call) so an automated
purge still leaves an independently-restorable archive row per visitor,
exactly like a manual delete does.

Retention policy is stored as plain Setting rows (mirrors seo_tools.py's
_set_setting/get_config pattern) so it propagates to every worker through
the existing settings cache with no extra plumbing.
"""
from __future__ import annotations
from datetime import timedelta
from peewee import fn

from .clock import utcnow
from .database import (
    Setting, LegalHold, Conversation, VisitorPageView, OfflineMessage,
)
from . import visitor_data

_ENABLED_KEY = "data_retention_enabled"
_DAYS_KEY = "data_retention_days"
_LAST_RUN_KEY = "data_retention_last_run_at"
_LAST_RUN_COUNT_KEY = "data_retention_last_run_count"

_DEFAULT_DAYS = 365
_MIN_DAYS = 30  # floor against a fat-fingered "0" nuking everything on the next tick


def _set_setting(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def get_retention_config() -> dict:
    """Current policy, defaults applied. Read from the settings cache (cheap)
    so the background loop can check it every tick without hitting the DB."""
    from .settings_cache import get_settings
    s = get_settings()
    try:
        days = max(_MIN_DAYS, int(s.get(_DAYS_KEY, "") or _DEFAULT_DAYS))
    except (TypeError, ValueError):
        days = _DEFAULT_DAYS
    return {
        "enabled": s.get(_ENABLED_KEY, "") == "1",
        "days": days,
        "last_run_at": s.get(_LAST_RUN_KEY, ""),
        "last_run_count": int(s.get(_LAST_RUN_COUNT_KEY, "") or 0),
    }


def set_retention_config(*, enabled: bool | None = None, days: int | None = None) -> dict:
    if enabled is not None:
        _set_setting(_ENABLED_KEY, "1" if enabled else "0")
    if days is not None:
        _set_setting(_DAYS_KEY, str(max(_MIN_DAYS, int(days))))
    from .settings_cache import invalidate as _inv
    _inv()
    return get_retention_config()


def has_legal_hold(visitor_id: str) -> bool:
    return LegalHold.get_or_none(LegalHold.visitor_id == visitor_id) is not None


def list_legal_holds() -> list:
    return list(LegalHold.select().order_by(LegalHold.created_at.desc()))


def place_legal_hold(visitor_id: str, reason: str, created_by: str) -> LegalHold:
    """Idempotent — placing a hold on an already-held visitor just updates the
    reason/actor rather than erroring, so re-submitting the form is harmless."""
    existing = LegalHold.get_or_none(LegalHold.visitor_id == visitor_id)
    if existing:
        existing.reason = reason
        existing.created_by = created_by
        existing.created_at = utcnow()
        existing.save()
        return existing
    return LegalHold.create(visitor_id=visitor_id, reason=reason, created_by=created_by)


def remove_legal_hold(visitor_id: str) -> bool:
    existing = LegalHold.get_or_none(LegalHold.visitor_id == visitor_id)
    if not existing:
        return False
    existing.delete_instance()
    return True


def eligible_visitors_for_purge(days: int, limit: int = 1000) -> list[str]:
    """Visitor ids whose most recent known activity is older than `days`,
    excluding anyone currently under legal hold. "Activity" is the newest of:
    last conversation update, last page view, last offline message — the
    three tables that carry a per-visitor timestamp."""
    cutoff = utcnow() - timedelta(days=days)
    last_seen: dict[str, object] = {}

    def _fold(query):
        for row in query:
            vid, last = row.visitor_id, row.last
            if vid and (vid not in last_seen or last > last_seen[vid]):
                last_seen[vid] = last

    _fold(Conversation.select(Conversation.visitor_id, fn.MAX(Conversation.updated_at).alias("last"))
          .group_by(Conversation.visitor_id))
    _fold(VisitorPageView.select(VisitorPageView.visitor_id, fn.MAX(VisitorPageView.created_at).alias("last"))
          .group_by(VisitorPageView.visitor_id))
    _fold(OfflineMessage.select(OfflineMessage.visitor_id, fn.MAX(OfflineMessage.created_at).alias("last"))
          .group_by(OfflineMessage.visitor_id))

    held = {h.visitor_id for h in LegalHold.select(LegalHold.visitor_id)}
    eligible = [vid for vid, last in last_seen.items() if last < cutoff and vid not in held]
    return eligible[:limit]


def run_retention_purge() -> dict:
    """Delete every visitor past the configured retention window (skipping
    legal holds), archiving each one exactly like a manual delete would.
    Safe to call even when the policy is off/misconfigured — callers
    (the background loop, the admin "run now" button) are expected to check
    get_retention_config()['enabled'] first; this function itself just does
    the purge for whatever `days` it's given."""
    cfg = get_retention_config()
    days = cfg["days"]
    ids = eligible_visitors_for_purge(days)
    purged = 0
    for vid in ids:
        visitor_data.delete_one_visitor(vid, "system (data retention policy)")
        purged += 1
    visitor_data.purge_expired_archives()
    _set_setting(_LAST_RUN_KEY, utcnow().isoformat())
    _set_setting(_LAST_RUN_COUNT_KEY, str(purged))
    from .settings_cache import invalidate as _inv
    _inv()
    return {"purged_visitors": purged, "days": days}


def export_visitor_data(visitor_id: str) -> dict:
    """DSAR-style read-only export: the same full snapshot the archive would
    contain, without deleting anything."""
    snapshot, count = visitor_data.snapshot_visitor(visitor_id)
    return {"visitor_id": visitor_id, "item_count": count, "data": snapshot}
