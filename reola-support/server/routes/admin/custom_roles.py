"""Custom roles: reusable, named permission sets an admin can assign to any
number of agents. Additive only — see auth.py's agent_permissions() for how
a role's permissions merge with an agent's own individually-granted ones."""
from __future__ import annotations
import json
import re
from typing import List, Optional
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...database import Agent, CustomRole
from ...auth import require_permission, PERMISSION_KEYS
from ._base import router, _audit

_ROLE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


class CustomRoleCreate(BaseModel):
    key: str = Field(max_length=32)
    name: str = Field(max_length=64)
    permissions: List[str] = []


class CustomRoleUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    permissions: Optional[List[str]] = None


def _role_dict(r: CustomRole) -> dict:
    agent_count = Agent.select().where(Agent.custom_role == r.id).count()
    return {
        "id": r.id,
        "key": r.key,
        "name": r.name,
        "permissions": sorted(json.loads(r.permissions_json or "[]")),
        "agent_count": agent_count,
        "created_at": r.created_at.isoformat(),
    }


@router.get("/custom-roles")
def list_custom_roles(admin: Agent = Depends(require_permission("manage_agents"))):
    return [_role_dict(r) for r in CustomRole.select().order_by(CustomRole.name)]


@router.post("/custom-roles")
def create_custom_role(req: CustomRoleCreate, admin: Agent = Depends(require_permission("manage_agents"))):
    key = req.key.strip().lower()
    if not _ROLE_KEY_RE.match(key):
        raise HTTPException(400, "Key must be lowercase letters/digits/underscores, starting with a letter (2-32 chars).")
    if CustomRole.get_or_none(CustomRole.key == key):
        raise HTTPException(409, f"A role with key '{key}' already exists.")
    perms = sorted({p for p in req.permissions if p in PERMISSION_KEYS})
    if "manage_agents" in perms and admin.role != "admin":
        raise HTTPException(403, "Only an administrator can create a role that carries the manage_agents permission")
    r = CustomRole.create(key=key, name=req.name, permissions_json=json.dumps(perms))
    _audit(admin.display_name or admin.username, "create_custom_role", "custom_role", r.id, key)
    return _role_dict(r)


@router.patch("/custom-roles/{key}")
def update_custom_role(key: str, req: CustomRoleUpdate, admin: Agent = Depends(require_permission("manage_agents"))):
    r = CustomRole.get_or_none(CustomRole.key == key)
    if not r:
        raise HTTPException(404, "Role not found")
    updates = {}
    if req.name is not None:
        updates["name"] = req.name
    if req.permissions is not None:
        perms = sorted({p for p in req.permissions if p in PERMISSION_KEYS})
        if "manage_agents" in perms and admin.role != "admin":
            raise HTTPException(403, "Only an administrator can grant the manage_agents permission via a role")
        updates["permissions_json"] = json.dumps(perms)
    if updates:
        CustomRole.update(**updates).where(CustomRole.id == r.id).execute()
    _audit(admin.display_name or admin.username, "update_custom_role", "custom_role", r.id, key)
    return _role_dict(CustomRole.get(CustomRole.id == r.id))


@router.delete("/custom-roles/{key}")
def delete_custom_role(key: str, admin: Agent = Depends(require_permission("manage_agents"))):
    r = CustomRole.get_or_none(CustomRole.key == key)
    if not r:
        raise HTTPException(404, "Role not found")
    in_use = Agent.select().where(Agent.custom_role == r.id).count()
    if in_use:
        raise HTTPException(409, f"{in_use} agent(s) are still assigned this role — reassign them first.")
    r.delete_instance()
    _audit(admin.display_name or admin.username, "delete_custom_role", "custom_role", r.id, key)
    return {"ok": True}
