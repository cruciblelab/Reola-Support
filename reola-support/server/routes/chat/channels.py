"""Inbound delivery for non-website channels (Telegram/WhatsApp/Messenger/
Instagram/Line/email): the generic per-provider webhook endpoint, the legacy
Telegram-specific alias, and the shared conversation-creation + dispatch path
every adapter's inbound message funnels through."""
from __future__ import annotations
import asyncio
import json
from fastapi import HTTPException, Request
from fastapi.responses import PlainTextResponse
from ...clock import utcnow
from ...database import Conversation, Message
from ...webhook_sender import fire_event
from ...ws_manager import manager
from ... import ratelimit
from ... import automation_engine
from ... import automation_actions
from ... import contacts
from ...channels import registry as channel_registry
from ._base import router, _get_visitor_conv_lock, _msg_dict, _conv_dict
from .replies import _automation_reply


async def _process_inbound_message(channel_key: str, adapter, im) -> None:
    """Shared conversation-creation + dispatch path for every channel's
    inbound message, generalized from the old Telegram-only webhook body.
    A channel has no BotRule/AI auto-reply step (those are website-widget
    concepts), so there's nothing for AutomationRule's auto_reply action to
    ever collide with here."""
    from ...config import config
    text = im.text[:config.limits.max_message_length]
    visitor_name = im.visitor_name[:255]
    visitor_id = adapter.visitor_id_for(im.external_id)

    conv_lock = _get_visitor_conv_lock(visitor_id)
    created = False
    async with conv_lock:
        conv = Conversation.get_or_none(Conversation.visitor_id == visitor_id, Conversation.status != "closed")
        if conv is None:
            contact = contacts.get_or_create_for_visitor(visitor_id, channel=channel_key, name=visitor_name)
            conv = Conversation.create(
                visitor_id=visitor_id,
                visitor_name=visitor_name,
                status="open",
                site_name=adapter.display_name,
                channel=channel_key,
                contact=contact,
            )
            created = True
        elif visitor_name and conv.visitor_name != visitor_name:
            Conversation.update(visitor_name=visitor_name).where(Conversation.id == conv.id).execute()
            conv.visitor_name = visitor_name

    m = Message.create(
        conversation=conv, sender_type="visitor", sender_id=visitor_id,
        sender_name=visitor_name, content=text,
        file_url=im.file_url, file_name=im.file_name,
    )
    Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()

    if created:
        await manager.broadcast_to_agents({"type": "new_conversation", "conversation": _conv_dict(conv)})
        asyncio.create_task(fire_event("new_conversation", {"conversation": _conv_dict(conv)}))
        new_conv_matched = automation_engine.evaluate("new_conversation", {
            "now": utcnow(),
            "department_id": conv.department_id,
            "priority": conv.priority,
            "channel": conv.channel,
            "is_new_conversation": True,
            "message_text": text,
        })
        if new_conv_matched:
            auto_reply = await automation_actions.run_actions(conv, new_conv_matched, reply_already_sent=False)
            if auto_reply:
                asyncio.create_task(_automation_reply(conv, auto_reply))

    payload = {"type": "message", "conversation_id": conv.id, "message": _msg_dict(m)}
    await manager.broadcast_to_watchers(conv.id, {**payload, "visitor_name": visitor_name})
    await manager.broadcast_to_agents_not_watching(conv.id, {**payload, "visitor_name": visitor_name})
    asyncio.create_task(fire_event("new_message", {
        "conversation_id": conv.id, "message": _msg_dict(m), "visitor_name": visitor_name,
    }))

    msg_matched = automation_engine.evaluate("new_message", {
        "now": utcnow(),
        "department_id": conv.department_id,
        "priority": conv.priority,
        "channel": conv.channel,
        "is_new_conversation": created,
        "message_text": text,
    })
    if msg_matched:
        auto_reply = await automation_actions.run_actions(conv, msg_matched, reply_already_sent=False)
        if auto_reply:
            asyncio.create_task(_automation_reply(conv, auto_reply))


async def _channel_webhook_post(channel_key: str, request: Request):
    """Shared inbound-delivery handler behind both the generic
    /api/channels/{channel_key}/webhook route and the legacy
    /api/telegram/webhook alias. Always returns 200 (even when we don't
    process the delivery) because a non-2xx response makes most providers
    retry the same delivery repeatedly, and Meta-style providers can
    eventually auto-disable a webhook subscription that keeps erroring."""
    adapter = channel_registry.get(channel_key)
    if adapter is None:
        raise HTTPException(404, "Unknown channel")

    # Must read the raw body before any JSON parsing — HMAC-style signature
    # verification (e.g. WhatsApp's X-Hub-Signature-256) is computed over the
    # exact bytes on the wire, not a re-serialized object.
    raw_body = await request.body()
    if not await adapter.verify_webhook_post(request.headers, raw_body):
        return {"ok": True}
    if not adapter.is_enabled():
        return {"ok": True}

    try:
        payload = json.loads(raw_body)
    except Exception:
        return {"ok": True}

    try:
        messages = await adapter.parse_inbound(payload)
    except Exception:
        return {"ok": True}

    for im in messages:
        # At-least-once redelivery dedup: skip a delivery we've already
        # processed. Adapters with no provider-native message id (message_id
        # left "") simply skip this check — reuses the existing
        # Redis-backed/in-memory ratelimit.allow() sliding window instead of
        # a new table.
        if im.message_id and not ratelimit.allow(
            f"{channel_key}-msg:{im.message_id}", max_count=1, window_seconds=86400
        ):
            continue
        await _process_inbound_message(channel_key, adapter, im)

    return {"ok": True}


@router.get("/api/channels/{channel_key}/webhook")
async def channel_webhook_get(channel_key: str, request: Request):
    """Provider GET subscription handshake (Meta-style hub.challenge).
    Deliberately not gated by is_enabled() — Meta calls this from the
    customer's own dashboard "subscribe" click, which can happen before
    the admin has flipped the channel on in our settings; gating it would
    make first-time setup impossible."""
    adapter = channel_registry.get(channel_key)
    if adapter is None:
        raise HTTPException(404, "Unknown channel")
    challenge = await adapter.verify_webhook_get(dict(request.query_params))
    if challenge is None:
        raise HTTPException(403, "Verification failed")
    return PlainTextResponse(challenge)


@router.post("/api/channels/{channel_key}/webhook")
async def channel_webhook_post(channel_key: str, request: Request):
    return await _channel_webhook_post(channel_key, request)


@router.post("/api/telegram/webhook")
async def telegram_webhook(request: Request):
    """Legacy alias: existing installs already have this exact URL
    registered with Telegram via setWebhook, from before the generic
    /api/channels/{channel_key}/webhook route existed. Delegates to the
    same handler so it never needs re-registering."""
    return await _channel_webhook_post("telegram", request)
