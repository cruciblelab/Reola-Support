"""Telegram Bot API client + settings for the Telegram messaging channel.

This is the live-chat channel (a visitor texting the support bot on
Telegram becomes a normal Conversation an agent can reply to from the
admin panel), not to be confused with WebhookConfig's "telegram" type in
webhook_sender.py, which only sends one-way admin notifications.

Inbound messages arrive over an HTTPS webhook Telegram calls; there's no
persistent connection to a Telegram visitor the way there is for the
website widget's WebSocket, so all DB/broadcast orchestration for inbound
updates lives in routes/chat.py (which already owns that pattern for the
website channel) and calls into this module only for pure Bot API I/O.
"""
from __future__ import annotations
import logging
import secrets
import httpx
from .database import Setting
from .clock import utcnow
from .crypto import encrypt, decrypt

_log = logging.getLogger("reola_support")

_API_BASE = "https://api.telegram.org/bot{token}/{method}"

_KEY_TOKEN = "telegram_bot_token"
_KEY_ENABLED = "telegram_channel_enabled"
_KEY_SECRET = "telegram_webhook_secret"
_KEY_BASE_URL = "telegram_public_base_url"


def _get(key: str, default: str = "") -> str:
    row = Setting.get_or_none(Setting.key == key)
    return row.value if row and row.value else default


def _set(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def is_enabled() -> bool:
    return _get(_KEY_ENABLED) == "true" and bool(bot_token())


def bot_token() -> str:
    return decrypt(_get(_KEY_TOKEN))


def public_base_url() -> str:
    return _get(_KEY_BASE_URL)


def get_or_create_secret() -> str:
    secret = decrypt(_get(_KEY_SECRET))
    if not secret:
        secret = secrets.token_urlsafe(24)
        _set(_KEY_SECRET, encrypt(secret))
    return secret


def verify_secret(provided: str) -> bool:
    expected = get_or_create_secret()
    return bool(provided) and secrets.compare_digest(provided, expected)


def save_settings(token: str, base_url: str, enabled: bool) -> None:
    _set(_KEY_TOKEN, encrypt(token.strip()))
    _set(_KEY_BASE_URL, base_url.strip().rstrip("/"))
    _set(_KEY_ENABLED, "true" if enabled else "false")


async def _call(method: str, token: str, payload: dict | None = None) -> dict:
    url = _API_BASE.format(token=token, method=method)
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=payload or {})
        return resp.json()


async def get_me(token: str) -> dict:
    """Bot identity — used by the admin panel to confirm a token is valid."""
    try:
        return await _call("getMe", token)
    except Exception as e:
        _log.warning("Telegram getMe failed: %s", e)
        return {"ok": False, "description": str(e)}


async def register_webhook() -> dict:
    """Points Telegram at our /api/telegram/webhook with a secret token
    header so inbound requests can be authenticated without it ever
    appearing in the URL (which would otherwise leak via logs/proxies)."""
    token = bot_token()
    base = public_base_url()
    if not token or not base:
        return {"ok": False, "description": "Bot token and public base URL are required"}
    try:
        return await _call("setWebhook", token, {
            "url": f"{base}/api/telegram/webhook",
            "secret_token": get_or_create_secret(),
            "allowed_updates": ["message"],
        })
    except Exception as e:
        _log.warning("Telegram setWebhook failed: %s", e)
        return {"ok": False, "description": str(e)}


async def delete_webhook() -> dict:
    token = bot_token()
    if not token:
        return {"ok": False, "description": "No bot token configured"}
    try:
        return await _call("deleteWebhook", token)
    except Exception as e:
        _log.warning("Telegram deleteWebhook failed: %s", e)
        return {"ok": False, "description": str(e)}


async def send_message(chat_id: str, text: str) -> bool:
    if not is_enabled():
        return False
    try:
        result = await _call("sendMessage", bot_token(), {"chat_id": chat_id, "text": text})
        return bool(result.get("ok"))
    except Exception as e:
        _log.warning("Telegram sendMessage failed: %s", e)
        return False
