"""Ticket transcript snapshots for Discord conversations — see
database.TicketTranscript's docstring for why there's no unique constraint.

archive_transcript() is deliberately safe to call for ANY conversation: it
no-ops (returns None) unless conv.channel == "discord", so every closing
call site (the generic panel close route, /ticket-close, the blacklist
auto-close) can call it unconditionally without a channel check of its own.
"""
from __future__ import annotations
from .database import Conversation, Message, TicketTranscript
from .clock import utcnow


def generate_transcript_text(conv: Conversation) -> str:
    lines = [
        f"Ticket transcript — {conv.visitor_name or 'Visitor'}",
        f"Discord channel ID: {conv.discord_channel_id}",
        f"Visitor ID: {conv.visitor_id}",
        f"Opened: {conv.created_at.isoformat()}",
        f"Status at snapshot: {conv.status}",
        "-" * 60,
    ]
    messages = (Message.select()
                .where(Message.conversation == conv.id)
                .order_by(Message.created_at.asc()))
    for m in messages:
        ts = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
        who = m.sender_name or m.sender_type
        line = f"[{ts}] {who} ({m.sender_type}): {m.content}"
        if m.file_url:
            line += f" [attachment: {m.file_name or m.file_url}]"
        lines.append(line)
    return "\n".join(lines)


def archive_transcript(conv: Conversation) -> TicketTranscript | None:
    if conv.channel != "discord" or not conv.discord_channel_id:
        return None
    text = generate_transcript_text(conv)
    count = Message.select().where(Message.conversation == conv.id).count()
    return TicketTranscript.create(
        conversation=conv,
        visitor_name=conv.visitor_name,
        discord_channel_id=conv.discord_channel_id,
        content=text,
        message_count=count,
    )
