"""Department create/update/delete and member management. Listing
departments and their members stays in departments.py (core) so
conversations can always show department info.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, Conversation, Department
from ...auth import require_permission
from ... import department_cache
from ._base import router, _audit
from .departments import _dept_full
from ._schemas import *  # noqa: F401,F403  (request models)


@router.post("/departments")
def create_department(req: DepartmentCreate, admin: Agent = Depends(require_permission("manage_departments"))):
    if Department.get_or_none(Department.name == req.name):
        raise HTTPException(400, "A department with this name already exists")
    d = Department.create(name=req.name, description=req.description,
                          color=req.color, icon=req.icon)
    department_cache.invalidate()
    _audit(admin.display_name or admin.username, "create_department", "department", d.id, req.name)
    return _dept_full(d)


@router.patch("/departments/{dept_id}")
def update_department(dept_id: int, req: DepartmentUpdate, admin: Agent = Depends(require_permission("manage_departments"))):
    d = Department.get_or_none(Department.id == dept_id)
    if not d:
        raise HTTPException(404, "Department not found")
    updates = {}
    if req.name is not None:
        updates["name"] = req.name
    if req.description is not None:
        updates["description"] = req.description
    if req.color is not None:
        updates["color"] = req.color
    if req.icon is not None:
        updates["icon"] = req.icon
    if updates:
        Department.update(**updates).where(Department.id == dept_id).execute()
        department_cache.invalidate()
    return {"ok": True}


@router.delete("/departments/{dept_id}")
def delete_department(dept_id: int, admin: Agent = Depends(require_permission("manage_departments"))):
    # Unlink agents and conversations first
    Agent.update(department_id=None).where(Agent.department_id == dept_id).execute()
    Conversation.update(department_id=None).where(Conversation.department_id == dept_id).execute()
    Department.delete().where(Department.id == dept_id).execute()
    department_cache.invalidate()
    _audit(admin.display_name or admin.username, "delete_department", "department", dept_id)
    return {"ok": True}


@router.post("/departments/{dept_id}/agents/{agent_id}")
def add_agent_to_dept(dept_id: int, agent_id: int, admin: Agent = Depends(require_permission("manage_departments"))):
    d = Department.get_or_none(Department.id == dept_id)
    if not d:
        raise HTTPException(404, "Department not found")
    a = Agent.get_or_none(Agent.id == agent_id)
    if not a:
        raise HTTPException(404, "Agent not found")
    Agent.update(department_id=dept_id).where(Agent.id == agent_id).execute()
    return {"ok": True}


@router.delete("/departments/{dept_id}/agents/{agent_id}")
def remove_agent_from_dept(dept_id: int, agent_id: int, admin: Agent = Depends(require_permission("manage_departments"))):
    Agent.update(department_id=None).where(Agent.id == agent_id, Agent.department_id == dept_id).execute()
    return {"ok": True}
