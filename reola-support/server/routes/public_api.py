"""Public REST API for third-party integrations (/api/v1/*).

A sibling of chat.py/forms.py/kb.py, not part of routes/admin/ — admin
routes are JWT-bearer authenticated for the dashboard; these are
authenticated by a per-integration API key instead (Authorization: Bearer
<key> or X-API-Key), rate-limited per key (not per IP, since callers here are
authenticated integrations rather than anonymous visitors — see
server/ratelimit.py).

Response shapes are deliberately minimal and hand-written rather than reused
from routes/admin/_base.py or routes/chat.py: those helpers expose internal-
only fields (assigned-agent detail, raw SLA internals, debug department
names) that shouldn't be locked into a stable third-party contract, and
importing from routes/admin/ here would create a dependency between sibling
routers that doesn't exist anywhere else in the app.
"""
from __future__ import annotations
import asyncio
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..clock import utcnow
from ..config import config
from ..database import (
    Agent, ApiKey, Contact, ContactIdentity, Conversation, ConversationTag,
    Department, Message, Tag, Team, database,
)
from .. import api_keys as api_keys_lib
from .. import automation_actions
from .. import automation_engine
from .. import contacts as contacts_svc
from .. import ratelimit
from ..channels import registry as channel_registry
from ..webhook_sender import fire_event
from ..ws_manager import manager

router = APIRouter(prefix="/api/v1", tags=["public_api"])

_MAX_PAGE_SIZE = 100


def _get_api_key(request: Request) -> ApiKey:
    auth_header = request.headers.get("Authorization", "")
    raw = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    if not raw:
        raw = (request.headers.get("X-API-Key") or "").strip()
    if not raw:
        raise HTTPException(401, "API key required (Authorization: Bearer <key> or X-API-Key header)")
    key = api_keys_lib.authenticate(raw)
    if key is None:
        raise HTTPException(401, "Invalid or disabled API key")
    if not ratelimit.allow(f"apikey:{key.id}", config.rate_limits.api_key_max, config.rate_limits.api_key_window_seconds):
        raise HTTPException(429, "Rate limit exceeded for this API key")
    return key


def require_scope(scope: str):
    def _dep(key: ApiKey = Depends(_get_api_key)) -> ApiKey:
        if not api_keys_lib.has_scope(key, scope):
            raise HTTPException(403, f"This API key does not have the '{scope}' scope")
        return key
    return _dep


def _pub_msg_dict(msg: Message) -> dict:
    return {
        "id": msg.id,
        "sender_type": msg.sender_type,
        "sender_name": msg.sender_name,
        "content": msg.content,
        "created_at": msg.created_at.isoformat(),
    }


def _pub_conv_summary(conv: Conversation) -> dict:
    return {
        "id": conv.id,
        "visitor_name": conv.visitor_name,
        "visitor_email": conv.visitor_email,
        "status": conv.status,
        "priority": getattr(conv, "priority", "normal"),
        "channel": getattr(conv, "channel", "website"),
        "created_at": conv.created_at.isoformat(),
        "updated_at": conv.updated_at.isoformat(),
        "closed_at": conv.closed_at.isoformat() if conv.closed_at else None,
    }


def _pub_conv_detail(conv: Conversation) -> dict:
    msgs = list(Message.select().where(Message.conversation == conv).order_by(Message.created_at))
    return {**_pub_conv_summary(conv), "messages": [_pub_msg_dict(m) for m in msgs]}


@router.get("/me")
def get_me(key: ApiKey = Depends(_get_api_key)):
    try:
        scopes = json.loads(key.scopes or "[]")
    except Exception:
        scopes = []
    return {"id": key.id, "name": key.name, "key_prefix": key.key_prefix, "scopes": scopes}


@router.get("/conversations")
def list_conversations(
    status: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=_MAX_PAGE_SIZE),
    key: ApiKey = Depends(require_scope("read")),
):
    query = Conversation.select().order_by(Conversation.updated_at.desc())
    if status in ("open", "assigned", "closed"):
        query = query.where(Conversation.status == status)
    total = query.count()
    rows = query.paginate(page, page_size)
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "conversations": [_pub_conv_summary(c) for c in rows],
    }


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: int, key: ApiKey = Depends(require_scope("read"))):
    conv = Conversation.get_or_none(Conversation.id == conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return _pub_conv_detail(conv)


class PublicSendMessageRequest(BaseModel):
    content: str = Field(max_length=50_000)


@router.post("/conversations/{conv_id}/messages")
async def send_message(conv_id: int, req: PublicSendMessageRequest, key: ApiKey = Depends(require_scope("write"))):
    conv = Conversation.get_or_none(Conversation.id == conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    content = req.content.strip()
    if not content:
        raise HTTPException(400, "Message cannot be empty")
    content = content[:config.limits.max_message_length]

    msg = Message.create(
        conversation=conv,
        sender_type="agent",
        sender_id=f"api:{key.id}",
        sender_name=f"API ({key.name})",
        content=content,
    )
    Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()
    if conv.first_response_at is None:
        Conversation.update(first_response_at=utcnow()).where(
            Conversation.id == conv.id, Conversation.first_response_at.is_null()
        ).execute()

    adapter = channel_registry.get(conv.channel)
    if adapter:
        external_id = conv.visitor_id.split(":", 1)[-1]
        delivered = await adapter.send_message(external_id, content, sender_name=msg.sender_name)
    else:
        delivered = await manager.send_to_visitor(conv.visitor_id, {
            "type": "message",
            "conversation_id": conv.id,
            "message": _pub_msg_dict(msg),
        })
    if delivered:
        Message.update(is_delivered=True).where(Message.id == msg.id).execute()

    await manager.broadcast_to_watchers(conv.id, {
        "type": "message",
        "conversation_id": conv.id,
        "message": _pub_msg_dict(msg),
    })
    return _pub_msg_dict(msg)


@router.post("/conversations/{conv_id}/close")
async def close_conversation(conv_id: int, key: ApiKey = Depends(require_scope("write"))):
    conv = Conversation.get_or_none(Conversation.id == conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    Conversation.update(
        status="closed", closed_at=utcnow(), updated_at=utcnow()
    ).where(Conversation.id == conv.id).execute()

    await manager.send_to_visitor(conv.visitor_id, {
        "type": "conversation_closed",
        "message": "Conversation closed. Thank you.",
        "request_rating": False,
    })
    await manager.broadcast_to_agents({"type": "conversation_closed", "conversation_id": conv.id})
    asyncio.create_task(fire_event("conversation_closed", {
        "conversation_id": conv.id,
        "visitor_id": conv.visitor_id,
        "closed_by": f"api_key:{key.name}",
    }))
    return {"ok": True}


# ── Contacts ──────────────────────────────────────────────────────────────
# Identity resolution/merge logic lives in server/contacts.py; this is just
# the public HTTP surface over it, same split as routes/admin/contacts.py.

class PublicContactCreateRequest(BaseModel):
    visitor_id: str = Field(max_length=64)
    channel: str = Field(default="website", max_length=16)
    name: str = Field(default="", max_length=512)
    email: str = Field(default="", max_length=512)


class PublicContactMergeRequest(BaseModel):
    survivor_id: int
    loser_id: int


@router.post("/contacts/merge")
def merge_contacts(req: PublicContactMergeRequest, key: ApiKey = Depends(require_scope("write"))):
    try:
        survivor = contacts_svc.merge(req.survivor_id, req.loser_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return contacts_svc.profile_dict(survivor)


@router.post("/contacts")
def create_contact(req: PublicContactCreateRequest, key: ApiKey = Depends(require_scope("write"))):
    visitor_id = req.visitor_id.strip()
    if not visitor_id:
        raise HTTPException(400, "visitor_id is required")
    contact = contacts_svc.get_or_create_for_visitor(
        visitor_id, channel=req.channel or "website", name=req.name, email=req.email,
    )
    return contacts_svc.profile_dict(contact)


@router.get("/contacts")
def find_contacts(visitor_id: str = "", email: str = "",
                   key: ApiKey = Depends(require_scope("read"))):
    """Lookup by exact visitor_id (one indexed hit via ContactIdentity) or by
    email (decrypt-and-scan over non-merged contacts, mirroring
    visitor_lookup.search_visitors — email is encrypted at rest)."""
    visitor_id = visitor_id.strip()
    email = email.strip().lower()
    if not visitor_id and not email:
        raise HTTPException(400, "Provide visitor_id or email")

    if visitor_id:
        identity = ContactIdentity.get_or_none(ContactIdentity.visitor_id == visitor_id)
        if not identity:
            return {"items": []}
        return {"items": [contacts_svc.profile_dict(identity.contact)]}

    matches = [
        c for c in Contact.select().where(Contact.merged_into.is_null())
        if (c.email or "").strip().lower() == email
    ]
    return {"items": [contacts_svc.profile_dict(c) for c in matches]}


@router.get("/contacts/{contact_id}")
def get_contact(contact_id: int, key: ApiKey = Depends(require_scope("read"))):
    contact = Contact.get_or_none(Contact.id == contact_id)
    if not contact:
        raise HTTPException(404, "Contact not found")
    return contacts_svc.profile_dict(contact)


# ── Conversation creation + metadata mutation ────────────────────────────────
# POST /conversations deliberately duplicates (rather than imports) the
# create-conversation-then-evaluate-automation shape that
# routes/chat.py's _ensure_conversation()/telegram_webhook() already use —
# those are WebSocket-coupled (closing over the per-visitor ws/lock) and
# not safely extractable into a shared helper without a larger refactor.

class PublicConversationCreateRequest(BaseModel):
    visitor_id: str = Field(max_length=64)
    visitor_name: str = Field(default="", max_length=255)
    visitor_email: str = Field(default="", max_length=255)
    initial_message: str = Field(default="", max_length=50_000)


async def _send_automation_reply(conv: Conversation, reply: dict):
    """Best-effort: if a human agent claimed the conversation in the few
    hundred ms since the rule matched, don't also send a bot reply over it —
    mirrors routes/chat.py's _automation_reply for the same race."""
    await asyncio.sleep(0.6)
    fresh = Conversation.get_by_id(conv.id)
    if fresh.status == "assigned":
        return
    msg = Message.create(
        conversation=conv, sender_type="bot", sender_id="bot", sender_name="Automation",
        content=reply["text"],
    )
    Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()
    payload = {"type": "message", "conversation_id": conv.id, "message": _pub_msg_dict(msg)}
    await manager.send_to_visitor(conv.visitor_id, payload)
    await manager.broadcast_to_watchers(conv.id, payload)


@router.post("/conversations")
async def create_conversation(req: PublicConversationCreateRequest, key: ApiKey = Depends(require_scope("write"))):
    visitor_id = req.visitor_id.strip()
    if not visitor_id:
        raise HTTPException(400, "visitor_id is required")

    conv = Conversation.get_or_none(Conversation.visitor_id == visitor_id, Conversation.status != "closed")
    created = False
    if conv is None:
        contact = contacts_svc.get_or_create_for_visitor(
            visitor_id, channel="api", name=req.visitor_name, email=req.visitor_email,
        )
        conv = Conversation.create(
            visitor_id=visitor_id,
            visitor_name=req.visitor_name or "Visitor",
            visitor_email=req.visitor_email,
            status="open",
            site_name="API",
            channel="api",
            contact=contact,
        )
        created = True
    elif req.visitor_name and conv.visitor_name != req.visitor_name:
        Conversation.update(visitor_name=req.visitor_name).where(Conversation.id == conv.id).execute()
        conv.visitor_name = req.visitor_name

    content = req.initial_message.strip()[:config.limits.max_message_length]
    msg = None
    if content:
        msg = Message.create(
            conversation=conv, sender_type="visitor", sender_id=visitor_id,
            sender_name=req.visitor_name or "Visitor", content=content,
        )
        Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()

    if created:
        await manager.broadcast_to_agents({"type": "new_conversation", "conversation": _pub_conv_summary(conv)})
        asyncio.create_task(fire_event("new_conversation", {"conversation": _pub_conv_summary(conv)}))
        new_conv_matched = automation_engine.evaluate("new_conversation", {
            "now": utcnow(), "department_id": conv.department_id, "priority": conv.priority,
            "channel": conv.channel, "is_new_conversation": True, "message_text": content,
        })
        if new_conv_matched:
            auto_reply = await automation_actions.run_actions(conv, new_conv_matched, reply_already_sent=False)
            if auto_reply:
                asyncio.create_task(_send_automation_reply(conv, auto_reply))

    if msg:
        payload = {"type": "message", "conversation_id": conv.id, "message": _pub_msg_dict(msg)}
        await manager.broadcast_to_watchers(conv.id, payload)
        await manager.broadcast_to_agents_not_watching(conv.id, payload)
        asyncio.create_task(fire_event("new_message", {
            "conversation_id": conv.id, "message": _pub_msg_dict(msg),
        }))
        msg_matched = automation_engine.evaluate("new_message", {
            "now": utcnow(), "department_id": conv.department_id, "priority": conv.priority,
            "channel": conv.channel, "is_new_conversation": created, "message_text": content,
        })
        if msg_matched:
            auto_reply = await automation_actions.run_actions(conv, msg_matched, reply_already_sent=False)
            if auto_reply:
                asyncio.create_task(_send_automation_reply(conv, auto_reply))

    fresh = Conversation.get_by_id(conv.id)
    return {**_pub_conv_summary(fresh), "created": created}


class PublicConvMetadataUpdate(BaseModel):
    priority: Optional[str] = None
    department_id: Optional[int] = None
    team_id: Optional[int] = None
    assigned_agent_id: Optional[int] = None
    tag_ids: Optional[List[int]] = None


@router.patch("/conversations/{conv_id}/metadata")
def update_conversation_metadata(conv_id: int, req: PublicConvMetadataUpdate,
                                  key: ApiKey = Depends(require_scope("write"))):
    conv = Conversation.get_or_none(Conversation.id == conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")

    fields_set = req.model_fields_set
    updates: dict = {}

    if "priority" in fields_set:
        if req.priority not in ("low", "normal", "high"):
            raise HTTPException(400, "Invalid priority value")
        updates["priority"] = req.priority

    if "department_id" in fields_set:
        dept = None
        if req.department_id is not None:
            dept = Department.get_or_none(Department.id == req.department_id)
            if not dept:
                raise HTTPException(404, "Department not found")
        updates["department"] = dept

    if "team_id" in fields_set:
        team = None
        if req.team_id is not None:
            team = Team.get_or_none(Team.id == req.team_id)
            if not team:
                raise HTTPException(404, "Team not found")
        updates["team"] = team

    if "assigned_agent_id" in fields_set:
        agent = None
        if req.assigned_agent_id is not None:
            agent = Agent.get_or_none(Agent.id == req.assigned_agent_id)
            if not agent:
                raise HTTPException(404, "Agent not found")
        updates["assigned_to"] = agent
        if agent is not None:
            updates["status"] = "assigned"

    if updates:
        updates["updated_at"] = utcnow()
        Conversation.update(**updates).where(Conversation.id == conv.id).execute()

    if req.tag_ids is not None:
        tags = list(Tag.select().where(Tag.id.in_(req.tag_ids))) if req.tag_ids else []
        with database.atomic():
            ConversationTag.delete().where(ConversationTag.conversation == conv).execute()
            for tag in tags:
                ConversationTag.create(conversation=conv, tag=tag)

    fresh = Conversation.get_by_id(conv.id)
    return _pub_conv_summary(fresh)
