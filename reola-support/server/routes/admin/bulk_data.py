"""Visitor data deletion with a recoverable archive window.

The actual snapshot/restore/delete logic lives in server/visitor_data.py so
the automated retention purge (server/compliance.py) can share it without
depending on this routes module.
"""
from __future__ import annotations
import json
from datetime import timedelta
from fastapi import Depends, HTTPException

from ...database import database, Agent, DeletedVisitorArchive, ARCHIVE_RETENTION_DAYS
from ...auth import require_permission
from ...ws_manager import manager
from ...visitor_data import delete_one_visitor, restore_visitor, purge_expired_archives
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.delete("/visitors/{visitor_id}/data")
async def delete_visitor_data(visitor_id: str, admin: Agent = Depends(require_permission("delete_data"))):
    count = delete_one_visitor(visitor_id, admin.display_name or admin.username)
    _audit(admin.display_name or admin.username, "delete_visitor_data", "visitor", None,
           f"{visitor_id} ({count} rows archived)")
    purge_expired_archives()
    # If the visitor's widget is currently open, tell it live so the chat closes
    # and the local cookie-consent state resets immediately — not just on next refresh.
    await manager.send_to_visitor(visitor_id, {"type": "visitor_data_deleted"})
    return {"ok": True, "archived_items": count}


@router.post("/visitors/bulk-delete")
async def bulk_delete_visitor_data(req: VisitorBulkDeleteRequest, admin: Agent = Depends(require_permission("delete_data"))):
    # De-dupe and cap so one request can't be used to hammer the DB with an unbounded loop.
    ids = list(dict.fromkeys(v.strip() for v in req.visitor_ids if v and v.strip()))[:200]
    results = []
    for vid in ids:
        count = delete_one_visitor(vid, admin.display_name or admin.username)
        _audit(admin.display_name or admin.username, "delete_visitor_data", "visitor", None,
               f"{vid} ({count} rows archived)")
        results.append({"visitor_id": vid, "archived_items": count})
        await manager.send_to_visitor(vid, {"type": "visitor_data_deleted"})
    purge_expired_archives()
    return {"ok": True, "results": results, "total_archived": sum(r["archived_items"] for r in results)}


@router.get("/deleted-visitors")
def list_deleted_visitors(admin: Agent = Depends(require_permission("delete_data"))):
    purge_expired_archives()
    out = []
    for a in DeletedVisitorArchive.select().order_by(DeletedVisitorArchive.deleted_at.desc()):
        out.append({
            "id": a.id, "visitor_id": a.visitor_id, "item_count": a.item_count,
            "deleted_by": a.deleted_by, "deleted_at": a.deleted_at.isoformat(),
            "expires_at": (a.deleted_at + timedelta(days=ARCHIVE_RETENTION_DAYS)).isoformat(),
        })
    return out


@router.post("/deleted-visitors/{archive_id}/restore")
def restore_deleted_visitor(archive_id: int, admin: Agent = Depends(require_permission("delete_data"))):
    a = DeletedVisitorArchive.get_or_none(DeletedVisitorArchive.id == archive_id)
    if not a:
        raise HTTPException(status_code=404, detail="Archive record not found")
    try:
        payload = json.loads(a.payload_json or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Archive payload could not be parsed")
    with database.atomic():
        restore_visitor(a.visitor_id, payload)
    vid = a.visitor_id
    a.delete_instance()
    _audit(admin.display_name or admin.username, "restore_visitor_data", "visitor", None, vid)
    return {"ok": True}


@router.delete("/deleted-visitors/{archive_id}")
def purge_deleted_visitor(archive_id: int, admin: Agent = Depends(require_permission("delete_data"))):
    a = DeletedVisitorArchive.get_or_none(DeletedVisitorArchive.id == archive_id)
    if not a:
        raise HTTPException(status_code=404, detail="Archive record not found")
    vid = a.visitor_id
    a.delete_instance()
    _audit(admin.display_name or admin.username, "purge_visitor_archive", "visitor", None, vid)
    return {"ok": True}
