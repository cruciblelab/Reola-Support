"""GET /docs (catalog) and GET /docs/{key} (one entry's markdown body) —
the in-panel documentation system. Open to any authenticated agent, not
gated by manage_settings: documentation should never be harder to reach
than the feature it explains. See server/docs_catalog.py for how entries
are loaded and server/docs/manifest.json to add one."""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import get_current_agent
from ... import docs_catalog
from ._base import router


@router.get("/docs")
def docs_list(agent: Agent = Depends(get_current_agent)):
    return {"items": docs_catalog.list_docs()}


@router.get("/docs/{key}")
def docs_get(key: str, agent: Agent = Depends(get_current_agent)):
    doc = docs_catalog.get_doc(key)
    if doc is None:
        raise HTTPException(404, "Documentation not found")
    return doc
