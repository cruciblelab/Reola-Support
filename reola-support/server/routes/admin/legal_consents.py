"""Admin viewer for TermsAcceptanceLog — accept/decline records for a
bot-configured legal agreement button (see database.py's TermsAcceptanceLog
docstring and server/routes/chat/rest.py's /api/terms-acceptance)."""
from __future__ import annotations
from fastapi import Depends

from ...database import Agent, TermsAcceptanceLog
from ...auth import require_permission
from ._base import router, _audit


def _log_dict(r: TermsAcceptanceLog) -> dict:
    return {
        "id": r.id, "visitor_id": r.visitor_id, "bot_id": r.bot_id,
        "option_label": r.option_label, "content_mode": r.content_mode,
        "static_page_slug": r.static_page_slug, "content_snapshot": r.content_snapshot,
        "accepted": r.accepted, "ip_address": r.ip_address, "user_agent": r.user_agent,
        "created_at": r.created_at.isoformat(),
    }


@router.get("/terms-acceptances")
def list_terms_acceptances(admin: Agent = Depends(require_permission("manage_botflow"))):
    rows = TermsAcceptanceLog.select().order_by(TermsAcceptanceLog.created_at.desc()).limit(200)
    return [_log_dict(r) for r in rows]


@router.delete("/terms-acceptances")
def clear_terms_acceptances(admin: Agent = Depends(require_permission("manage_botflow"))):
    n = TermsAcceptanceLog.delete().execute()
    _audit(admin.display_name or admin.username, "terms_acceptances_clear", "terms_acceptance", None, f"{n} record(s)")
    return {"ok": True, "deleted": n}
