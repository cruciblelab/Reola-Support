"""channel_key -> ChannelAdapter lookup. A flat dict is plenty — no dynamic
plugin discovery needed at this scale."""
from __future__ import annotations
from .base import ChannelAdapter
from .telegram import TelegramAdapter
from .whatsapp import WhatsAppAdapter
from .messenger import MessengerAdapter
from .instagram import InstagramAdapter
from .line import LineAdapter
from .email import EmailAdapter
from .discord import DiscordAdapter

_ADAPTERS: dict[str, ChannelAdapter] = {
    "telegram": TelegramAdapter(),
    "whatsapp": WhatsAppAdapter(),
    "messenger": MessengerAdapter(),
    "instagram": InstagramAdapter(),
    "line": LineAdapter(),
    "email": EmailAdapter(),
    "discord": DiscordAdapter(),
}


def get(channel_key: str) -> ChannelAdapter | None:
    return _ADAPTERS.get(channel_key)


def all_adapters() -> list[ChannelAdapter]:
    return list(_ADAPTERS.values())
