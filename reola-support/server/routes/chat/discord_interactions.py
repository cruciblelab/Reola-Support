"""POST /api/discord/interactions — Discord's signed Interactions endpoint.

This is deliberately NOT the generic channel webhook route: Discord has its
own handshake (PING → {"type": 1} within 3 seconds), its own signature
scheme (Ed25519 over timestamp+body, not HMAC), and its payloads are
button-clicks/modal-submits — ticket-creation side effects, not chat
messages, so ChannelAdapter.parse_inbound's "extract messages, mutate
nothing" contract doesn't fit. Chat messages arrive separately over the
Gateway (see server/discord_channel.py).

Flow: the admin publishes a "ticket panel" message with a button into a
guild channel (routes/admin/discord.py). A member clicks it → we open a
modal (name/email/issue). On submit we ACK within the 3s deadline with a
DEFERRED ephemeral response, then finish the slow part (create the private
ticket channel + its webhook + the Conversation/Contact rows + welcome
message) in a background task that edits the deferred response into
"your ticket is ready: #channel".
"""
from __future__ import annotations
import asyncio
import json
import logging

from fastapi import HTTPException, Request

from ...clock import utcnow
from ...database import Agent, Conversation, Message, Contact, BlacklistedIP
from ...webhook_sender import fire_event
from ...ws_manager import manager
from ... import contacts, discord_channel, discord_link, discord_transcripts
from ...discord_channel import BUTTON_ID, MODAL_ID
from ._base import router, _conv_dict, _msg_dict, _get_visitor_conv_lock

_log = logging.getLogger("reola_support")

# Interaction types / response types (Discord constants).
_T_PING = 1
_T_COMPONENT = 3
_T_APPLICATION_COMMAND = 2
_T_MODAL_SUBMIT = 5
_R_PONG = 1
_R_MODAL = 9
_R_DEFER_EPHEMERAL = 5
_R_MESSAGE = 4
_EPHEMERAL = 64


def _ephemeral(content: str) -> dict:
    return {"type": _R_MESSAGE, "data": {"content": content, "flags": _EPHEMERAL}}


def _ticket_modal() -> dict:
    return {
        "type": _R_MODAL,
        "data": {
            "custom_id": MODAL_ID,
            "title": "Open a support ticket",
            "components": [
                {"type": 1, "components": [{
                    "type": 4, "custom_id": "name", "style": 1, "label": "Your name",
                    "required": True, "max_length": 100,
                }]},
                {"type": 1, "components": [{
                    "type": 4, "custom_id": "email", "style": 1, "label": "E-mail (optional)",
                    "required": False, "max_length": 254,
                }]},
                {"type": 1, "components": [{
                    "type": 4, "custom_id": "issue", "style": 2, "label": "What do you need help with?",
                    "required": False, "max_length": 1500,
                }]},
            ],
        },
    }


def _modal_values(data: dict) -> dict:
    out = {}
    for row in data.get("components", []):
        for comp in row.get("components", []):
            out[comp.get("custom_id", "")] = (comp.get("value") or "").strip()
    return out


def _member_identity(payload: dict) -> tuple[str, str, str, list[str]]:
    """(user_id, display_name, avatar_url, role_ids) from an interaction."""
    member = payload.get("member") or {}
    user = member.get("user") or payload.get("user") or {}
    uid = str(user.get("id") or "")
    name = user.get("global_name") or user.get("username") or "Discord user"
    avatar = ""
    if uid and user.get("avatar"):
        avatar = f"https://cdn.discordapp.com/avatars/{uid}/{user['avatar']}.png"
    roles = [str(r) for r in (member.get("roles") or [])]
    return uid, name, avatar, roles


def _slash_options(data: dict) -> dict:
    """Flat {option_name: value} for a top-level (non-subcommand) command."""
    return {o.get("name", ""): o.get("value") for o in (data.get("options") or [])}


def _resolved_user_label(payload: dict, user_id: str) -> str:
    """Best-effort display name for a USER-option target, falling back to a
    raw mention (Discord renders <@id> as the username client-side even for
    users outside the resolved cache — e.g. someone who left the guild)."""
    users = ((payload.get("data") or {}).get("resolved") or {}).get("users") or {}
    u = users.get(user_id) or {}
    name = u.get("global_name") or u.get("username")
    return f"{name} (<@{user_id}>)" if name else f"<@{user_id}>"


def _agent_has_permission(agent: Agent, perm: str) -> bool:
    if agent.role == "admin":
        return True
    try:
        return perm in json.loads(agent.permissions or "[]")
    except Exception:
        return False


def _authorized_agent(payload: dict, *, required_permission: str | None = None) -> tuple[Agent | None, str]:
    """Resolves the invoking Discord user to a linked, active agent account
    and (optionally) checks a permission. Returns (agent, "") on success or
    (None, error_message) to show the caller."""
    uid, _, _, _ = _member_identity(payload)
    if not uid:
        return None, "Couldn't identify your Discord account."
    agent = Agent.get_or_none(Agent.discord_user_id == uid)
    if agent is None:
        return None, (
            "Your Discord account isn't linked to a support-panel account yet. "
            "Log into the panel → Profile → \"Link Discord Account\" to get a code, "
            "then run `/link code:<code>` here."
        )
    if not agent.is_active:
        return None, "Your linked support-panel account has been deactivated."
    if required_permission and not _agent_has_permission(agent, required_permission):
        return None, "Your account doesn't have permission to do that."
    return agent, ""


def _visitor_ban(visitor_id: str) -> BlacklistedIP | None:
    return BlacklistedIP.get_or_none(BlacklistedIP.ip == visitor_id, BlacklistedIP.kind == "visitor")


async def _handle_link_command(payload: dict) -> dict:
    uid, _, _, _ = _member_identity(payload)
    code = (_slash_options(payload.get("data") or {}).get("code") or "").strip()
    if not code:
        return _ephemeral("Missing code.")
    agent = discord_link.consume_link_code(code)
    if agent is None:
        return _ephemeral(
            "That code is invalid or has expired (codes last 10 minutes). "
            "Generate a new one from your profile page.")
    other = Agent.get_or_none(Agent.discord_user_id == uid)
    if other is not None and other.id != agent.id:
        return _ephemeral("This Discord account is already linked to a different support-panel account.")
    Agent.update(discord_user_id=uid).where(Agent.id == agent.id).execute()
    from ..admin._base import _audit  # local import: avoids a package-init cycle with routes.admin
    _audit(agent.display_name or agent.username, "discord_link", "agent", agent.id, uid)
    return _ephemeral(f"✅ Linked! This Discord account is now connected to **{agent.display_name or agent.username}**.")


async def _handle_blacklist_add(payload: dict, sub: dict) -> dict:
    agent, err = _authorized_agent(payload, required_permission="manage_blacklist")
    if agent is None:
        return _ephemeral(f"🚫 {err}")
    opts = {o.get("name", ""): o.get("value") for o in (sub.get("options") or [])}
    target_id = str(opts.get("user") or "")
    if not target_id:
        return _ephemeral("Missing user.")
    reason = (opts.get("reason") or "").strip()[:256]
    visitor_id = f"discord:{target_id}"
    label = _resolved_user_label(payload, target_id)

    if BlacklistedIP.get_or_none(BlacklistedIP.ip == visitor_id):
        return _ephemeral(f"{label} is already blocked.")
    b = BlacklistedIP.create(ip=visitor_id, kind="visitor", reason=reason, blocked_by=agent)
    from ..admin._base import _audit  # local import: avoids a package-init cycle with routes.admin
    _audit(agent.display_name or agent.username, "blacklist_add", "visitor", b.id, visitor_id)

    # If they have an open ticket right now, close it and leave a note —
    # otherwise the channel would keep sitting open with no way to reply.
    conv = (Conversation.select()
            .where(Conversation.visitor_id == visitor_id, Conversation.status != "closed",
                   Conversation.discord_channel_id != "")
            .first())
    if conv:
        Conversation.update(status="closed", closed_at=utcnow()).where(Conversation.id == conv.id).execute()
        discord_transcripts.archive_transcript(Conversation.get_by_id(conv.id))
        await discord_channel.post_channel_message(conv.discord_channel_id, {
            "content": "🚫 This ticket has been closed — the user has been blocked from the support system."
                       + (f" Reason: {reason}" if reason else ""),
        })
    return _ephemeral(f"🚫 Blocked {label} from opening support tickets." + (f" Reason: {reason}" if reason else ""))


async def _handle_blacklist_remove(payload: dict, sub: dict) -> dict:
    agent, err = _authorized_agent(payload, required_permission="manage_blacklist")
    if agent is None:
        return _ephemeral(f"🚫 {err}")
    opts = {o.get("name", ""): o.get("value") for o in (sub.get("options") or [])}
    target_id = str(opts.get("user") or "")
    if not target_id:
        return _ephemeral("Missing user.")
    visitor_id = f"discord:{target_id}"
    label = _resolved_user_label(payload, target_id)

    row = BlacklistedIP.get_or_none(BlacklistedIP.ip == visitor_id, BlacklistedIP.kind == "visitor")
    if row is None:
        return _ephemeral(f"{label} isn't currently blocked.")
    BlacklistedIP.delete().where(BlacklistedIP.id == row.id).execute()
    from ..admin._base import _audit  # local import: avoids a package-init cycle with routes.admin
    _audit(agent.display_name or agent.username, "blacklist_remove", "visitor", row.id, visitor_id)
    return _ephemeral(f"✅ Unblocked {label}.")


async def _handle_blacklist_list(payload: dict) -> dict:
    agent, err = _authorized_agent(payload, required_permission="manage_blacklist")
    if agent is None:
        return _ephemeral(f"🚫 {err}")
    rows = (BlacklistedIP.select()
            .where(BlacklistedIP.kind == "visitor", BlacklistedIP.ip.startswith("discord:"))
            .order_by(BlacklistedIP.created_at.desc())
            .limit(15))
    lines = []
    for r in rows:
        target_id = r.ip.split(":", 1)[-1]
        when = r.created_at.strftime("%Y-%m-%d")
        lines.append(f"<@{target_id}> — {r.reason or 'no reason given'} (blocked {when})")
    if not lines:
        return _ephemeral("No Discord users are currently blocked.")
    return _ephemeral("**Blocked Discord users** (most recent 15):\n" + "\n".join(lines))


async def _handle_whoami(payload: dict) -> dict:
    uid, _, _, _ = _member_identity(payload)
    agent = Agent.get_or_none(Agent.discord_user_id == uid)
    if agent is None:
        return _ephemeral(
            "This Discord account isn't linked to a support-panel account. "
            "Log into the panel → Profile → \"Link Discord Account\" to get a code, "
            "then run `/link code:<code>` here.")
    if agent.role == "admin":
        perms_line = "admin (all permissions)"
    else:
        perms = json.loads(agent.permissions or "[]")
        perms_line = ", ".join(perms) if perms else "no extra permissions"
    status = "active" if agent.is_active else "⚠️ deactivated"
    return _ephemeral(
        f"Linked to **{agent.display_name or agent.username}** (@{agent.username}) — {status}.\n"
        f"Permissions: {perms_line}")


def _interaction_channel_id(payload: dict) -> str:
    return str(payload.get("channel_id") or (payload.get("channel") or {}).get("id") or "")


def _ticket_conversation_for_channel(payload: dict) -> Conversation | None:
    channel_id = _interaction_channel_id(payload)
    if not channel_id:
        return None
    return Conversation.get_or_none(Conversation.discord_channel_id == channel_id)


async def _handle_ticket_close(payload: dict) -> dict:
    agent, err = _authorized_agent(payload)
    if agent is None:
        return _ephemeral(f"🚫 {err}")
    conv = _ticket_conversation_for_channel(payload)
    if conv is None:
        return _ephemeral("This channel isn't a support ticket.")
    if conv.status == "closed":
        return _ephemeral("This ticket is already closed.")

    Conversation.update(status="closed", closed_at=utcnow(), updated_at=utcnow()).where(
        Conversation.id == conv.id).execute()
    from ..admin._base import _audit  # local import: avoids a package-init cycle with routes.admin
    _audit(agent.display_name or agent.username, "close", "conversation", conv.id, "via /ticket-close")
    discord_transcripts.archive_transcript(Conversation.get_by_id(conv.id))

    await manager.broadcast_to_agents({"type": "conversation_closed", "conversation_id": conv.id})
    closer = agent.display_name or agent.username
    await discord_channel.post_channel_message(conv.discord_channel_id, {"content": f"✅ Ticket closed by {closer}."})
    return _ephemeral("Ticket closed.")


async def _handle_ticket_assign(payload: dict, data: dict) -> dict:
    agent, err = _authorized_agent(payload)
    if agent is None:
        return _ephemeral(f"🚫 {err}")
    conv = _ticket_conversation_for_channel(payload)
    if conv is None:
        return _ephemeral("This channel isn't a support ticket.")
    if conv.status == "closed":
        return _ephemeral("This ticket is closed — reopen it by messaging in the channel first.")

    username = (_slash_options(data).get("agent") or "").strip().lstrip("@")
    if username:
        target = Agent.get_or_none(Agent.username == username)
        if target is None:
            return _ephemeral(f"No agent found with username `{username}`.")
    else:
        target = agent

    Conversation.update(status="assigned", assigned_to=target, updated_at=utcnow()).where(
        Conversation.id == conv.id).execute()
    from ..admin._base import _audit  # local import: see the note on _handle_ticket_close
    _audit(agent.display_name or agent.username,
           "assign" if target.id == agent.id else "transfer",
           "conversation", conv.id, target.display_name or target.username)
    sys_msg = Message.create(
        conversation=conv, sender_type="system", sender_name="System",
        content=f"{target.display_name or target.username} was assigned to this ticket.")
    await manager.broadcast_to_agents({
        "type": "conversation_assigned", "conversation_id": conv.id,
        "agent": {"id": target.id, "username": target.username, "display_name": target.display_name},
        "message": _msg_dict(sys_msg),
    })
    await discord_channel.post_channel_message(conv.discord_channel_id, {
        "content": f"👤 Assigned to {target.display_name or target.username}.",
    })
    return _ephemeral(f"Assigned ticket to {target.display_name or target.username}.")


async def _edit_deferred(app_id: str, interaction_token: str, content: str) -> None:
    """Fill in the deferred ephemeral ACK once the slow work is done."""
    try:
        await discord_channel._discord_request(
            "PATCH", f"/webhooks/{app_id}/{interaction_token}/messages/@original",
            json_body={"content": content}, token="")
    except Exception as e:
        _log.warning("Discord: editing deferred interaction response failed: %s", e)


async def _create_ticket(payload: dict) -> None:
    """Runs as a background task after the deferred ACK. Wraps the real work
    so ANY failure still resolves the member's ephemeral 'thinking…' spinner
    (instead of hanging it forever) and never leaks an unretrieved-task
    exception onto the event loop."""
    try:
        await _create_ticket_inner(payload)
    except Exception as e:
        _log.warning("Discord ticket creation failed: %s", e)
        try:
            await _edit_deferred(
                discord_channel.application_id(), payload.get("token") or "",
                "Sorry — something went wrong opening your ticket. Please try again or contact a moderator.")
        except Exception:
            pass


async def _create_ticket_inner(payload: dict) -> None:
    """The slow half of a modal submit: private channel + webhook + Contact +
    Conversation + welcome message, then edit the ephemeral response with the
    result."""
    app_id = discord_channel.application_id()
    token = payload.get("token") or ""
    uid, fallback_name, avatar_url, role_ids = _member_identity(payload)
    values = _modal_values(payload.get("data") or {})
    name = (values.get("name") or fallback_name)[:100]
    email = values.get("email", "")[:254]
    issue = values.get("issue", "")

    visitor_id = f"discord:{uid}"

    # Defense in depth: the button-click handler already checks this before
    # opening the modal, but a member could still race a /blacklist add
    # between clicking the button and submitting the form.
    ban = _visitor_ban(visitor_id)
    if ban:
        await _edit_deferred(app_id, token,
                             "Sorry — you're not able to open a ticket." + (f" Reason: {ban.reason}" if ban.reason else ""))
        return

    # One open ticket per member: a second open channel would make the
    # visitor_id → conversation lookup ambiguous for both the Gateway
    # ingest and outbound replies. The check-then-create below is not
    # atomic on its own — two modal submits arriving close together (a
    # double-click, or a resubmitted interaction) could both pass the
    # "existing" check before either had created its Conversation row,
    # producing two ticket channels/webhooks for one member. A per-visitor
    # lock (the same one the website WS path uses for its own
    # conversation-creation race) serializes the whole check-through-create
    # sequence — including the Discord REST calls — so a second racing
    # submit blocks until the first either commits its Conversation row
    # (and the second then sees "existing" and bails cleanly) or fails
    # (and the second gets a clean shot at creating one).
    async with _get_visitor_conv_lock(visitor_id):
        existing = (Conversation.select()
                    .where(Conversation.visitor_id == visitor_id,
                           Conversation.status != "closed",
                           Conversation.discord_channel_id != "")
                    .first())
        if existing:
            await _edit_deferred(app_id, token,
                                 f"You already have an open ticket: <#{existing.discord_channel_id}>")
            return

        channel = await discord_channel.create_ticket_channel(
            name=f"ticket-{name}".lower().replace(" ", "-"),
            user_id=uid,
            topic=f"Support ticket for {name}",
        )
        if channel is None:
            await _edit_deferred(app_id, token,
                                 "Sorry — the ticket channel couldn't be created. Please try again or contact a moderator.")
            return
        channel_id = str(channel["id"])

        webhook = await discord_channel.create_channel_webhook(channel_id, "Support")
        if webhook is None:
            await _edit_deferred(app_id, token,
                                 "Sorry — ticket setup failed (webhook). Please contact a moderator.")
            return

        # Contact per the existing identity policy: the signed interaction
        # authenticates the Discord user id (like Telegram's chat_id), so the
        # SAME member always resolves to the same Contact. The typed name/email
        # are display metadata — fill blanks only, never a merge key.
        contact = contacts.get_or_create_for_visitor(visitor_id, channel="discord", name=name, email=email)
        updates = {}
        if name and not contact.name:
            updates["name"] = name
        if email and not contact.email:
            updates["email"] = email
        if avatar_url:
            updates["avatar_url"] = avatar_url
        if role_ids:
            role_names = await discord_channel.get_guild_roles()
            resolved = [role_names.get(r) for r in role_ids]
            updates["discord_roles_json"] = json.dumps([r for r in resolved if r])
        if updates:
            Contact.update(**updates, updated_at=utcnow()).where(Contact.id == contact.id).execute()

        conv = Conversation.create(
            visitor_id=visitor_id,
            visitor_name=name,
            visitor_email=email,
            status="open",
            site_name="Discord",
            channel="discord",
            contact=contact,
            discord_channel_id=channel_id,
            discord_webhook_id=str(webhook["id"]),
            discord_webhook_token=webhook.get("token", ""),
        )
    if issue:
        m = Message.create(conversation=conv, sender_type="visitor", sender_id=visitor_id,
                           sender_name=name, content=issue)

    # Mirror the funnel's new-conversation fanout so the panel lights up live.
    await manager.broadcast_to_agents({"type": "new_conversation", "conversation": _conv_dict(conv)})
    asyncio.get_running_loop().create_task(fire_event("new_conversation", {"conversation": _conv_dict(conv)}))
    if issue:
        payload_msg = {"type": "message", "conversation_id": conv.id, "message": _msg_dict(m)}
        await manager.broadcast_to_agents_not_watching(conv.id, {**payload_msg, "visitor_name": name})

    welcome = discord_channel.panel_config()["welcome_message"].replace("{user}", f"<@{uid}>")
    await discord_channel.post_channel_message(channel_id, {
        "content": welcome,
        "allowed_mentions": {"users": [uid]},
    })
    await _edit_deferred(app_id, token, f"Your ticket is ready: <#{channel_id}>")


@router.post("/api/discord/interactions")
async def discord_interactions(request: Request):
    raw_body = await request.body()
    if not discord_channel.verify_interaction_signature(request.headers, raw_body):
        # 401 is what Discord's endpoint-verification probe expects for a
        # bad signature — anything softer fails the save in their portal.
        raise HTTPException(401, "invalid request signature")

    try:
        payload = json.loads(raw_body)
    except Exception:
        raise HTTPException(400, "invalid payload")

    itype = payload.get("type")
    if itype == _T_PING:
        return {"type": _R_PONG}

    if not discord_channel.is_enabled():
        return {"type": _R_MESSAGE,
                "data": {"content": "The support integration is currently disabled.", "flags": _EPHEMERAL}}

    data = payload.get("data") or {}

    if itype == _T_APPLICATION_COMMAND:
        name = data.get("name")
        if name == "link":
            return await _handle_link_command(payload)
        if name == "whoami":
            return await _handle_whoami(payload)
        if name == "ticket-close":
            return await _handle_ticket_close(payload)
        if name == "ticket-assign":
            return await _handle_ticket_assign(payload, data)
        if name == "blacklist":
            sub = (data.get("options") or [{}])[0]
            sub_name = sub.get("name")
            if sub_name == "add":
                return await _handle_blacklist_add(payload, sub)
            if sub_name == "remove":
                return await _handle_blacklist_remove(payload, sub)
            if sub_name == "list":
                return await _handle_blacklist_list(payload)
        return _ephemeral("Unknown command.")

    if itype == _T_COMPONENT and data.get("custom_id") == BUTTON_ID:
        uid, _, _, _ = _member_identity(payload)
        ban = _visitor_ban(f"discord:{uid}")
        if ban:
            return _ephemeral("Sorry — you're not able to open a ticket." + (f" Reason: {ban.reason}" if ban.reason else ""))
        return _ticket_modal()

    if itype == _T_MODAL_SUBMIT and data.get("custom_id") == MODAL_ID:
        # ACK within Discord's 3s deadline, then do the real work.
        asyncio.get_running_loop().create_task(_create_ticket(payload))
        return {"type": _R_DEFER_EPHEMERAL, "data": {"flags": _EPHEMERAL}}

    # Unknown component/modal — acknowledge quietly rather than erroring.
    return {"type": _R_MESSAGE, "data": {"content": "Unsupported interaction.", "flags": _EPHEMERAL}}
