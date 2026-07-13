"""Announcement (News/Notification) CRUD. These are admin-authored content items shown in the
widget's Home tab list and, optionally, as an automatic floating bubble
when the widget is closed. Bubble re-show throttling (display_rule) is
matched entirely client-side in widget.js, using its own dedicated
localStorage key — deliberately not the same matching/dedup machinery as
ProactiveTrigger (see server/proactive.py), since this is a separate
content system per product requirements.
"""
from __future__ import annotations
from datetime import datetime
from fastapi import Depends, HTTPException

from ...clock import utcnow
from ...database import Agent, Announcement
from ...auth import require_permission
from ... import announcements as announcements_cache
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)

_KINDS = {"news", "notification"}
_DISPLAY_RULES = {"always", "once", "throttle"}


def _parse_dt(s: str | None):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except Exception:
        raise HTTPException(400, "Invalid date format, expected ISO 8601")


def _announcement_dict(a: Announcement) -> dict:
    return {
        "id": a.id, "kind": a.kind, "title": a.title, "body": a.body,
        "icon_emoji": a.icon_emoji, "is_published": a.is_published,
        "show_as_bubble": a.show_as_bubble, "url_pattern": a.url_pattern,
        "time_on_page_seconds": a.time_on_page_seconds, "display_rule": a.display_rule,
        "throttle_hours": a.throttle_hours, "sort_order": a.sort_order,
        "starts_at": a.starts_at.isoformat() if a.starts_at else None,
        "ends_at": a.ends_at.isoformat() if a.ends_at else None,
        "created_by": a.created_by,
        "created_at": a.created_at.isoformat(), "updated_at": a.updated_at.isoformat(),
    }


@router.get("/announcements")
def list_announcements(admin: Agent = Depends(require_permission("manage_announcements"))):
    rows = Announcement.select().order_by(Announcement.sort_order, Announcement.id.desc())
    return [_announcement_dict(a) for a in rows]


@router.post("/announcements")
def create_announcement(req: AnnouncementCreate,
                         admin: Agent = Depends(require_permission("manage_announcements"))):
    if req.kind not in _KINDS:
        raise HTTPException(400, "kind must be 'news' or 'notification'")
    if req.display_rule not in _DISPLAY_RULES:
        raise HTTPException(400, "display_rule must be 'always', 'once', or 'throttle'")
    a = Announcement.create(
        kind=req.kind, title=req.title, body=req.body, icon_emoji=req.icon_emoji,
        is_published=req.is_published, show_as_bubble=req.show_as_bubble,
        url_pattern=req.url_pattern, time_on_page_seconds=req.time_on_page_seconds,
        display_rule=req.display_rule, throttle_hours=req.throttle_hours,
        sort_order=req.sort_order, starts_at=_parse_dt(req.starts_at), ends_at=_parse_dt(req.ends_at),
        created_by=admin.display_name or admin.username,
    )
    announcements_cache.invalidate()
    _audit(admin.display_name or admin.username, "announcement_create", "announcement", a.id, req.title)
    return _announcement_dict(a)


@router.patch("/announcements/{announcement_id}")
def update_announcement(announcement_id: int, req: AnnouncementUpdate,
                         admin: Agent = Depends(require_permission("manage_announcements"))):
    a = Announcement.get_or_none(Announcement.id == announcement_id)
    if not a:
        raise HTTPException(404, "Announcement not found")
    if req.kind is not None and req.kind not in _KINDS:
        raise HTTPException(400, "kind must be 'news' or 'notification'")
    if req.display_rule is not None and req.display_rule not in _DISPLAY_RULES:
        raise HTTPException(400, "display_rule must be 'always', 'once', or 'throttle'")

    updates = {}
    if req.kind is not None: updates["kind"] = req.kind
    if req.title is not None: updates["title"] = req.title
    if req.body is not None: updates["body"] = req.body
    if req.icon_emoji is not None: updates["icon_emoji"] = req.icon_emoji
    if req.is_published is not None: updates["is_published"] = req.is_published
    if req.show_as_bubble is not None: updates["show_as_bubble"] = req.show_as_bubble
    if req.url_pattern is not None: updates["url_pattern"] = req.url_pattern
    if req.time_on_page_seconds is not None: updates["time_on_page_seconds"] = req.time_on_page_seconds
    if req.display_rule is not None: updates["display_rule"] = req.display_rule
    if req.throttle_hours is not None: updates["throttle_hours"] = req.throttle_hours
    if req.sort_order is not None: updates["sort_order"] = req.sort_order
    if req.clear_starts_at:
        updates["starts_at"] = None
    elif req.starts_at is not None:
        updates["starts_at"] = _parse_dt(req.starts_at)
    if req.clear_ends_at:
        updates["ends_at"] = None
    elif req.ends_at is not None:
        updates["ends_at"] = _parse_dt(req.ends_at)
    if updates:
        updates["updated_at"] = utcnow()
        Announcement.update(**updates).where(Announcement.id == announcement_id).execute()
        announcements_cache.invalidate()
        _audit(admin.display_name or admin.username, "announcement_update", "announcement", announcement_id, req.title or a.title)
    return {"ok": True}


@router.delete("/announcements/{announcement_id}")
def delete_announcement(announcement_id: int,
                         admin: Agent = Depends(require_permission("manage_announcements"))):
    a = Announcement.get_or_none(Announcement.id == announcement_id)
    if not a:
        raise HTTPException(404, "Announcement not found")
    title = a.title
    Announcement.delete().where(Announcement.id == announcement_id).execute()
    announcements_cache.invalidate()
    _audit(admin.display_name or admin.username, "announcement_delete", "announcement", announcement_id, title)
    return {"ok": True}
