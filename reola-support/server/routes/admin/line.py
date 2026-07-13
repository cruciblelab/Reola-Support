"""LINE Messaging API channel admin settings. LINE has no GET subscription handshake, so unlike
Messenger/Instagram/WhatsApp there is no verify_token to generate or hand
back — the admin only pastes their LINE Official Account's own channel
access token and channel secret, validated live against LINE's API before
saving.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ...channels import line
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/line/status")
def line_status(admin: Agent = Depends(require_permission("manage_settings"))):
    return {
        "enabled": line.is_enabled(),
        "has_access_token": bool(line.access_token()),
        "has_channel_secret": bool(line.channel_secret()),
        "webhook_path": "/api/channels/line/webhook",
    }


@router.post("/line/setup")
async def line_setup(req: LineChannelSetup, admin: Agent = Depends(require_permission("manage_settings"))):
    access_token = req.access_token.strip()
    channel_secret = req.channel_secret.strip()
    if not access_token or not channel_secret:
        raise HTTPException(400, "Channel access token and channel secret are required")

    result = await line.get_bot_info(access_token)
    if result.get("error"):
        raise HTTPException(400, f"LINE rejected these credentials: {result['error'].get('message', 'unknown error')}")

    line.save_settings(access_token, channel_secret, req.enabled)
    _audit(admin.display_name or admin.username, "line_channel_setup", "settings", None,
           f"enabled={req.enabled} bot={result.get('displayName', '')}")
    return {
        "ok": True,
        "display_name": result.get("displayName", ""),
        "webhook_path": "/api/channels/line/webhook",
    }


@router.post("/line/disable")
async def line_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    line.save_settings(line.access_token(), line.channel_secret(), False)
    _audit(admin.display_name or admin.username, "line_channel_disable", "settings", None, "")
    return {"ok": True}
