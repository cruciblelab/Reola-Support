"""Status Page CRUD. Public
rendering lives in routes/portal_status.py; this module only manages the
components/incidents an admin configures."""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, StatusComponent, StatusIncident, STATUS_COMPONENT_STATES
from ...auth import require_permission
from ... import status_page as sp
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403


def _component_dict(c: StatusComponent) -> dict:
    return {
        "id": c.id, "name": c.name, "description": c.description,
        "status": c.status, "order": c.order,
        "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat(),
    }


def _incident_dict(i: StatusIncident, *, with_updates: bool = False) -> dict:
    d = {
        "id": i.id, "title": i.title, "status": i.status, "impact": i.impact,
        "created_at": i.created_at.isoformat(), "updated_at": i.updated_at.isoformat(),
        "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
        "component_ids": [c.id for c in sp.incident_components(i.id)],
    }
    if with_updates:
        d["updates"] = [
            {"id": u.id, "status": u.status, "body": u.body, "created_at": u.created_at.isoformat()}
            for u in sp.incident_updates(i.id)
        ]
    return d


@router.get("/status-page/components")
def list_components(admin: Agent = Depends(require_permission("manage_status_page"))):
    rows = StatusComponent.select().order_by(StatusComponent.order, StatusComponent.id)
    return [_component_dict(c) for c in rows]


@router.post("/status-page/components")
def create_component(req: StatusComponentCreate,
                      admin: Agent = Depends(require_permission("manage_status_page"))):
    if req.status not in STATUS_COMPONENT_STATES:
        raise HTTPException(400, f"status must be one of {STATUS_COMPONENT_STATES}")
    c = StatusComponent.create(name=req.name, description=req.description, status=req.status, order=req.order)
    _audit(admin.display_name or admin.username, "status_component_create", "status_component", c.id, req.name)
    return _component_dict(c)


@router.patch("/status-page/components/{component_id}")
def update_component(component_id: int, req: StatusComponentUpdate,
                      admin: Agent = Depends(require_permission("manage_status_page"))):
    c = StatusComponent.get_or_none(StatusComponent.id == component_id)
    if not c:
        raise HTTPException(404, "Component not found")
    if req.status is not None and req.status not in STATUS_COMPONENT_STATES:
        raise HTTPException(400, f"status must be one of {STATUS_COMPONENT_STATES}")
    from ...clock import utcnow
    updates = {}
    if req.name is not None: updates["name"] = req.name
    if req.description is not None: updates["description"] = req.description
    if req.status is not None: updates["status"] = req.status
    if req.order is not None: updates["order"] = req.order
    if updates:
        updates["updated_at"] = utcnow()
        StatusComponent.update(**updates).where(StatusComponent.id == component_id).execute()
        _audit(admin.display_name or admin.username, "status_component_update", "status_component", component_id, req.name or c.name)
    return {"ok": True}


@router.delete("/status-page/components/{component_id}")
def delete_component(component_id: int,
                      admin: Agent = Depends(require_permission("manage_status_page"))):
    c = StatusComponent.get_or_none(StatusComponent.id == component_id)
    if not c:
        raise HTTPException(404, "Component not found")
    name = c.name
    StatusComponent.delete().where(StatusComponent.id == component_id).execute()
    _audit(admin.display_name or admin.username, "status_component_delete", "status_component", component_id, name)
    return {"ok": True}


@router.get("/status-page/incidents")
def list_incidents(admin: Agent = Depends(require_permission("manage_status_page"))):
    rows = StatusIncident.select().order_by(StatusIncident.created_at.desc())
    return [_incident_dict(i) for i in rows]


@router.get("/status-page/incidents/{incident_id}")
def get_incident(incident_id: int,
                  admin: Agent = Depends(require_permission("manage_status_page"))):
    i = StatusIncident.get_or_none(StatusIncident.id == incident_id)
    if not i:
        raise HTTPException(404, "Incident not found")
    return _incident_dict(i, with_updates=True)


@router.post("/status-page/incidents")
def create_incident(req: StatusIncidentCreate,
                     admin: Agent = Depends(require_permission("manage_status_page"))):
    try:
        i = sp.create_incident(
            title=req.title, status=req.status, impact=req.impact,
            component_ids=req.component_ids, body=req.body,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "status_incident_create", "status_incident", i.id, req.title)
    return _incident_dict(i, with_updates=True)


@router.post("/status-page/incidents/{incident_id}/updates")
def add_incident_update(incident_id: int, req: StatusIncidentUpdateRequest,
                         admin: Agent = Depends(require_permission("manage_status_page"))):
    try:
        sp.post_incident_update(incident_id, status=req.status, body=req.body)
    except ValueError as e:
        raise HTTPException(404 if "not found" in str(e).lower() else 400, str(e))
    _audit(admin.display_name or admin.username, "status_incident_update", "status_incident", incident_id, req.status)
    i = StatusIncident.get(StatusIncident.id == incident_id)
    return _incident_dict(i, with_updates=True)


@router.delete("/status-page/incidents/{incident_id}")
def delete_incident(incident_id: int,
                     admin: Agent = Depends(require_permission("manage_status_page"))):
    i = StatusIncident.get_or_none(StatusIncident.id == incident_id)
    if not i:
        raise HTTPException(404, "Incident not found")
    title = i.title
    StatusIncident.delete().where(StatusIncident.id == incident_id).execute()
    _audit(admin.display_name or admin.username, "status_incident_delete", "status_incident", incident_id, title)
    return {"ok": True}
