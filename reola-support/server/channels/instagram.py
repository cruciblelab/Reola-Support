"""Instagram messaging (Graph API) client + settings for the Instagram
live-chat channel.

Meta unified Instagram Direct messaging onto the same Graph API surface as
Messenger: sending still posts to /me/messages and inbound deliveries still
arrive as entry[].messaging[], but using an access token tied to the
Instagram professional account rather than a Facebook Page, and sender.id is
an IGSID (Instagram-Scoped ID) instead of a PSID. Kept as its own module
(not folded into messenger.py) because the credentials and admin settings
tab are independent — a customer may run one channel without the other.

Credentials (access token, app secret, verify token) are customer-owned,
exactly like WhatsApp/Messenger: the admin pastes their own Meta App +
Instagram account's values via the settings tab.
"""
from __future__ import annotations
import logging
import httpx
from . import _meta
from .base import ChannelAdapter, InboundMessage
from ..database import Setting
from ..clock import utcnow
from ..crypto import encrypt, decrypt

_log = logging.getLogger("reola_support")

_API_BASE = "https://graph.facebook.com/v20.0"

_KEY_TOKEN = "instagram_access_token"
_KEY_APP_SECRET = "instagram_app_secret"
_KEY_VERIFY_TOKEN = "instagram_verify_token"
_KEY_ENABLED = "instagram_channel_enabled"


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


def app_secret() -> str:
    return decrypt(_get(_KEY_APP_SECRET))


def verify_token() -> str:
    return decrypt(_get(_KEY_VERIFY_TOKEN))


def save_settings(access_token_: str, app_secret_: str, verify_token_: str, enabled: bool) -> None:
    _set(_KEY_TOKEN, encrypt(access_token_.strip()))
    _set(_KEY_APP_SECRET, encrypt(app_secret_.strip()))
    _set(_KEY_VERIFY_TOKEN, encrypt(verify_token_.strip()))
    _set(_KEY_ENABLED, "true" if enabled else "false")


async def _send(token: str, igsid: str, text: str) -> dict:
    url = f"{_API_BASE}/me/messages"
    params = {"access_token": token}
    payload = {"recipient": {"id": igsid}, "message": {"text": text}}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, params=params, json=payload)
        return resp.json()


async def get_account_info(test_token: str) -> dict:
    """Live validation call for the admin setup flow — mirrors
    whatsapp.get_phone_number()'s role of rejecting a bad credential before
    it's saved."""
    url = f"{_API_BASE}/me"
    params = {"fields": "name,username", "access_token": test_token}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url, params=params)
            return resp.json()
    except Exception as e:
        _log.warning("Instagram account lookup failed: %s", e)
        return {"error": {"message": str(e)}}


async def send_message(to: str, text: str) -> bool:
    if not is_enabled():
        return False
    try:
        result = await _send(access_token(), to, text)
        return "message_id" in result or "recipient_id" in result
    except Exception as e:
        _log.warning("Instagram sendMessage failed: %s", e)
        return False


class InstagramAdapter(ChannelAdapter):
    channel_key = "instagram"
    display_name = "Instagram"

    def is_enabled(self) -> bool:
        return is_enabled()

    async def verify_webhook_get(self, query_params: dict) -> str | None:
        return _meta.verify_handshake(query_params, verify_token())

    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        return _meta.verify_signature(headers, raw_body, app_secret())

    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        out: list[InboundMessage] = []
        for entry in payload.get("entry") or []:
            for ev in entry.get("messaging") or []:
                sender = ev.get("sender") or {}
                igsid = sender.get("id")
                if not igsid:
                    continue
                message = ev.get("message")
                if not isinstance(message, dict) or message.get("is_echo"):
                    continue
                text = (message.get("text") or "").strip()
                if not text:
                    if message.get("attachments"):
                        text = "[attachment]"
                    else:
                        continue
                out.append(InboundMessage(
                    external_id=str(igsid), text=text,
                    visitor_name="Instagram user",
                    message_id=str(message.get("mid", "")),
                ))
        return out

    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        return await send_message(external_id, text)
