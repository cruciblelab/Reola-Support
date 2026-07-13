"""Discord ticket-bridge admin settings.

Covers credentials (bot token / application id / Ed25519 public key /
guild), the ticket-panel configuration, publishing the panel message into
the guild, and a status endpoint the settings page polls. The status
includes content_intent_suspected_missing — the runtime detector for the
one Developer-Portal switch (Message Content Intent) that token validation
cannot check but without which every ticket message arrives blank; the UI
turns its setup callout red on it.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException
from fastapi.responses import PlainTextResponse

from ...database import Agent, TicketTranscript
from ...auth import require_permission
from ... import discord_channel
from ...discord_channel import BUTTON_ID
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/discord/status")
def discord_status(admin: Agent = Depends(require_permission("manage_settings"))):
    panel = discord_channel.panel_config()
    return {
        "enabled": discord_channel.is_enabled(),
        "has_token": bool(discord_channel.bot_token()),
        "application_id": discord_channel.application_id(),
        "public_key": discord_channel.public_key(),
        "guild_id": discord_channel.guild_id(),
        "interactions_path": "/api/discord/interactions",
        "panel": panel,
        "gateway": dict(discord_channel.STATUS),
    }


@router.post("/discord/setup")
async def discord_setup(req: DiscordChannelSetup,
                        admin: Agent = Depends(require_permission("manage_settings"))):
    token = req.bot_token.strip() or discord_channel.bot_token()
    if not token:
        raise HTTPException(400, "Bot token is required")
    if not req.application_id.strip() or not req.public_key.strip() or not req.guild_id.strip():
        raise HTTPException(400, "Application ID, public key, and server (guild) ID are required")
    try:
        bytes.fromhex(req.public_key.strip())
    except ValueError:
        raise HTTPException(400, "Public key must be the hex string from the Discord Developer Portal")

    check = await discord_channel.verify_bot_token(token)
    if not check.get("ok"):
        raise HTTPException(400, f"Discord rejected this bot token: {check.get('description', 'unknown error')}")

    discord_channel.save_settings(
        token=req.bot_token.strip(),  # "" keeps the stored one (save_settings skips blanks)
        app_id=req.application_id, pub_key=req.public_key,
        gid=req.guild_id, enabled=req.enabled,
    )
    discord_channel.invalidate_roles_cache()
    bot = check.get("bot", {})
    _audit(admin.display_name or admin.username, "discord_channel_setup", "settings", None,
           f"enabled={req.enabled} bot={bot.get('username', '')}")
    # Best-effort: (re)register /link and /blacklist for this guild whenever
    # settings are saved, so admins don't need a separate manual step for
    # the common case. Failure here doesn't block saving credentials — the
    # settings page also exposes a manual "Sync Commands" retry.
    cmd_result = await discord_channel.register_slash_commands()
    return {"ok": True, "bot_username": bot.get("username", ""), "commands_synced": cmd_result.get("ok", False)}


@router.post("/discord/panel")
async def discord_panel_save(req: DiscordPanelSetup,
                             admin: Agent = Depends(require_permission("manage_settings"))):
    if not req.panel_channel_id.strip():
        raise HTTPException(400, "Panel channel ID is required")
    discord_channel.save_panel_config(
        panel_channel_id=req.panel_channel_id,
        ticket_category_id=req.ticket_category_id,
        panel_title=req.panel_title,
        panel_body=req.panel_body,
        button_label=req.button_label,
        welcome_message=req.welcome_message,
    )
    _audit(admin.display_name or admin.username, "discord_panel_config", "settings", None, "")
    return {"ok": True}


@router.post("/discord/panel/publish")
async def discord_panel_publish(admin: Agent = Depends(require_permission("manage_settings"))):
    """Post (or re-post) the ticket-panel message with its button into the
    configured channel. Republishing deletes the previous panel message
    first so the guild never accumulates stale buttons."""
    if not discord_channel.is_enabled():
        raise HTTPException(400, "Configure and enable the Discord channel first")
    panel = discord_channel.panel_config()
    channel_id = panel["panel_channel_id"]
    if not channel_id:
        raise HTTPException(400, "Set the panel channel ID first")

    if panel["panel_message_id"]:
        await discord_channel.delete_channel_message(channel_id, panel["panel_message_id"])

    msg = await discord_channel.post_channel_message(channel_id, {
        "embeds": [{
            "title": panel["panel_title"],
            "description": panel["panel_body"],
            "color": 0x6366F1,
        }],
        "components": [{
            "type": 1,
            "components": [{
                "type": 2, "style": 1,
                "label": panel["button_label"][:80],
                "custom_id": BUTTON_ID,
            }],
        }],
    })
    if msg is None:
        raise HTTPException(400, "Discord refused the panel message — check the channel ID and that the bot can post there")
    discord_channel._set("discord_panel_message_id", str(msg["id"]))
    _audit(admin.display_name or admin.username, "discord_panel_publish", "settings", None,
           f"channel={channel_id}")
    return {"ok": True, "message_id": str(msg["id"])}


@router.post("/discord/commands/sync")
async def discord_commands_sync(admin: Agent = Depends(require_permission("manage_settings"))):
    """Manual re-registration of /link and /blacklist for this guild —
    useful after a command definition changes or if auto-sync on save
    failed (e.g. Discord was briefly unreachable)."""
    result = await discord_channel.register_slash_commands()
    if not result.get("ok"):
        raise HTTPException(400, result.get("description", "Command sync failed"))
    _audit(admin.display_name or admin.username, "discord_commands_sync", "settings", None,
           ",".join(result.get("commands", [])))
    return result


@router.post("/discord/disable")
async def discord_disable(admin: Agent = Depends(require_permission("manage_settings"))):
    discord_channel.save_settings(
        token="", app_id=discord_channel.application_id(),
        pub_key=discord_channel.public_key(), gid=discord_channel.guild_id(),
        enabled=False,
    )
    _audit(admin.display_name or admin.username, "discord_channel_disable", "settings", None, "")
    return {"ok": True}


@router.get("/discord/transcripts")
def discord_transcripts_list(admin: Agent = Depends(require_permission("manage_settings"))):
    """Most recent 50 ticket-close snapshots — see database.TicketTranscript
    for why a ticket can have more than one (reopened-then-reclosed)."""
    rows = (TicketTranscript.select()
            .order_by(TicketTranscript.created_at.desc())
            .limit(50))
    return {"items": [
        {
            "id": t.id,
            "conversation_id": t.conversation_id,
            "visitor_name": t.visitor_name,
            "discord_channel_id": t.discord_channel_id,
            "message_count": t.message_count,
            "created_at": t.created_at.isoformat(),
        }
        for t in rows
    ]}


@router.get("/discord/transcripts/{transcript_id}/download")
def discord_transcript_download(transcript_id: int,
                                admin: Agent = Depends(require_permission("manage_settings"))):
    t = TicketTranscript.get_or_none(TicketTranscript.id == transcript_id)
    if not t:
        raise HTTPException(404, "Transcript not found")
    filename = f"ticket-{t.conversation_id}-{t.created_at.strftime('%Y%m%d-%H%M%S')}.txt"
    return PlainTextResponse(t.content, headers={"Content-Disposition": f'attachment; filename="{filename}"'})
