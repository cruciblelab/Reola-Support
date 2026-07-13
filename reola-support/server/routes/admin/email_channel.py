"""Email live-chat channel admin settings. Named email_channel.py (not email.py) to avoid colliding
with routes/admin/email.py, which is the unrelated marketing-broadcast
opt-in list.

Unlike every other channel here, there's no webhook to subscribe — the admin
pastes their own mailbox's IMAP (inbound) and SMTP (outbound) credentials,
validated live via server/channels/email.py's test_connection() before
saving. IMAP is assumed over SSL and SMTP over STARTTLS; see that module's
docstring for why there are no separate use_ssl/use_tls toggles.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ...channels import email as email_channel
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/email-channel/status")
def email_channel_status(admin: Agent = Depends(require_permission("manage_settings"))):
    return {
        "enabled": email_channel.is_enabled(),
        "imap_host": email_channel.imap_host(),
        "imap_port": email_channel.imap_port(),
        "smtp_host": email_channel.smtp_host(),
        "smtp_port": email_channel.smtp_port(),
        "username": email_channel.username(),
        "from_name": email_channel.from_name(),
        "has_password": bool(email_channel.password()),
    }


@router.post("/email-channel/setup")
async def email_channel_setup(req: EmailChannelSetup, admin: Agent = Depends(require_permission("manage_settings"))):
    imap_host = req.imap_host.strip()
    smtp_host = req.smtp_host.strip()
    username = req.username.strip()
    password = req.password.strip()
    if not imap_host or not smtp_host or not username or not password:
        raise HTTPException(400, "IMAP host, SMTP host, username, and password are required")

    result = await email_channel.test_connection(
        imap_host, req.imap_port, smtp_host, req.smtp_port, username, password,
    )
    if result.get("error"):
        raise HTTPException(400, result["error"].get("message", "Couldn't connect with these credentials"))

    email_channel.save_settings(
        imap_host, req.imap_port, smtp_host, req.smtp_port, username, password, req.from_name, req.enabled,
    )
    _audit(admin.display_name or admin.username, "email_channel_setup", "settings", None,
           f"enabled={req.enabled} username={username}")
    return {"ok": True}


@router.post("/email-channel/disable")
async def email_channel_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    email_channel.save_settings(
        email_channel.imap_host(), email_channel.imap_port(),
        email_channel.smtp_host(), email_channel.smtp_port(),
        email_channel.username(), email_channel.password(),
        email_channel.from_name(), False,
    )
    _audit(admin.display_name or admin.username, "email_channel_disable", "settings", None, "")
    return {"ok": True}
