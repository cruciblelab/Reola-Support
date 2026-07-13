"""Messenger (Facebook Page) channel admin settings. Same shape as routes/admin/whatsapp.py:
the admin pastes their own Meta App + Page's credentials, we validate them
against Meta's Graph API before saving and hand back a verify token to paste
into the Page's webhook subscription dashboard.
"""
from __future__ import annotations
import secrets
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ...channels import messenger
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/messenger/status")
def messenger_status(admin: Agent = Depends(require_permission("manage_settings"))):
    return {
        "enabled": messenger.is_enabled(),
        "has_access_token": bool(messenger.access_token()),
        "has_app_secret": bool(messenger.app_secret()),
        "has_verify_token": bool(messenger.verify_token()),
        "webhook_path": "/api/channels/messenger/webhook",
    }


@router.post("/messenger/setup")
async def messenger_setup(req: MessengerChannelSetup, admin: Agent = Depends(require_permission("manage_settings"))):
    access_token = req.access_token.strip()
    app_secret = req.app_secret.strip()
    if not access_token or not app_secret:
        raise HTTPException(400, "Access token and app secret are required")
    verify_token = req.verify_token.strip() or secrets.token_urlsafe(24)

    result = await messenger.get_page_info(access_token)
    if result.get("error"):
        raise HTTPException(400, f"Meta rejected these credentials: {result['error'].get('message', 'unknown error')}")

    messenger.save_settings(access_token, app_secret, verify_token, req.enabled)
    _audit(admin.display_name or admin.username, "messenger_channel_setup", "settings", None,
           f"enabled={req.enabled} page={result.get('name', '')}")
    return {
        "ok": True,
        "page_name": result.get("name", ""),
        "verify_token": verify_token,
        "webhook_path": "/api/channels/messenger/webhook",
    }


@router.post("/messenger/disable")
async def messenger_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    messenger.save_settings(
        messenger.access_token(), messenger.app_secret(), messenger.verify_token(), False,
    )
    _audit(admin.display_name or admin.username, "messenger_channel_disable", "settings", None, "")
    return {"ok": True}
