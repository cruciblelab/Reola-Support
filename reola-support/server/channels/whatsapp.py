"""WhatsApp Cloud API client + settings for the WhatsApp messaging channel.

Self-contained, unlike telegram_channel.py, because there's no pre-existing
WhatsApp client in this codebase to delegate to — this one file holds both
the raw Graph API I/O and the ChannelAdapter facade.

Inbound messages arrive over an HTTPS webhook Meta calls (see routes/chat.py's
generic /api/channels/whatsapp/webhook route); all DB/broadcast orchestration
lives there — this module only talks to Meta's Graph API.

Credentials (access token, app secret, verify token) are customer-owned: the
admin pastes their own Meta App's values via the settings tab, exactly like
the Telegram channel's bot token. We never provision or manage a Meta App on
the customer's behalf.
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

_KEY_PHONE_ID = "whatsapp_phone_number_id"
_KEY_TOKEN = "whatsapp_access_token"
_KEY_APP_SECRET = "whatsapp_app_secret"
_KEY_VERIFY_TOKEN = "whatsapp_verify_token"
_KEY_ENABLED = "whatsapp_channel_enabled"


def _get(key: str, default: str = "") -> str:
    row = Setting.get_or_none(Setting.key == key)
    return row.value if row and row.value else default


def _set(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def is_enabled() -> bool:
    return _get(_KEY_ENABLED) == "true" and bool(phone_number_id()) and bool(access_token())


def phone_number_id() -> str:
    # Not a secret — a routing identifier visible in the Meta dashboard, so
    # it's stored plaintext like Telegram's public_base_url.
    return _get(_KEY_PHONE_ID)


def access_token() -> str:
    return decrypt(_get(_KEY_TOKEN))


def app_secret() -> str:
    return decrypt(_get(_KEY_APP_SECRET))


def verify_token() -> str:
    return decrypt(_get(_KEY_VERIFY_TOKEN))


def save_settings(phone_number_id_: str, access_token_: str, app_secret_: str,
                   verify_token_: str, enabled: bool) -> None:
    _set(_KEY_PHONE_ID, phone_number_id_.strip())
    _set(_KEY_TOKEN, encrypt(access_token_.strip()))
    _set(_KEY_APP_SECRET, encrypt(app_secret_.strip()))
    _set(_KEY_VERIFY_TOKEN, encrypt(verify_token_.strip()))
    _set(_KEY_ENABLED, "true" if enabled else "false")


async def _send(phone_id: str, token: str, to: str, text: str) -> dict:
    url = f"{_API_BASE}/{phone_id}/messages"
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text},
    }
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=payload, headers=headers)
        return resp.json()


async def get_phone_number(test_phone_id: str, test_token: str) -> dict:
    """Live validation call for the admin setup flow — mirrors
    telegram_channel.get_me()'s role of rejecting a bad credential before
    it's saved. Requires the token to have whatsapp_business_management
    permission on the customer's own Meta App."""
    url = f"{_API_BASE}/{test_phone_id}"
    headers = {"Authorization": f"Bearer {test_token}"}
    params = {"fields": "display_phone_number,verified_name"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url, headers=headers, params=params)
            return resp.json()
    except Exception as e:
        _log.warning("WhatsApp phone-number lookup failed: %s", e)
        return {"error": {"message": str(e)}}


async def send_message(to: str, text: str) -> bool:
    if not is_enabled():
        return False
    try:
        result = await _send(phone_number_id(), access_token(), to, text)
        return "messages" in result
    except Exception as e:
        _log.warning("WhatsApp sendMessage failed: %s", e)
        return False


class WhatsAppAdapter(ChannelAdapter):
    channel_key = "whatsapp"
    display_name = "WhatsApp"

    def is_enabled(self) -> bool:
        return is_enabled()

    async def verify_webhook_get(self, query_params: dict) -> str | None:
        return _meta.verify_handshake(query_params, verify_token())

    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        return _meta.verify_signature(headers, raw_body, app_secret())

    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        out: list[InboundMessage] = []
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                messages = value.get("messages")
                if not messages:
                    continue  # status-update ping (delivery/read receipt) — no-op
                names_by_wa_id = {
                    c.get("wa_id"): (c.get("profile") or {}).get("name", "")
                    for c in (value.get("contacts") or [])
                }
                for m in messages:
                    wa_id = m.get("from")
                    if not wa_id:
                        continue
                    if m.get("type") == "text":
                        text = (m.get("text") or {}).get("body", "").strip()
                    else:
                        # Media/location/interactive messages: surface a
                        # placeholder so the agent sees *something* arrived.
                        # Downloading/attaching the actual media is out of
                        # scope for this phase.
                        text = f"[{m.get('type', 'unsupported')}]"
                    if not text:
                        continue
                    out.append(InboundMessage(
                        external_id=wa_id, text=text,
                        visitor_name=names_by_wa_id.get(wa_id, "") or "WhatsApp user",
                        message_id=m.get("id", ""),
                    ))
        return out

    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        return await send_message(external_id, text)
