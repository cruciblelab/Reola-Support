"""ProactiveTrigger CRUD — page/dwell-time bot messages. Matching + delivery
themselves are client-side (see server/proactive.py's module docstring);
this module is just the admin authoring surface over the rule rows.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...clock import utcnow
from ...database import Agent, ProactiveTrigger
from ...auth import require_permission
from ... import proactive
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


def _trigger_dict(tr: ProactiveTrigger) -> dict:
    return {
        "id": tr.id, "name": tr.name, "is_enabled": tr.is_enabled,
        "url_pattern": tr.url_pattern, "time_on_page_seconds": tr.time_on_page_seconds,
        "message_text": tr.message_text, "sender_name": tr.sender_name,
        "created_at": tr.created_at.isoformat(), "updated_at": tr.updated_at.isoformat(),
    }


@router.get("/proactive-triggers")
def list_proactive_triggers(admin: Agent = Depends(require_permission("manage_proactive_triggers"))):
    return [_trigger_dict(tr) for tr in ProactiveTrigger.select().order_by(ProactiveTrigger.id.desc())]


@router.post("/proactive-triggers")
def create_proactive_trigger(req: ProactiveTriggerCreate,
                              admin: Agent = Depends(require_permission("manage_proactive_triggers"))):
    tr = ProactiveTrigger.create(
        name=req.name, url_pattern=req.url_pattern, time_on_page_seconds=req.time_on_page_seconds,
        message_text=req.message_text, sender_name=req.sender_name, is_enabled=req.is_enabled,
    )
    proactive.invalidate()
    _audit(admin.display_name or admin.username, "proactive_trigger_create", "proactive_trigger", tr.id, req.name)
    return _trigger_dict(tr)


@router.patch("/proactive-triggers/{trigger_id}")
def update_proactive_trigger(trigger_id: int, req: ProactiveTriggerUpdate,
                              admin: Agent = Depends(require_permission("manage_proactive_triggers"))):
    tr = ProactiveTrigger.get_or_none(ProactiveTrigger.id == trigger_id)
    if not tr:
        raise HTTPException(404, "Proactive trigger not found")

    updates = {}
    if req.name is not None: updates["name"] = req.name
    if req.url_pattern is not None: updates["url_pattern"] = req.url_pattern
    if req.time_on_page_seconds is not None: updates["time_on_page_seconds"] = req.time_on_page_seconds
    if req.message_text is not None: updates["message_text"] = req.message_text
    if req.sender_name is not None: updates["sender_name"] = req.sender_name
    if req.is_enabled is not None: updates["is_enabled"] = req.is_enabled
    if updates:
        updates["updated_at"] = utcnow()
        ProactiveTrigger.update(**updates).where(ProactiveTrigger.id == trigger_id).execute()
        proactive.invalidate()
    return {"ok": True}


@router.delete("/proactive-triggers/{trigger_id}")
def delete_proactive_trigger(trigger_id: int, admin: Agent = Depends(require_permission("manage_proactive_triggers"))):
    ProactiveTrigger.delete().where(ProactiveTrigger.id == trigger_id).execute()
    proactive.invalidate()
    return {"ok": True}
