"""ChannelAdapter facade over server/discord_channel.py.

Discord diverges from the webhook-in/REST-out shape every other channel
follows, so two of this adapter's methods are documented no-op stubs:

- Inbound chat messages arrive over the persistent Gateway WebSocket
  (discord_channel.run_gateway_once), which calls routes.chat.channels.
  _process_inbound_message directly — the generic /api/channels/discord/
  webhook route is never registered with Discord and receives nothing, so
  verify_webhook_get/post and parse_inbound never run in practice. They
  exist (as harmless rejections) purely to satisfy the ABC so this adapter
  registers in the registry and the UNMODIFIED outbound call sites
  (routes/admin/conversations.py, routes/chat/replies.py, public_api.py)
  work like any other channel.
- Ticket creation (button click → modal) arrives on the dedicated signed
  Interactions endpoint, routes/chat/discord_interactions.py.

Outbound is the interesting part: replies go through the CONVERSATION's own
per-ticket-channel webhook (stored on the Conversation row at ticket
creation) with a per-call username override, so each reply appears in
Discord under the replying agent's name.
"""
from __future__ import annotations
from .. import discord_channel
from ..crypto import decrypt
from .base import ChannelAdapter, InboundMessage


class DiscordAdapter(ChannelAdapter):
    channel_key = "discord"
    display_name = "Discord"

    def is_enabled(self) -> bool:
        return discord_channel.is_enabled()

    async def verify_webhook_get(self, query_params: dict) -> str | None:
        return None  # No Meta-style handshake; see module docstring.

    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        return False  # Inbound never uses the generic webhook route.

    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        return []  # Inbound arrives via the Gateway, not a webhook payload.

    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        """external_id is the Discord USER id (visitor_id="discord:<user>"),
        but delivery targets the ticket channel's webhook stored on the
        user's open conversation — the newest open one wins if several
        somehow exist (the interactions route prevents duplicates)."""
        from ..database import Conversation
        conv = (Conversation.select()
                .where(Conversation.visitor_id == f"discord:{external_id}",
                       Conversation.status != "closed",
                       Conversation.discord_webhook_id != "")
                .order_by(Conversation.id.desc())
                .first())
        if conv is None or not conv.discord_webhook_id:
            return False
        token = conv.discord_webhook_token
        # EncryptedCharField decrypts on read; tolerate a raw value from a
        # row written before encryption-at-rest (defensive, mirrors other
        # channels' handling of legacy plaintext).
        if isinstance(token, str) and token.startswith("enc:v1:"):
            token = decrypt(token)
        if not token:
            return False
        return await discord_channel.execute_webhook(
            conv.discord_webhook_id, token, content=text, username=sender_name or "Support")
