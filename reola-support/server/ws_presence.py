"""Optional cross-process presence registry over Redis.

The WebSocket backplane (ws_backplane.py) made message DELIVERY cross-process,
but online/offline INDICATORS stayed per-process: agent_count(), visitor_online()
etc. reflected only the sockets on the worker that happened to answer the
request. Under multi-worker that means a visitor on worker A could see "no
agents online" while an agent is live on worker B, and an agent could see a
visitor as offline while they're connected to another worker. This module
closes that gap.

Redis stays OPTIONAL (same contract as ws_backplane / redis_bus): with no
REDIS_URL the whole module is inert — active() is False, the mark_* / heartbeat
calls are no-ops, and the query helpers return None so ConnectionManager falls
straight back to its local in-memory counts, byte-for-byte identical to before.

Model: two Redis sorted sets, `pres:agents` and `pres:visitors`, whose members
are "<process-origin>\\x00<id>" scored by the last time that process reported
the socket. Keying by (process, id) — not just id — means an agent/visitor
connected to two workers has two members and stays online until BOTH stop
reporting, so a disconnect on one worker never flips them offline while the
other still holds them. Each process refreshes its own members on a heartbeat
and removes them on disconnect; a member whose process dies without cleanup
simply ages out once its score falls past the staleness window. The `\\x00`
separator is used (not ":") because a visitor_id can itself contain a colon
(e.g. the email channel's "email:foo@bar").
"""
from __future__ import annotations

import time

from . import redis_bus
from .ws_backplane import ORIGIN

_AGENTS_KEY = "pres:agents"
_VISITORS_KEY = "pres:visitors"
_VMETA_KEY = "pres:vmeta"       # hash: member -> connected_at ISO string
_SEP = "\x00"

# How long a reported socket stays "online" without a refresh. Must comfortably
# exceed the heartbeat interval (see background_tasks) so a live socket is never
# briefly considered stale between beats; a genuinely dead process's entries
# age out this long after its last beat.
HEARTBEAT_SECONDS = 10
STALE_SECONDS = 35


def active() -> bool:
    return redis_bus.enabled()


def _member(oid: str) -> str:
    return f"{ORIGIN}{_SEP}{oid}"


def _id_of(member) -> str:
    if isinstance(member, bytes):
        member = member.decode("utf-8", "replace")
    return member.split(_SEP, 1)[1] if _SEP in member else member


# ── Marking (immediate, on connect/disconnect) ────────────────────────────────

def mark_agent(agent_id: int, online: bool) -> None:
    c = redis_bus.get_client()
    if c is None:
        return
    try:
        m = _member(str(agent_id))
        if online:
            c.zadd(_AGENTS_KEY, {m: time.time()})
            c.expire(_AGENTS_KEY, STALE_SECONDS * 3)
        else:
            c.zrem(_AGENTS_KEY, m)
    except Exception:
        pass


def mark_visitor(visitor_id: str, online: bool, connected_at: str = "") -> None:
    c = redis_bus.get_client()
    if c is None:
        return
    try:
        m = _member(visitor_id)
        if online:
            c.zadd(_VISITORS_KEY, {m: time.time()})
            c.expire(_VISITORS_KEY, STALE_SECONDS * 3)
            if connected_at:
                c.hset(_VMETA_KEY, m, connected_at)
                c.expire(_VMETA_KEY, STALE_SECONDS * 3)
        else:
            c.zrem(_VISITORS_KEY, m)
            c.hdel(_VMETA_KEY, m)
    except Exception:
        pass


# ── Heartbeat (periodic, from background_tasks) ───────────────────────────────

def heartbeat(agent_ids, visitor_items) -> None:
    """Refresh THIS process's own members and prune everyone's stale ones.
    agent_ids: iterable[int] currently connected here. visitor_items:
    iterable[(visitor_id, connected_at)]. Best-effort; never raises."""
    c = redis_bus.get_client()
    if c is None:
        return
    try:
        now = time.time()
        cutoff = now - STALE_SECONDS
        # Age out members (from any process) whose last report is too old.
        c.zremrangebyscore(_AGENTS_KEY, 0, cutoff)
        c.zremrangebyscore(_VISITORS_KEY, 0, cutoff)
        # Refresh ours.
        agent_map = {_member(str(a)): now for a in agent_ids}
        if agent_map:
            c.zadd(_AGENTS_KEY, agent_map)
            c.expire(_AGENTS_KEY, STALE_SECONDS * 3)
        vmap = {}
        meta = {}
        for vid, connected_at in visitor_items:
            m = _member(vid)
            vmap[m] = now
            if connected_at:
                meta[m] = connected_at
        if vmap:
            c.zadd(_VISITORS_KEY, vmap)
            c.expire(_VISITORS_KEY, STALE_SECONDS * 3)
        if meta:
            c.hset(_VMETA_KEY, mapping=meta)
            c.expire(_VMETA_KEY, STALE_SECONDS * 3)
    except Exception:
        pass


# ── Queries (aggregate across processes) ──────────────────────────────────────
# Each returns None when Redis isn't active, so the caller uses its local count.

def _live_members(key):
    c = redis_bus.get_client()
    if c is None:
        return None
    try:
        cutoff = time.time() - STALE_SECONDS
        return c.zrangebyscore(key, cutoff, "+inf")
    except Exception:
        return None


def online_agent_ids():
    members = _live_members(_AGENTS_KEY)
    if members is None:
        return None
    out = set()
    for m in members:
        try:
            out.add(int(_id_of(m)))
        except (ValueError, TypeError):
            continue
    return out


def agent_count():
    ids = online_agent_ids()
    return None if ids is None else len(ids)


def online_visitor_ids():
    members = _live_members(_VISITORS_KEY)
    if members is None:
        return None
    return {_id_of(m) for m in members}


def visitor_online(visitor_id: str):
    ids = online_visitor_ids()
    return None if ids is None else (visitor_id in ids)


def visitor_count():
    ids = online_visitor_ids()
    return None if ids is None else len(ids)


def live_visitors():
    """{visitor_id: connected_at} across all processes, or None if inactive.
    connected_at is the earliest reported value for that visitor (from vmeta),
    falling back to "" when unknown."""
    members = _live_members(_VISITORS_KEY)
    if members is None:
        return None
    c = redis_bus.get_client()
    meta = {}
    try:
        raw = c.hgetall(_VMETA_KEY) or {}
        for k, v in raw.items():
            meta[_id_of(k)] = v.decode() if isinstance(v, bytes) else v
    except Exception:
        meta = {}
    return {_id_of(m): meta.get(_id_of(m), "") for m in members}
