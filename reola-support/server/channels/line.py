"""LINE Messaging API client + settings for the LINE live-chat channel.

Unlike the Meta-family channels (WhatsApp/Messenger/Instagram), LINE has no
GET subscription handshake — webhook verification happens purely on
delivery, via an X-Line-Signature header that's a base64-encoded HMAC-SHA256
digest of the raw body (not hex, not "sha256="-prefixed — a different
encoding from Meta's X-Hub-Signature-256, hence its own verify function
rather than reuse of channels/_meta.py).

Credentials (channel access token, channel secret) are customer-owned,
exactly like every other channel: the admin pastes their own LINE Official
Account's values via the settings tab. We never provision or manage a LINE
channel on the customer's behalf.
"""
from __future__ import annotations
import base64
import hashlib
import hmac
import logging
import httpx
from .base import ChannelAdapter, InboundMessage
from ..database import Setting
from ..clock import utcnow
from ..crypto import encrypt, decrypt

_log = logging.getLogger("reola_support")

_API_BASE = "https://api.line.me/v2/bot"

_KEY_TOKEN = "line_channel_access_token"
_KEY_SECRET = "line_channel_secret"
_KEY_ENABLED = "line_channel_enabled"


def _get(key: str, default: str = "") -> str:
    row = Setting.get_or_none(Setting.key == key)
    return row.value if row and row.value else default


def _set(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def is_enabled() -> bool:
    return _get(_KEY_ENABLED) == "true" and bool(access_token())


def access_token() -> str:
    return decrypt(_get(_KEY_TOKEN))


def channel_secret() -> str:
    return decrypt(_get(_KEY_SECRET))


def save_settings(access_token_: str, channel_secret_: str, enabled: bool) -> None:
    _set(_KEY_TOKEN, encrypt(access_token_.strip()))
    _set(_KEY_SECRET, encrypt(channel_secret_.strip()))
    _set(_KEY_ENABLED, "true" if enabled else "false")


def verify_signature(headers, raw_body: bytes, secret: str) -> bool:
    if not secret:
        return False
    signature = headers.get("x-line-signature", "")
    if not signature:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(signature, expected)


async def _send(token: str, user_id: str, text: str) -> dict:
    url = f"{_API_BASE}/message/push"
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"to": user_id, "messages": [{"type": "text", "text": text}]}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=payload, headers=headers)
        return {} if resp.status_code == 200 else (resp.json() if resp.content else {"error": resp.status_code})


async def get_bot_info(test_token: str) -> dict:
    """Live validation call for the admin setup flow — mirrors
    whatsapp.get_phone_number()'s role of rejecting a bad credential before
    it's saved."""
    url = f"{_API_BASE}/info"
    headers = {"Authorization": f"Bearer {test_token}"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code != 200:
                return {"error": {"message": f"LINE rejected the token (HTTP {resp.status_code})"}}
            return resp.json()
    except Exception as e:
        _log.warning("LINE bot-info lookup failed: %s", e)
        return {"error": {"message": str(e)}}


async def send_message(to: str, text: str) -> bool:
    if not is_enabled():
        return False
    try:
        result = await _send(access_token(), to, text)
        return "error" not in result
    except Exception as e:
        _log.warning("LINE sendMessage failed: %s", e)
        return False


class LineAdapter(ChannelAdapter):
    channel_key = "line"
    display_name = "LINE"

    def is_enabled(self) -> bool:
        return is_enabled()

    async def verify_webhook_get(self, query_params: dict) -> str | None:
        return None  # LINE has no GET subscription handshake.

    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        return verify_signature(headers, raw_body, channel_secret())

    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        out: list[InboundMessage] = []
        for ev in payload.get("events") or []:
            if ev.get("type") != "message":
                continue  # follow/unfollow/postback/etc. — no-op
            source = ev.get("source") or {}
            if source.get("type") != "user":
                continue  # group/room messages have no 1:1 visitor identity
            user_id = source.get("userId")
            if not user_id:
                continue
            message = ev.get("message") or {}
            if message.get("type") == "text":
                text = (message.get("text") or "").strip()
            else:
                text = f"[{message.get('type', 'unsupported')}]"
            if not text:
                continue
            out.append(InboundMessage(
                external_id=str(user_id), text=text,
                visitor_name="LINE user",
                message_id=str(message.get("id", "")),
            ))
        return out

    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        return await send_message(external_id, text)
