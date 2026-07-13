"""Instagram DM channel admin settings. Same shape as routes/admin/messenger.py: the admin pastes
their own Meta App + Instagram professional account's credentials, we
validate them against Meta's Graph API before saving and hand back a verify
token to paste into the account's webhook subscription dashboard.
"""
from __future__ import annotations
import secrets
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ...channels import instagram
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/instagram/status")
def instagram_status(admin: Agent = Depends(require_permission("manage_settings"))):
    return {
        "enabled": instagram.is_enabled(),
        "has_access_token": bool(instagram.access_token()),
        "has_app_secret": bool(instagram.app_secret()),
        "has_verify_token": bool(instagram.verify_token()),
        "webhook_path": "/api/channels/instagram/webhook",
    }


@router.post("/instagram/setup")
async def instagram_setup(req: InstagramChannelSetup, admin: Agent = Depends(require_permission("manage_settings"))):
    access_token = req.access_token.strip()
    app_secret = req.app_secret.strip()
    if not access_token or not app_secret:
        raise HTTPException(400, "Access token and app secret are required")
    verify_token = req.verify_token.strip() or secrets.token_urlsafe(24)

    result = await instagram.get_account_info(access_token)
    if result.get("error"):
        raise HTTPException(400, f"Meta rejected these credentials: {result['error'].get('message', 'unknown error')}")

    instagram.save_settings(access_token, app_secret, verify_token, req.enabled)
    _audit(admin.display_name or admin.username, "instagram_channel_setup", "settings", None,
           f"enabled={req.enabled} account={result.get('username', '')}")
    return {
        "ok": True,
        "username": result.get("username", ""),
        "name": result.get("name", ""),
        "verify_token": verify_token,
        "webhook_path": "/api/channels/instagram/webhook",
    }


@router.post("/instagram/disable")
async def instagram_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    instagram.save_settings(
        instagram.access_token(), instagram.app_secret(), instagram.verify_token(), False,
    )
    _audit(admin.display_name or admin.username, "instagram_channel_disable", "settings", None, "")
    return {"ok": True}
