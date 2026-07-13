"""Self-contained public REST endpoints with no WebSocket/channel coupling:
offline-message capture, post-chat rating, the bot greeting widget.js fetches
on load, work-schedule availability, ban appeals, a bot-configured legal
agreement's content, and its accept/decline consent log."""
from __future__ import annotations
import asyncio
import json
from datetime import timedelta
from pydantic import BaseModel
from fastapi import HTTPException, Request
from ...clock import utcnow
from ...database import (
    Bot, BanAppeal, BlacklistedIP, Conversation, OfflineMessage, Rating,
    StaticPage, TermsAcceptanceLog,
)
from ...webhook_sender import fire_event
from ...ws_manager import manager
from ...config import config
from ._base import router


class RatingRequest(BaseModel):
    score: int
    comment: str = ""
    visitor_id: str = ""


class OfflineMessageRequest(BaseModel):
    visitor_id: str = ""
    visitor_name: str = ""
    visitor_email: str = ""
    message: str
    page_url: str = ""


def _clean_page_url(url: str) -> str:
    """Only ever store plain http(s) URLs. Visitor-controlled URL fields are
    later rendered as <a href> in the admin panel; a "javascript:"/"data:"
    scheme stored here would execute in an agent's session when clicked."""
    url = (url or "").strip()
    if url[:7].lower() == "http://" or url[:8].lower() == "https://":
        return url[:1024]
    return ""


# DEAD CALLER, LIVE ENDPOINT: the only frontend caller (widget.js's
# olSubmitBtn handler, part of the disabled "leave a message while offline"
# UI) is no longer reachable, so nothing currently POSTs here. Left
# functional rather than removed/disabled — still a valid public API for
# anyone wiring up a custom "leave a message" entry point.
@router.post("/api/offline-message")
async def submit_offline_message(req: OfflineMessageRequest, request: Request):
    from ... import seclog as _seclog
    from ... import ratelimit
    client_ip = _seclog.client_ip(request)

    # Public, unauthenticated endpoint that writes a row, fires a webhook AND
    # broadcasts to every agent. Cap it per IP so it can't be scripted into a
    # DB/webhook/agent-UI spam flood.
    if not ratelimit.allow(
        f"offline-msg:{client_ip}",
        max_count=config.rate_limits.offline_message_max,
        window_seconds=config.rate_limits.offline_message_window_seconds,
    ):
        raise HTTPException(429, "Too many messages — please try again later.")

    if not req.message.strip():
        raise HTTPException(400, "Message cannot be empty")
    message = req.message.strip()[:config.limits.max_message_length]
    # visitor_name/visitor_email are EncryptedCharField(max_length=512); an
    # overlong value would raise at the DB layer (500), so cap before storing.
    visitor_name = (req.visitor_name or "")[:256]
    visitor_email = (req.visitor_email or "")[:256]
    page_url = _clean_page_url(req.page_url)
    om = OfflineMessage.create(
        visitor_id=req.visitor_id,
        visitor_name=visitor_name,
        visitor_email=visitor_email,
        message=message,
        page_url=page_url,
    )
    asyncio.create_task(fire_event("offline_message", {
        "visitor_name": visitor_name,
        "visitor_email": visitor_email,
        "message": message,
        "page_url": page_url,
    }))
    await manager.broadcast_to_agents({
        "type": "offline_message",
        "offline_message": {
            "id": om.id,
            "visitor_name": visitor_name,
            "visitor_email": visitor_email,
            "message": message,
            "page_url": page_url,
            "created_at": om.created_at.isoformat(),
        }
    })
    return {"ok": True}


@router.post("/api/rating/{conv_id}")
async def submit_rating(conv_id: int, req: RatingRequest, request: Request):
    from ... import seclog as _seclog
    from ... import ratelimit
    client_ip = _seclog.client_ip(request)

    # Public, unauthenticated endpoint. Without a limit, anyone could walk the
    # sequential conv_id space and POST a rating for every conversation.
    if not ratelimit.allow(
        f"rating:{client_ip}",
        max_count=config.rate_limits.rating_max,
        window_seconds=config.rate_limits.rating_window_seconds,
    ):
        raise HTTPException(429, "Too many requests — please slow down.")

    conv = Conversation.get_or_none(Conversation.id == conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")

    # Ownership check: only the visitor who actually owns this conversation may
    # rate it. visitor_id is a 32-hex random token the attacker can't guess for
    # someone else's conversation, so this closes the "overwrite any
    # conversation's rating via on_conflict_replace" hole without adding auth.
    if not req.visitor_id or req.visitor_id != conv.visitor_id:
        raise HTTPException(403, "Access denied")

    if req.score < 1 or req.score > 5:
        raise HTTPException(400, "Rating must be between 1 and 5")
    comment = (req.comment or "")[:config.limits.max_message_length]
    Rating.insert(
        conversation=conv,
        score=req.score,
        comment=comment,
    ).on_conflict_replace().execute()
    asyncio.create_task(fire_event("rating_submitted", {
        "conversation_id": conv.id,
        "visitor_id": conv.visitor_id,
        "score": req.score,
        "comment": comment,
    }))
    return {"ok": True}


@router.get("/api/bot/greeting")
def get_bot_greeting():
    b = Bot.get_or_none(Bot.is_default == True, Bot.is_enabled == True)
    if not b:
        return None
    return {
        "id": b.id,
        "name": b.name,
        "greeting": b.greeting,
        "options": json.loads(b.options_json or "[]"),
    }


@router.get("/api/schedule/status")
def schedule_status():
    """Public: returns whether any agent is currently available based on work schedule."""
    from ... import work_schedule
    if work_schedule.any_agent_on_shift():
        return {"available": True}
    agents_online = manager.agent_count() > 0
    return {"available": agents_online}


class BanAppealRequest(BaseModel):
    visitor_id: str
    message: str = ""


@router.post("/api/ban-appeal")
async def submit_ban_appeal(req: BanAppealRequest, request: Request):
    from ... import seclog as _seclog
    from ... import ratelimit
    client_ip = _seclog.client_ip(request)

    # Public, unauthenticated endpoint — cap submissions per IP.
    if not ratelimit.allow(
        f"ban-appeal:{client_ip}",
        max_count=config.rate_limits.ban_appeal_max,
        window_seconds=config.rate_limits.ban_appeal_window_seconds,
    ):
        raise HTTPException(429, "Too many appeal attempts — please try again later.")

    ban = BlacklistedIP.get_or_none(
        ((BlacklistedIP.ip == client_ip) & (BlacklistedIP.kind == "ip")) |
        ((BlacklistedIP.ip == req.visitor_id) & (BlacklistedIP.kind == "visitor"))
    )
    if not ban:
        raise HTTPException(400, "No active ban found for this visitor.")

    existing = BanAppeal.get_or_none(
        (BanAppeal.ip == client_ip) | (BanAppeal.visitor_id == req.visitor_id),
        BanAppeal.status == "pending",
    )
    if existing:
        raise HTTPException(400, "An appeal is already pending review.")

    BanAppeal.create(
        ip=client_ip,
        visitor_id=req.visitor_id,
        message=req.message[:config.limits.max_message_length],
    )
    return {"ok": True}


@router.get("/api/static-pages/{slug}")
def get_static_page_content(slug: str):
    """Public: the exact content a bot's "agreement" option button shows in
    its consent modal (see Bot.options_json's optional "agreement" field,
    content_mode="static_page"). Published pages only — an unpublished page
    must never leak through a chat widget just because its slug is known."""
    p = StaticPage.get_or_none(StaticPage.slug == slug, StaticPage.is_published == True)
    if not p:
        raise HTTPException(404, "Page not found")
    return {"title": p.title, "body": p.body}


class TermsAcceptanceRequest(BaseModel):
    visitor_id: str = ""
    bot_id: int | None = None
    option_label: str = ""
    content_mode: str = "static_page"
    static_page_slug: str = ""
    content_snapshot: str = ""
    accepted: bool = False


@router.post("/api/terms-acceptance")
async def log_terms_acceptance(req: TermsAcceptanceRequest, request: Request):
    """Public endpoint: record a visitor's accept/decline decision on a bot
    "agreement" option button, for compliance proof (see TermsAcceptanceLog's
    docstring — content_snapshot is the exact text they saw, not just a
    reference, since a linked StaticPage's content can change later).

    Rate-limited per IP via the DB itself (same reasoning as
    /api/cookie-consent: survives restarts, correct across worker
    processes) — max 20 records in a rolling 24-hour window.
    """
    from ... import seclog as _seclog
    ip = _seclog.client_ip(request)

    window_start = utcnow() - timedelta(hours=24)
    recent_count = (
        TermsAcceptanceLog
        .select()
        .where(
            TermsAcceptanceLog.ip_address == ip,
            TermsAcceptanceLog.created_at >= window_start,
        )
        .count()
    )
    if recent_count >= 20:
        raise HTTPException(429, "Too many requests — try again later")

    visitor_id = (req.visitor_id or "")[:64]
    if not visitor_id:
        raise HTTPException(400, "visitor_id required")
    content_mode = req.content_mode if req.content_mode in ("static_page", "custom_text") else "static_page"
    ua = request.headers.get("user-agent", "")[:512]
    TermsAcceptanceLog.create(
        visitor_id=visitor_id,
        bot_id=req.bot_id,
        option_label=(req.option_label or "")[:128],
        content_mode=content_mode,
        static_page_slug=(req.static_page_slug or "")[:140],
        content_snapshot=req.content_snapshot or "",
        accepted=bool(req.accepted),
        ip_address=ip, user_agent=ua,
    )
    return {"ok": True}
