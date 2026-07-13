"""Shared router instance and cross-submodule helpers for the chat package.

Split out of the former monolithic chat.py. Holds only what's reused by 2+
submodules — anything used by exactly one submodule (request models,
single-purpose helpers) lives in that submodule instead, so this file
doesn't turn into a junk drawer.
"""
from __future__ import annotations
import asyncio
from fastapi import APIRouter
from ...database import Message, Conversation
from ...ws_manager import manager
from ... import agent_lookup
from ... import department_cache

router = APIRouter()


# Per-visitor conversation-creation locks. Keyed by visitor_id (NOT by
# connection) so that a page refresh — which opens a brand new WebSocket
# connection while the old one may still be alive for a few hundred ms —
# can't race with itself and create two Conversation rows for the same
# visitor. A lock created inside the WS handler would be scoped to that one
# connection and would not protect against a sibling connection for the same
# visitor; this dict makes the lock visitor-scoped and shared across
# connections instead.
#
# NOTE: entries are intentionally never evicted. The Lock objects are tiny
# (a handful of bytes each) and visitor_ids tend to be reused across visits,
# so the dict stays bounded by "distinct visitors ever seen" rather than by
# traffic volume. If this ever needs to be bounded for a very high-traffic
# deployment, evict lazily (e.g. drop the entry right after a successful
# acquire/release when nothing else is waiting on it) rather than on a timer,
# to avoid reintroducing the same race for a connection currently queued on it.
_visitor_conv_locks: dict[str, asyncio.Lock] = {}


def _get_visitor_conv_lock(visitor_id: str) -> asyncio.Lock:
    lock = _visitor_conv_locks.get(visitor_id)
    if lock is None:
        lock = asyncio.Lock()
        _visitor_conv_locks[visitor_id] = lock
    return lock


def _msg_dicts_batch(msgs: list[Message]) -> list[dict]:
    """Same shape as _msg_dict, for a whole list: one Agent query total
    (via agent_lookup) instead of one per agent-authored message, and
    department lookups served from department_cache instead of a query.
    Used for the WS "history" send, which has no row cap and fires on every
    visitor widget (re)connect."""
    agents_by_id = agent_lookup.bulk_agent_senders(msgs)
    out = []
    for msg in msgs:
        department_name = None
        if msg.sender_type == "agent" and msg.sender_id and msg.sender_id.isdigit():
            a = agents_by_id.get(int(msg.sender_id))
            if a and a.department_id:
                dept = department_cache.get(a.department_id)
                if dept:
                    department_name = dept.name
        out.append({
            "id": msg.id,
            "sender_type": msg.sender_type,
            "sender_name": msg.sender_name,
            "content": msg.content,
            "file_url": msg.file_url,
            "file_name": msg.file_name,
            "is_read": msg.is_read,
            "_department_name": department_name,
            "created_at": msg.created_at.isoformat(),
        })
    return out


def _msg_dict(msg: Message) -> dict:
    return _msg_dicts_batch([msg])[0]


def _conv_dict(conv: Conversation) -> dict:
    return {
        "id": conv.id,
        "visitor_id": conv.visitor_id,
        "visitor_name": conv.visitor_name,
        "visitor_email": conv.visitor_email,
        "status": conv.status,
        "assigned_to": conv.assigned_to_id,
        "page_url": conv.page_url,
        "created_at": conv.created_at.isoformat(),
        "updated_at": conv.updated_at.isoformat(),
        "visitor_online": manager.visitor_online(conv.visitor_id),
        "channel": conv.channel,
    }
