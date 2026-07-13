"""@mention parsing for conversation Notes: regex-extract @username tokens
out of a note's text and push a live "mention" WS event to each mentioned
agent who's currently connected.

Live-only, no persistence: the note itself is the durable record (anyone who
opens the conversation later sees the full text), so a mention is just a
proactive nudge. An offline agent simply doesn't get it — a real
notification-center (unread badges, inbox) is a bigger feature, not this one.
"""
from __future__ import annotations
import re
from typing import Iterable, List

from .database import Agent
from .ws_manager import manager

_MENTION_RE = re.compile(r"@(\w+)")


def parse_mentions(content: str, all_agents: Iterable[Agent]) -> List[Agent]:
    """Case-insensitive match of every @token in content against
    Agent.username. Dedups by agent id; order is not significant to callers."""
    handles = {m.group(1).lower() for m in _MENTION_RE.finditer(content or "")}
    if not handles:
        return []
    out = []
    seen = set()
    for a in all_agents:
        if a.username.lower() in handles and a.id not in seen:
            seen.add(a.id)
            out.append(a)
    return out


async def notify_mentioned(mentioned: List[Agent], *, conv_id: int, note_id: int,
                            author_name: str, content: str) -> None:
    for agent in mentioned:
        await manager.send_to_agent(agent.id, {
            "type": "mention",
            "conversation_id": conv_id,
            "note_id": note_id,
            "author_name": author_name,
            "content": content,
        })
