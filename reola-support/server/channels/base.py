"""The ChannelAdapter contract every live-chat messaging channel implements.

An ABC (not a typing.Protocol) on purpose: registry.py instantiates one
concrete singleton per channel at import time, so a missing method should
fail loudly with a TypeError right there rather than silently passing
structural typing until some call site exercises the gap at runtime.
"""
from __future__ import annotations
import abc
from dataclasses import dataclass


@dataclass
class InboundMessage:
    """One normalized inbound message, regardless of which provider's
    webhook shape it came from."""
    external_id: str
    text: str
    visitor_name: str = ""
    # The provider's own globally-unique id for this delivery (Telegram's
    # update_id, WhatsApp's wamid), used by the webhook route to dedup
    # at-least-once redelivery. Left "" by adapters that have none — the
    # caller then simply skips the dedup check for that message.
    message_id: str = ""
    # Optional single attachment (a screenshot in a support thread matters).
    # Default-blank so every existing adapter's construction stays valid;
    # only adapters whose provider hands us a directly-fetchable URL
    # (Discord's CDN attachment links) populate these.
    file_url: str = ""
    file_name: str = ""


class ChannelAdapter(abc.ABC):
    # Set as class attributes on each concrete subclass.
    channel_key: str
    display_name: str

    def visitor_id_for(self, external_id: str) -> str:
        return f"{self.channel_key}:{external_id}"

    @abc.abstractmethod
    def is_enabled(self) -> bool:
        ...

    @abc.abstractmethod
    async def verify_webhook_get(self, query_params: dict) -> str | None:
        """Handle a provider's GET subscription handshake (Meta-style).
        Return the challenge string to echo back on success, or None to
        reject. Channels with no such step (Telegram) always return None
        — the generic route only calls this for GET, never for delivery."""
        ...

    @abc.abstractmethod
    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        """Verify an inbound delivery's authenticity (secret header, HMAC
        signature, ...) against the exact raw request body."""
        ...

    @abc.abstractmethod
    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        """Extract zero or more messages from a provider's webhook payload.
        Must return [] (never raise) for payloads that carry no message,
        e.g. a delivery/read status-update ping."""
        ...

    @abc.abstractmethod
    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        """Deliver an agent/bot reply. sender_name is the replying agent's
        display name; most providers have no per-message name concept and
        ignore it — Discord uses it as the webhook username override so each
        reply shows who wrote it."""
        ...
