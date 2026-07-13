from __future__ import annotations
from fastapi import Depends, HTTPException
from typing import Dict, Any

from ...database import SLAPolicy, Department, Agent
from ...auth import get_current_agent, require_permission
from ... import sla

from ._base import router, _was_set
from ._schemas import *  # noqa: F401,F403  (request models)


def _sla_policy_dict(p: SLAPolicy) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "department_id": getattr(p, "department_id", None),
        "priority": p.priority,
        "first_response_minutes": p.first_response_minutes,
        "resolution_minutes": p.resolution_minutes,
        "is_enabled": p.is_enabled,
        "created_at": p.created_at.isoformat(),
    }


def _validate_priority(priority):
    if priority is not None and priority not in ("low", "normal", "high"):
        raise HTTPException(400, "Invalid priority value")


def _validate_minutes(minutes):
    if minutes is not None and minutes <= 0:
        raise HTTPException(400, "Target minutes must be positive")


@router.get("/sla-policies")
def list_sla_policies(agent: Agent = Depends(get_current_agent)):
    return [_sla_policy_dict(p) for p in SLAPolicy.select().order_by(SLAPolicy.created_at.desc())]


@router.post("/sla-policies")
def create_sla_policy(req: SLAPolicyCreate, agent: Agent = Depends(require_permission("manage_sla"))):
    if req.department_id is not None and not Department.get_or_none(Department.id == req.department_id):
        raise HTTPException(400, "Department not found")
    _validate_priority(req.priority)
    _validate_minutes(req.first_response_minutes)
    _validate_minutes(req.resolution_minutes)
    p = SLAPolicy.create(
        name=req.name,
        department_id=req.department_id,
        priority=req.priority,
        first_response_minutes=req.first_response_minutes,
        resolution_minutes=req.resolution_minutes,
        is_enabled=req.is_enabled,
    )
    sla.invalidate_policy_cache()
    return _sla_policy_dict(p)


@router.patch("/sla-policies/{policy_id}")
def update_sla_policy(policy_id: int, req: SLAPolicyUpdate, agent: Agent = Depends(require_permission("manage_sla"))):
    p = SLAPolicy.get_or_none(SLAPolicy.id == policy_id)
    if not p:
        raise HTTPException(404, "SLA policy not found")
    updates: Dict[str, Any] = {}
    if req.name is not None:
        updates["name"] = req.name
    # department_id / priority's "applies to any" state is represented as
    # null, so it must be applied even when explicitly cleared back to null
    # — "is not None" alone would silently ignore that case (see _was_set).
    if _was_set(req, "department_id"):
        if req.department_id is not None and not Department.get_or_none(Department.id == req.department_id):
            raise HTTPException(400, "Department not found")
        updates["department_id"] = req.department_id
    if _was_set(req, "priority"):
        _validate_priority(req.priority)
        updates["priority"] = req.priority
    if _was_set(req, "first_response_minutes"):
        _validate_minutes(req.first_response_minutes)
        updates["first_response_minutes"] = req.first_response_minutes
    if _was_set(req, "resolution_minutes"):
        _validate_minutes(req.resolution_minutes)
        updates["resolution_minutes"] = req.resolution_minutes
    if req.is_enabled is not None:
        updates["is_enabled"] = req.is_enabled
    if updates:
        SLAPolicy.update(**updates).where(SLAPolicy.id == policy_id).execute()
        sla.invalidate_policy_cache()
    return {"ok": True}


@router.delete("/sla-policies/{policy_id}")
def delete_sla_policy(policy_id: int, agent: Agent = Depends(require_permission("manage_sla"))):
    SLAPolicy.delete().where(SLAPolicy.id == policy_id).execute()
    sla.invalidate_policy_cache()
    return {"ok": True}
