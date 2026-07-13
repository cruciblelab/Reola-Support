"""WhatsApp Cloud API channel admin settings.

Unlike Telegram (which self-registers its webhook via the Bot API's
setWebhook call), Meta has no equivalent registration endpoint — the admin
pastes our webhook URL and a verify token into their own Meta App's
dashboard by hand. This route validates + stores the credentials and hands
back the verify token to paste over there; it never talks to Meta's
webhook-subscription configuration itself. The actual send/receive engine
(server/channels/whatsapp.py) is called from core hot-path code
(routes/chat.py's generic webhook route, conversations.py's send_message)
and stays always-shipped — without credentials configured here,
whatsapp.is_enabled() simply returns False.
"""
from __future__ import annotations
import secrets
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ...channels import whatsapp
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/whatsapp/status")
def whatsapp_status(admin: Agent = Depends(require_permission("manage_settings"))):
    return {
        "enabled": whatsapp.is_enabled(),
        "phone_number_id": whatsapp.phone_number_id(),
        "has_access_token": bool(whatsapp.access_token()),
        "has_app_secret": bool(whatsapp.app_secret()),
        "has_verify_token": bool(whatsapp.verify_token()),
        "webhook_path": "/api/channels/whatsapp/webhook",
    }


@router.post("/whatsapp/setup")
async def whatsapp_setup(req: WhatsAppChannelSetup, admin: Agent = Depends(require_permission("manage_settings"))):
    phone_number_id = req.phone_number_id.strip()
    access_token = req.access_token.strip()
    app_secret = req.app_secret.strip()
    if not phone_number_id or not access_token or not app_secret:
        raise HTTPException(400, "Phone number ID, access token, and app secret are required")
    # The verify token is a shared secret WE pick and the admin copies into
    # Meta's dashboard (there's no API to set it the other way around), so
    # auto-generate one when they don't supply their own.
    verify_token = req.verify_token.strip() or secrets.token_urlsafe(24)

    result = await whatsapp.get_phone_number(phone_number_id, access_token)
    if result.get("error"):
        raise HTTPException(400, f"Meta rejected these credentials: {result['error'].get('message', 'unknown error')}")

    whatsapp.save_settings(phone_number_id, access_token, app_secret, verify_token, req.enabled)
    _audit(admin.display_name or admin.username, "whatsapp_channel_setup", "settings", None,
           f"enabled={req.enabled} phone={result.get('display_phone_number', '')}")
    return {
        "ok": True,
        "display_phone_number": result.get("display_phone_number", ""),
        "verified_name": result.get("verified_name", ""),
        "verify_token": verify_token,
        "webhook_path": "/api/channels/whatsapp/webhook",
    }


@router.post("/whatsapp/disable")
async def whatsapp_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    whatsapp.save_settings(
        whatsapp.phone_number_id(), whatsapp.access_token(), whatsapp.app_secret(),
        whatsapp.verify_token(), False,
    )
    _audit(admin.display_name or admin.username, "whatsapp_channel_disable", "settings", None, "")
    return {"ok": True}
