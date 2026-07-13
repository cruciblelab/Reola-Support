"""Telegram messaging-channel admin settings.

This only covers the admin setup UI (bot token / webhook registration).
telegram_channel.py itself (the send/receive engine) is called from core
hot-path code (routes/chat.py's webhook handler, conversations.py's
send_message) and stays always-shipped — without a token configured here,
telegram_channel.is_enabled() simply returns False.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ... import telegram_channel
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/telegram/status")
def telegram_status(admin: Agent = Depends(require_permission("manage_settings"))):
    return {
        "enabled": telegram_channel.is_enabled(),
        "has_token": bool(telegram_channel.bot_token()),
        "public_base_url": telegram_channel.public_base_url(),
        "webhook_path": "/api/telegram/webhook",
    }


@router.post("/telegram/setup")
async def telegram_setup(req: TelegramChannelSetup, admin: Agent = Depends(require_permission("manage_settings"))):
    token = req.bot_token.strip()
    base_url = req.public_base_url.strip()
    if not token or not base_url:
        raise HTTPException(400, "Bot token and public base URL are required")
    if not base_url.lower().startswith("https://"):
        raise HTTPException(400, "Public base URL must be https://")

    me = await telegram_channel.get_me(token)
    if not me.get("ok"):
        raise HTTPException(400, f"Telegram rejected this bot token: {me.get('description', 'unknown error')}")

    telegram_channel.save_settings(token, base_url, req.enabled)
    hook_result = await telegram_channel.register_webhook() if req.enabled else {"ok": True}
    _audit(admin.display_name or admin.username, "telegram_channel_setup", "settings", None,
           f"enabled={req.enabled} bot=@{me.get('result', {}).get('username', '')}")
    return {
        "ok": True,
        "bot_username": me.get("result", {}).get("username", ""),
        "webhook": hook_result,
    }


@router.post("/telegram/disable")
async def telegram_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    result = await telegram_channel.delete_webhook()
    telegram_channel.save_settings(telegram_channel.bot_token(), telegram_channel.public_base_url(), False)
    _audit(admin.display_name or admin.username, "telegram_channel_disable", "settings", None, "")
    return {"ok": True, "webhook": result}
