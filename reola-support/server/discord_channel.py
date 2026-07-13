"""Discord ticket-bridge engine: REST client, Interactions signature
verification, and the Gateway client for the Discord messaging channel.

Unlike every other channel (pure webhook-in/REST-out), reading what members
type in their ticket channels requires a persistent Gateway WebSocket —
Discord does not deliver raw message content over webhooks. That client
lives here (run_gateway_once) and is driven by background_tasks._discord_
gateway_loop under a Redis leader lock so exactly one worker holds the
connection. Inbound chat messages bypass the generic channel webhook route
entirely: the Gateway handler calls routes.chat.channels._process_inbound_
message directly, the same funnel every other channel's webhook uses.

The ticket-creation flow (panel button → modal → private channel) arrives
on a separate signed HTTPS endpoint (routes/chat/discord_interactions.py)
using Discord's own Ed25519 scheme — see verify_interaction_signature.

Setup footgun, surfaced in the admin UI too: even a perfectly correct
Gateway client silently receives content: "" for every message unless the
bot owner enabled the privileged "Message Content Intent" in the Discord
Developer Portal. verify_bot_token() CANNOT detect that (Discord accepts
IDENTIFY regardless); instead we count consecutive empty MESSAGE_CREATEs
and surface content_intent_suspected_missing on the status endpoint.
"""
from __future__ import annotations
import asyncio
import base64
import json
import logging
import time

import httpx

from .database import Setting
from .clock import utcnow
from .crypto import encrypt, decrypt

_log = logging.getLogger("reola_support")

_API_BASE = "https://discord.com/api/v10"
_GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"

# GUILDS is required for a healthy READY; GUILD_MESSAGES + MESSAGE_CONTENT
# are what actually deliver ticket-channel text. MESSAGE_CONTENT is the
# privileged one (see module docstring).
_INTENT_GUILDS = 1 << 0
_INTENT_GUILD_MESSAGES = 1 << 9
_INTENT_MESSAGE_CONTENT = 1 << 15
INTENTS = _INTENT_GUILDS | _INTENT_GUILD_MESSAGES | _INTENT_MESSAGE_CONTENT

_KEY_TOKEN = "discord_bot_token"
_KEY_APP_ID = "discord_application_id"
_KEY_PUBLIC_KEY = "discord_public_key"
_KEY_GUILD_ID = "discord_guild_id"
_KEY_ENABLED = "discord_channel_enabled"
_KEY_PANEL_CHANNEL = "discord_panel_channel_id"
_KEY_TICKET_CATEGORY = "discord_ticket_category_id"
_KEY_PANEL_TITLE = "discord_panel_title"
_KEY_PANEL_BODY = "discord_panel_body"
_KEY_BUTTON_LABEL = "discord_panel_button_label"
_KEY_WELCOME = "discord_welcome_message"
_KEY_PANEL_MESSAGE_ID = "discord_panel_message_id"

# Component custom_ids for the ticket panel button / modal — shared between
# routes/admin/discord.py (which publishes the panel) and routes/chat/
# discord_interactions.py (which handles clicks on it). Defined here rather
# than in either routes module: those two modules already depend on each
# other in the opposite direction (admin/discord.py needs the interactions
# handler's constants; discord_interactions.py needs admin/_base._audit),
# so putting shared constants in either one would create an import cycle.
BUTTON_ID = "reola_open_ticket"
MODAL_ID = "reola_ticket_modal"

# Live connection state for GET /discord/status. Written only by the
# gateway loop / handlers below; read by the admin route.
STATUS = {
    "connected": False,
    "last_error": "",
    "last_ready_at": None,
    "content_intent_suspected_missing": False,
}

_EMPTY_CONTENT_THRESHOLD = 5
_empty_content_streak = 0


def _get(key: str, default: str = "") -> str:
    row = Setting.get_or_none(Setting.key == key)
    return row.value if row and row.value else default


def _set(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def bot_token() -> str:
    return decrypt(_get(_KEY_TOKEN))


def application_id() -> str:
    return _get(_KEY_APP_ID)


def public_key() -> str:
    return _get(_KEY_PUBLIC_KEY)


def guild_id() -> str:
    return _get(_KEY_GUILD_ID)


def is_enabled() -> bool:
    return _get(_KEY_ENABLED) == "true" and bool(bot_token()) and bool(guild_id())


def panel_config() -> dict:
    return {
        "panel_channel_id": _get(_KEY_PANEL_CHANNEL),
        "ticket_category_id": _get(_KEY_TICKET_CATEGORY),
        "panel_title": _get(_KEY_PANEL_TITLE, "Support"),
        "panel_body": _get(_KEY_PANEL_BODY, "Need help? Open a private ticket and our team will be right with you."),
        "button_label": _get(_KEY_BUTTON_LABEL, "🎫 Open a ticket"),
        "welcome_message": _get(_KEY_WELCOME, "Hi {user}! An agent will be with you shortly — describe your issue here."),
        "panel_message_id": _get(_KEY_PANEL_MESSAGE_ID),
    }


def save_settings(*, token: str, app_id: str, pub_key: str, gid: str, enabled: bool) -> None:
    if token.strip():
        _set(_KEY_TOKEN, encrypt(token.strip()))
    _set(_KEY_APP_ID, app_id.strip())
    _set(_KEY_PUBLIC_KEY, pub_key.strip())
    _set(_KEY_GUILD_ID, gid.strip())
    _set(_KEY_ENABLED, "true" if enabled else "false")


def save_panel_config(*, panel_channel_id: str, ticket_category_id: str,
                      panel_title: str, panel_body: str, button_label: str,
                      welcome_message: str) -> None:
    _set(_KEY_PANEL_CHANNEL, panel_channel_id.strip())
    _set(_KEY_TICKET_CATEGORY, ticket_category_id.strip())
    _set(_KEY_PANEL_TITLE, panel_title.strip())
    _set(_KEY_PANEL_BODY, panel_body.strip())
    _set(_KEY_BUTTON_LABEL, button_label.strip())
    _set(_KEY_WELCOME, welcome_message.strip())


# ── REST client ──────────────────────────────────────────────────────────────

async def _discord_request(method: str, path: str, *, json_body: dict | None = None,
                           token: str | None = None) -> httpx.Response:
    """One Discord REST call with a bounded 429 retry (sleep Retry-After,
    up to 3 attempts). Proportionate to a single-guild helpdesk's traffic —
    deliberately not a persistent send queue."""
    tok = token if token is not None else bot_token()
    headers = {"Authorization": f"Bot {tok}"} if tok else {}
    url = f"{_API_BASE}{path}"
    async with httpx.AsyncClient(timeout=15) as client:
        for attempt in range(3):
            resp = await client.request(method, url, json=json_body, headers=headers)
            if resp.status_code != 429:
                return resp
            try:
                retry_after = float(resp.json().get("retry_after", 1))
            except Exception:
                retry_after = float(resp.headers.get("Retry-After", "1") or 1)
            await asyncio.sleep(min(retry_after, 10))
        return resp


async def verify_bot_token(token: str) -> dict:
    """Bot identity — the admin panel's on-save validation, mirroring
    Telegram's getMe. NOTE: a valid token here proves nothing about the
    Message Content intent (see module docstring)."""
    try:
        resp = await _discord_request("GET", "/users/@me", token=token)
        if resp.status_code == 200:
            return {"ok": True, "bot": resp.json()}
        return {"ok": False, "description": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    except Exception as e:
        _log.warning("Discord verify_bot_token failed: %s", e)
        return {"ok": False, "description": str(e)}


# ── Slash commands ───────────────────────────────────────────────────────────
# Guild-scoped (not global): registered against this one server, so changes
# take effect immediately instead of Discord's ~1hr global-command propagation
# delay — appropriate since this bot only ever serves a single guild.
SLASH_COMMANDS = [
    {
        "name": "link",
        "description": "Link your Discord account to your support-panel agent account",
        "options": [
            {"type": 3, "name": "code", "description": "The code shown on your profile page", "required": True},
        ],
    },
    {
        "name": "whoami",
        "description": "Show which support-panel account your Discord account is linked to",
        "options": [],
    },
    {
        "name": "ticket-close",
        "description": "Close this support ticket (run inside a ticket channel)",
        "options": [],
    },
    {
        "name": "ticket-assign",
        "description": "Assign this ticket to yourself or another agent (run inside a ticket channel)",
        "options": [
            {"type": 3, "name": "agent",
             "description": "Panel username to assign to (leave blank to assign to yourself)",
             "required": False},
        ],
    },
    {
        "name": "blacklist",
        "description": "Manage the support blacklist",
        "options": [
            {
                "type": 1, "name": "add",
                "description": "Block a Discord user from opening support tickets",
                "options": [
                    {"type": 6, "name": "user", "description": "The user to block", "required": True},
                    {"type": 3, "name": "reason", "description": "Why they're being blocked", "required": False},
                ],
            },
            {
                "type": 1, "name": "remove",
                "description": "Unblock a previously blocked Discord user",
                "options": [
                    {"type": 6, "name": "user", "description": "The user to unblock", "required": True},
                ],
            },
            {
                "type": 1, "name": "list",
                "description": "Show the most recently blocked Discord users",
                "options": [],
            },
        ],
    },
]


async def register_slash_commands() -> dict:
    """Bulk-overwrites this guild's command set with SLASH_COMMANDS. Safe to
    call repeatedly — Discord replaces the whole set idempotently, it
    doesn't append duplicates."""
    app_id = application_id()
    gid = guild_id()
    if not app_id or not gid:
        return {"ok": False, "description": "Application ID and server ID are required first"}
    try:
        resp = await _discord_request("PUT", f"/applications/{app_id}/guilds/{gid}/commands",
                                      json_body=SLASH_COMMANDS)
    except Exception as e:
        _log.warning("Discord register_slash_commands failed: %s", e)
        return {"ok": False, "description": str(e)}
    if resp.status_code == 200:
        return {"ok": True, "commands": [c["name"] for c in resp.json()]}
    return {"ok": False, "description": f"HTTP {resp.status_code}: {resp.text[:300]}"}


# Permission bit constants (only the ones we set on ticket channels).
_PERM_VIEW_CHANNEL = 1 << 10
_PERM_SEND_MESSAGES = 1 << 11
_PERM_READ_HISTORY = 1 << 16


async def create_ticket_channel(*, name: str, user_id: str, topic: str = "") -> dict | None:
    """Create the private per-ticket text channel: hidden from @everyone,
    visible+writable for the ticket opener (the bot is implicitly allowed
    as channel creator via its own guild permissions)."""
    gid = guild_id()
    payload = {
        "name": name[:100],
        "type": 0,  # guild text channel
        "topic": topic[:1024],
        "permission_overwrites": [
            {"id": gid, "type": 0, "deny": str(_PERM_VIEW_CHANNEL)},  # @everyone role id == guild id
            {"id": user_id, "type": 1,
             "allow": str(_PERM_VIEW_CHANNEL | _PERM_SEND_MESSAGES | _PERM_READ_HISTORY)},
        ],
    }
    category = panel_config()["ticket_category_id"]
    if category:
        payload["parent_id"] = category
    resp = await _discord_request("POST", f"/guilds/{gid}/channels", json_body=payload)
    if resp.status_code in (200, 201):
        return resp.json()
    _log.warning("Discord create_ticket_channel failed: HTTP %s %s", resp.status_code, resp.text[:300])
    return None


async def _brand_avatar_data_uri() -> str | None:
    """Best-effort: fetch the instance's configured brand icon and encode it
    as the data URI Discord's webhook-create expects. SSRF-guarded (the URL
    is admin-configured but this runs server-side), size-capped, and any
    failure just means the webhook has no avatar."""
    try:
        from . import settings_cache, ssrf_guard
        s = settings_cache.get_settings()
        url = (s.get("seo_favicon_url", "") or "").strip()
        if not url or not url.startswith("https://"):
            return None
        if not await ssrf_guard.url_is_safe(url):
            return None
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            resp = await client.get(url)
        if resp.status_code != 200 or len(resp.content) > 256 * 1024:
            return None
        ctype = resp.headers.get("content-type", "image/png").split(";")[0]
        if not ctype.startswith("image/"):
            return None
        return f"data:{ctype};base64,{base64.b64encode(resp.content).decode()}"
    except Exception:
        return None


async def create_channel_webhook(channel_id: str, name: str) -> dict | None:
    """One webhook per ticket channel. The avatar is set ONCE here (brand
    logo); the per-message `username` override in execute_webhook is what
    makes each reply show the actual agent's name."""
    payload: dict = {"name": name[:80]}
    avatar = await _brand_avatar_data_uri()
    if avatar:
        payload["avatar"] = avatar
    resp = await _discord_request("POST", f"/channels/{channel_id}/webhooks", json_body=payload)
    if resp.status_code in (200, 201):
        return resp.json()
    _log.warning("Discord create_channel_webhook failed: HTTP %s %s", resp.status_code, resp.text[:300])
    return None


async def execute_webhook(webhook_id: str, webhook_token: str, *, content: str, username: str) -> bool:
    """Post an agent reply into the ticket channel under the agent's display
    name. allowed_mentions is emptied so a reply body can never ping
    @everyone/roles — agent text is trusted for content, not for mentions."""
    body = {
        "content": content[:2000],
        "username": (username or "Support")[:80],
        "allowed_mentions": {"parse": []},
    }
    try:
        resp = await _discord_request(
            "POST", f"/webhooks/{webhook_id}/{webhook_token}", json_body=body, token="")
        return resp.status_code in (200, 204)
    except Exception as e:
        _log.warning("Discord execute_webhook failed: %s", e)
        return False


async def post_channel_message(channel_id: str, payload: dict) -> dict | None:
    resp = await _discord_request("POST", f"/channels/{channel_id}/messages", json_body=payload)
    if resp.status_code in (200, 201):
        return resp.json()
    _log.warning("Discord post_channel_message failed: HTTP %s %s", resp.status_code, resp.text[:300])
    return None


async def delete_channel_message(channel_id: str, message_id: str) -> None:
    try:
        await _discord_request("DELETE", f"/channels/{channel_id}/messages/{message_id}")
    except Exception:
        pass


_roles_cache: tuple[float, dict[str, str]] | None = None
_ROLES_TTL = 300


async def get_guild_roles() -> dict[str, str]:
    """{role_id: role_name} for the configured guild, cached ~5 min. Role
    ids arrive free on every interaction payload; this resolves them to
    names for display without needing the privileged Members intent."""
    global _roles_cache
    now = time.monotonic()
    if _roles_cache and now - _roles_cache[0] < _ROLES_TTL:
        return _roles_cache[1]
    try:
        resp = await _discord_request("GET", f"/guilds/{guild_id()}/roles")
        if resp.status_code == 200:
            mapping = {r["id"]: r["name"] for r in resp.json()}
            _roles_cache = (now, mapping)
            return mapping
    except Exception as e:
        _log.debug("Discord get_guild_roles failed: %s", e)
    return _roles_cache[1] if _roles_cache else {}


def invalidate_roles_cache() -> None:
    global _roles_cache
    _roles_cache = None


# ── Interactions endpoint signature (Ed25519) ────────────────────────────────

def verify_interaction_signature(headers, raw_body: bytes) -> bool:
    """Discord signs every Interactions request with the app's Ed25519 key
    over timestamp+body. Anything unsigned/mis-signed must be rejected with
    401 — Discord actively probes this when you save the endpoint URL."""
    sig = headers.get("X-Signature-Ed25519", "")
    ts = headers.get("X-Signature-Timestamp", "")
    key_hex = public_key()
    if not sig or not ts or not key_hex:
        return False
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(key_hex))
        key.verify(bytes.fromhex(sig), ts.encode() + raw_body)
        return True
    except Exception:
        return False


# ── Gateway client ───────────────────────────────────────────────────────────

def _note_message_content(content: str, has_attachments: bool) -> None:
    """Track the consecutive-empty-content streak that betrays a disabled
    Message Content intent (decision 8 in the design plan)."""
    global _empty_content_streak
    if content or has_attachments:
        _empty_content_streak = 0
        STATUS["content_intent_suspected_missing"] = False
        return
    _empty_content_streak += 1
    if _empty_content_streak >= _EMPTY_CONTENT_THRESHOLD:
        if not STATUS["content_intent_suspected_missing"]:
            _log.warning(
                "Discord: %d consecutive MESSAGE_CREATE events with empty content — "
                "the Message Content Intent is probably disabled in the Discord "
                "Developer Portal (Bot page). Ticket messages will arrive blank "
                "until it is enabled.", _empty_content_streak)
        STATUS["content_intent_suspected_missing"] = True


async def _handle_message_create(data: dict) -> None:
    """One MESSAGE_CREATE dispatch → the shared inbound funnel. Only
    messages inside channels we created tickets for are ingested."""
    author = data.get("author") or {}
    # Our own webhook posts (agent replies) and any bot chatter would
    # otherwise echo straight back into the conversation.
    if author.get("bot") or data.get("webhook_id"):
        return
    content = data.get("content") or ""
    attachments = data.get("attachments") or []
    _note_message_content(content, bool(attachments))

    from .database import Conversation, BlacklistedIP
    channel_id = str(data.get("channel_id") or "")
    conv = Conversation.get_or_none(Conversation.discord_channel_id == channel_id)
    if conv is None:
        return  # not a ticket channel — plain guild chatter
    if BlacklistedIP.get_or_none(BlacklistedIP.ip == conv.visitor_id, BlacklistedIP.kind == "visitor"):
        return  # blocked via /blacklist — drop silently, ticket stays as-is
    if not content and not attachments:
        return
    if conv.status == "closed":
        # Member typed into an old ticket — reopen rather than orphan it.
        Conversation.update(status="open", closed_at=None).where(Conversation.id == conv.id).execute()

    from . import ratelimit
    msg_id = str(data.get("id") or "")
    if msg_id and not ratelimit.allow(f"discord-msg:{msg_id}", max_count=1, window_seconds=86400):
        return

    from .channels.base import InboundMessage
    from .channels import registry as channel_registry
    from .routes.chat.channels import _process_inbound_message
    im = InboundMessage(
        external_id=str(author.get("id") or ""),
        text=content,
        visitor_name=(author.get("global_name") or author.get("username") or "")[:255],
        message_id=msg_id,
        file_url=(attachments[0].get("url", "") if attachments else "")[:1024],
        file_name=(attachments[0].get("filename", "") if attachments else "")[:256],
    )
    adapter = channel_registry.get("discord")
    if adapter is None or not im.external_id:
        return
    await _process_inbound_message("discord", adapter, im)


async def run_gateway_once(*, lock_refresh=None) -> None:
    """One full Gateway connection lifecycle: HELLO → IDENTIFY → ack-tracked
    heartbeats → dispatch, returning (or raising) when the connection ends.
    The caller (background_tasks._discord_gateway_loop) owns reconnect
    backoff and the leader lock; `lock_refresh` is an async callable
    awaited every ~20s and must return truthy — False means leadership was
    lost and we disconnect so the new holder can take over without
    duplicate ingestion.

    Built on the pinned `websockets` package's asyncio client — nothing in
    this coroutine blocks the event loop, so a slow Discord round-trip only
    delays this task's own next iteration, never Uvicorn request handling.
    """
    import websockets

    async with websockets.connect(_GATEWAY_URL, max_size=2 ** 22, open_timeout=15) as ws:
        hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        if hello.get("op") != 10:
            raise ConnectionError(f"expected HELLO, got op={hello.get('op')}")
        heartbeat_interval = float(hello["d"]["heartbeat_interval"]) / 1000.0

        await ws.send(json.dumps({
            "op": 2,
            "d": {
                "token": bot_token(),
                "intents": INTENTS,
                "properties": {"os": "linux", "browser": "reola-support", "device": "reola-support"},
            },
        }))

        loop = asyncio.get_running_loop()
        next_heartbeat = loop.time() + heartbeat_interval * 0.5
        next_lock_refresh = loop.time() + 20.0
        heartbeat_acked = True
        seq: int | None = None

        while True:
            now = loop.time()
            if lock_refresh is not None and now >= next_lock_refresh:
                if not await lock_refresh():
                    _log.info("Discord gateway: leader lock lost — disconnecting.")
                    return
                next_lock_refresh = now + 20.0
            if now >= next_heartbeat:
                if not heartbeat_acked:
                    # Two beats with no HEARTBEAT_ACK — Discord documents this
                    # as a dead/half-open connection we must drop proactively.
                    raise ConnectionError("heartbeat ack missed")
                await ws.send(json.dumps({"op": 1, "d": seq}))
                heartbeat_acked = False
                next_heartbeat = now + heartbeat_interval
                continue

            timeout = min(next_heartbeat - now, next_lock_refresh - now if lock_refresh else 3600)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(timeout, 0.1))
            except asyncio.TimeoutError:
                continue  # time for heartbeat/lock bookkeeping

            try:
                event = json.loads(raw)
            except Exception:
                continue
            op = event.get("op")
            if event.get("s") is not None:
                seq = event["s"]

            if op == 11:  # HEARTBEAT_ACK
                heartbeat_acked = True
            elif op == 1:  # server requests immediate heartbeat
                await ws.send(json.dumps({"op": 1, "d": seq}))
            elif op == 7:  # RECONNECT
                _log.info("Discord gateway: server requested reconnect.")
                return
            elif op == 9:  # INVALID SESSION
                _log.warning("Discord gateway: invalid session — re-identifying via reconnect.")
                return
            elif op == 0:  # DISPATCH
                t = event.get("t")
                if t == "READY":
                    STATUS["connected"] = True
                    STATUS["last_error"] = ""
                    STATUS["last_ready_at"] = utcnow().isoformat()
                    _log.info("Discord gateway connected (session ready).")
                elif t == "MESSAGE_CREATE":
                    try:
                        await _handle_message_create(event.get("d") or {})
                    except Exception as e:
                        _log.warning("Discord MESSAGE_CREATE handling failed: %s", e)
