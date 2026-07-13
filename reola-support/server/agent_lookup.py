"""
Batched Agent lookups for message sender metadata.

A message's display metadata (avatar color, department name) needs the
Agent that authored it — and, if that agent belongs to one, its Department.
Resolving this per-message (one Agent query + maybe one Department query for
every agent-authored message) turns a single conversation/history fetch into
an N+1 query storm. This gives the two call sites that need it
(routes/admin/_base.py's _msg_dicts_batch and routes/chat.py's history send)
a way to resolve it for many messages in a single query, no matter how many
messages are agent-authored.

Department lookups are intentionally NOT batched here — department_cache
already serves single department_id -> Department lookups out of an
in-memory cache, so there is no query left to batch.
"""
from __future__ import annotations
from typing import Dict, Iterable

from .database import Agent, Message


def bulk_agent_senders(messages: Iterable[Message]) -> Dict[int, Agent]:
    """{agent_id: Agent} for every distinct agent that authored one of
    `messages`, fetched in a single query (none at all if no message was
    agent-authored)."""
    agent_ids = {
        int(m.sender_id) for m in messages
        if m.sender_type == "agent" and m.sender_id and m.sender_id.isdigit()
    }
    if not agent_ids:
        return {}
    return {a.id: a for a in Agent.select().where(Agent.id.in_(agent_ids))}
