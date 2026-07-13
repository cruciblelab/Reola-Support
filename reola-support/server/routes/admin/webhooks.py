"""Webhook destination admin CRUD.

The event-firing engine (webhook_sender.fire_event) is called unconditionally
from core hot-path code (routes/chat.py) and stays always-shipped; only this
management UI for configuring destinations is the removable per-tier piece.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, WebhookConfig
from ...auth import require_permission
from ...webhook_sender import fire_event_single
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/webhooks")
def list_webhooks(admin: Agent = Depends(require_permission("manage_webhooks"))):
    return [
        {"id": w.id, "name": w.name, "type": w.type, "url": w.url,
         "telegram_chat_id": w.telegram_chat_id, "events_json": w.events_json,
         # Presence only — the secret itself is never sent back down once set,
         # same convention as api_keys.py's key_prefix-only listing.
         "has_secret": bool(w.secret),
         "is_enabled": w.is_enabled, "created_at": w.created_at.isoformat()}
        for w in WebhookConfig.select().order_by(WebhookConfig.created_at)
    ]

@router.post("/webhooks")
def create_webhook(req: WebhookCreate, admin: Agent = Depends(require_permission("manage_webhooks"))):
    w = WebhookConfig.create(
        name=req.name, type=req.type, url=req.url,
        telegram_chat_id=req.telegram_chat_id, events_json=req.events_json,
        secret=req.secret, is_enabled=req.is_enabled,
    )
    _audit(admin.display_name or admin.username, "webhook_create", "webhook", w.id, f"{req.type}: {req.name}")
    return {"id": w.id, "name": w.name}

@router.patch("/webhooks/{webhook_id}")
def update_webhook(webhook_id: int, req: WebhookUpdate, admin: Agent = Depends(require_permission("manage_webhooks"))):
    w = WebhookConfig.get_or_none(WebhookConfig.id == webhook_id)
    if not w:
        raise HTTPException(404, "Webhook not found")
    updates = {}
    if req.name is not None: updates["name"] = req.name
    if req.url is not None: updates["url"] = req.url
    if req.telegram_chat_id is not None: updates["telegram_chat_id"] = req.telegram_chat_id
    if req.events_json is not None: updates["events_json"] = req.events_json
    if req.secret is not None: updates["secret"] = req.secret
    if req.is_enabled is not None: updates["is_enabled"] = req.is_enabled
    if updates:
        WebhookConfig.update(**updates).where(WebhookConfig.id == webhook_id).execute()
    return {"ok": True}

@router.delete("/webhooks/{webhook_id}")
def delete_webhook(webhook_id: int, admin: Agent = Depends(require_permission("manage_webhooks"))):
    WebhookConfig.delete().where(WebhookConfig.id == webhook_id).execute()
    return {"ok": True}

@router.post("/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: int, admin: Agent = Depends(require_permission("manage_webhooks"))):
    w = WebhookConfig.get_or_none(WebhookConfig.id == webhook_id)
    if not w:
        raise HTTPException(404, "Webhook not found")
    await fire_event_single(w, "test", {"message": "Reola Support test webhook", "webhook_id": webhook_id})
    return {"ok": True}
