"""ChannelAdapter facade over server/telegram_channel.py.

telegram_channel.py stays exactly where it is, as a plain-function module —
routes/admin/telegram.py (Telegram-specific admin setup UI) keeps importing
it directly, since that admin flow has no equivalent on a generic adapter
interface (bot username, webhook registration, etc. are Telegram-only
concepts). This facade exists only so routes/chat.py's generic webhook
route and the outbound-send call sites can treat Telegram like any other
channel without duplicating telegram_channel.py's actual Bot API logic.
"""
from __future__ import annotations
from .. import telegram_channel
from .base import ChannelAdapter, InboundMessage


class TelegramAdapter(ChannelAdapter):
    channel_key = "telegram"
    display_name = "Telegram"

    def is_enabled(self) -> bool:
        return telegram_channel.is_enabled()

    async def verify_webhook_get(self, query_params: dict) -> str | None:
        return None  # Telegram has no GET subscription handshake.

    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        secret = headers.get("x-telegram-bot-api-secret-token", "")
        return telegram_channel.verify_secret(secret)

    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        msg = payload.get("message")
        if not isinstance(msg, dict):
            return []
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if chat_id is None or not text:
            return []
        from_user = msg.get("from") or {}
        visitor_name = (
            " ".join(filter(None, [from_user.get("first_name"), from_user.get("last_name")])).strip()
            or from_user.get("username") or "Telegram user"
        )[:255]
        update_id = payload.get("update_id")
        return [InboundMessage(
            external_id=str(chat_id), text=text, visitor_name=visitor_name,
            message_id=str(update_id) if update_id is not None else "",
        )]

    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        return await telegram_channel.send_message(external_id, text)
