"""Audit log viewer.

Writing audit entries (the _audit() helper in _base.py, called from every
admin action across core and optional modules) is unaffected by this — it's
only the viewer endpoint here that's gated and removable per tier.
"""
from __future__ import annotations
from fastapi import Depends

from ...database import Agent, AuditLog
from ...auth import require_permission
from ._base import router


_MAX_LIMIT = 500


@router.get("/audit-log")
def get_audit_log(
    limit: int = 100,
    offset: int = 0,
    agent: Agent = Depends(require_permission("view_audit")),
):
    limit = max(1, min(limit, _MAX_LIMIT))
    offset = max(0, offset)
    logs = (AuditLog.select()
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
            .offset(offset))
    return [
        {"id": l.id, "agent_name": l.agent_name, "action": l.action,
         "target_type": l.target_type, "target_id": l.target_id,
         "details": l.details, "created_at": l.created_at.isoformat()}
        for l in logs
    ]
