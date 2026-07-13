"""Enterprise/compliance layer: automated data-retention purge + legal holds
+ a read-only DSAR export. Business logic lives in server/compliance.py (retention/holds) and
server/visitor_data.py (snapshot/delete), shared with the manual bulk-data
routes and the background purge loop; this module is just the HTTP surface.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ... import compliance
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/compliance/retention")
def get_retention_policy(admin: Agent = Depends(require_permission("delete_data"))):
    return compliance.get_retention_config()


@router.patch("/compliance/retention")
def update_retention_policy(req: RetentionPolicyUpdate, admin: Agent = Depends(require_permission("delete_data"))):
    cfg = compliance.set_retention_config(enabled=req.enabled, days=req.days)
    _audit(admin.display_name or admin.username, "update_retention_policy", "compliance", None,
           f"enabled={cfg['enabled']} days={cfg['days']}")
    return cfg


@router.post("/compliance/retention/run-now")
def run_retention_now(admin: Agent = Depends(require_permission("delete_data"))):
    result = compliance.run_retention_purge()
    _audit(admin.display_name or admin.username, "run_retention_purge", "compliance", None,
           f"purged {result['purged_visitors']} visitors (days={result['days']})")
    return result


@router.get("/compliance/legal-holds")
def list_legal_holds(admin: Agent = Depends(require_permission("delete_data"))):
    return [
        {"visitor_id": h.visitor_id, "reason": h.reason, "created_by": h.created_by,
         "created_at": h.created_at.isoformat()}
        for h in compliance.list_legal_holds()
    ]


@router.post("/compliance/legal-holds")
def create_legal_hold(req: LegalHoldCreate, admin: Agent = Depends(require_permission("delete_data"))):
    vid = req.visitor_id.strip()
    if not vid:
        raise HTTPException(status_code=400, detail="visitor_id is required")
    hold = compliance.place_legal_hold(vid, req.reason, admin.display_name or admin.username)
    _audit(admin.display_name or admin.username, "place_legal_hold", "visitor", None, vid)
    return {"visitor_id": hold.visitor_id, "reason": hold.reason, "created_by": hold.created_by,
            "created_at": hold.created_at.isoformat()}


@router.delete("/compliance/legal-holds/{visitor_id}")
def delete_legal_hold(visitor_id: str, admin: Agent = Depends(require_permission("delete_data"))):
    if not compliance.remove_legal_hold(visitor_id):
        raise HTTPException(status_code=404, detail="No legal hold found for this visitor")
    _audit(admin.display_name or admin.username, "remove_legal_hold", "visitor", None, visitor_id)
    return {"ok": True}


@router.get("/compliance/export/{visitor_id}")
def export_visitor(visitor_id: str, admin: Agent = Depends(require_permission("export_data"))):
    result = compliance.export_visitor_data(visitor_id)
    _audit(admin.display_name or admin.username, "export_visitor_data", "visitor", None,
           f"{visitor_id} ({result['item_count']} rows)")
    return result
