"""Tag CRUD."""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, Tag
from ...auth import get_current_agent, require_permission
from ._base import router
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/tags")
def list_tags(agent: Agent = Depends(get_current_agent)):
    return [
        {"id": t.id, "name": t.name, "color": t.color, "created_at": t.created_at.isoformat()}
        for t in Tag.select().order_by(Tag.name)
    ]


@router.post("/tags")
def create_tag(req: TagCreate, agent: Agent = Depends(require_permission("manage_tags"))):
    if Tag.get_or_none(Tag.name == req.name):
        raise HTTPException(400, "A tag with this name already exists")
    t = Tag.create(name=req.name, color=req.color)
    return {"id": t.id, "name": t.name, "color": t.color}


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, agent: Agent = Depends(require_permission("manage_tags"))):
    Tag.delete().where(Tag.id == tag_id).execute()
    return {"ok": True}
