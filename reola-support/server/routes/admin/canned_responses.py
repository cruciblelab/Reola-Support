"""Canned response CRUD.
Also hosts the built-in Canned Response Packs browsing surface —
installing a pack just copies its replies into this same CannedResponse
table (see canned_pack_manager.py), so it lives alongside the plain CRUD
rather than in its own file the way Templates/Language Packs (which apply
to a completely different part of the product) get their own admin route
modules."""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, CannedResponse
from ...auth import get_current_agent
from ... import canned_pack_manager
from ._base import router
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/canned")
def list_canned(agent: Agent = Depends(get_current_agent)):
    return [
        {
            "id": c.id,
            "title": c.title,
            "content": c.content,
            "shortcut": c.shortcut,
            "pack_source": c.pack_source,
        }
        for c in CannedResponse.select().order_by(CannedResponse.title)
    ]


@router.post("/canned")
def create_canned(req: CannedCreate, agent: Agent = Depends(get_current_agent)):
    c = CannedResponse.create(
        title=req.title,
        content=req.content,
        shortcut=req.shortcut,
        created_by=agent,
    )
    return {"id": c.id, "title": c.title}


@router.delete("/canned/{canned_id}")
def delete_canned(canned_id: int, agent: Agent = Depends(get_current_agent)):
    CannedResponse.delete().where(CannedResponse.id == canned_id).execute()
    return {"ok": True}


# ── Canned Response Packs marketplace ────────────────────────────────────────

@router.get("/canned-packs/catalog")
async def canned_packs_catalog(agent: Agent = Depends(get_current_agent)):
    return await canned_pack_manager.get_catalog()


@router.get("/canned-packs/installed")
def canned_packs_installed(agent: Agent = Depends(get_current_agent)):
    installed = canned_pack_manager.list_installed()
    for row in installed:
        row["update_available"] = canned_pack_manager.update_available(row["pack_key"])
    return installed


@router.post("/canned-packs/{key}/install")
async def install_canned_pack(key: str, agent: Agent = Depends(get_current_agent)):
    try:
        return await canned_pack_manager.install(key)
    except canned_pack_manager.CannedPackError as e:
        raise HTTPException(400, str(e))


@router.delete("/canned-packs/{key}")
def uninstall_canned_pack(key: str, agent: Agent = Depends(get_current_agent)):
    canned_pack_manager.uninstall(key)
    return {"ok": True}
