"""
Optional cross-process WebSocket delivery backplane over Redis pub/sub.

Redis stays OPTIONAL (same contract as redis_bus.py). With no REDIS_URL
configured — the default single-VPS setup — every function here is a no-op
and ConnectionManager behaves exactly as a single-process in-memory manager,
byte-for-byte identical to before this module existed.

When REDIS_URL is set and reachable, ConnectionManager additionally publishes
every send/broadcast so sockets that live on OTHER worker processes /
containers also receive the frame. Without this, a visitor connected to
process A and an agent connected to process B never exchange messages — the
sockets simply don't share memory — which is why the app was previously
capped at exactly one process. This lifts that cap for message DELIVERY.

Design:
  - Each process picks a random ORIGIN id at import time.
  - Every delivery method does its normal LOCAL fanout first (so nothing
    depends on Redis being up for same-process delivery), then publishes an
    envelope {"o": ORIGIN, "op": <method>, "p": <args>} to one channel.
  - A single subscriber task per process receives envelopes, drops the ones
    it published itself (o == ORIGIN, already delivered locally), and replays
    the rest against ITS OWN local socket / watch tables via
    manager.dispatch_remote(). Watch-relative ops ("watchers",
    "not_watching") resolve correctly because an agent's watch registration
    always lives on whichever process holds that agent's socket, so the union
    across processes is exactly the intended target set.

Presence queries (agent_count, visitor_online, ...) are deliberately NOT
made cross-process here — they still reflect only the calling process's own
sockets. That degrades online/offline *indicators* under multi-process (a
visitor may see "offline" while an agent is live on another process) but
never drops a message: a reply still reaches the visitor through the pub/sub
delivery above. Cross-process presence is a separate, heartbeat-based
follow-up.
"""
from __future__ import annotations
import asyncio
import json
import logging
import uuid

from .config import config

_log = logging.getLogger("reola_support")

# One random id per process, used to skip re-delivering our own publishes.
ORIGIN = uuid.uuid4().hex

_CHANNEL = "ws:fanout"

_client = None            # publish client (fail-fast), or None
_sub_client = None        # long-lived subscribe client (no idle read timeout)
_subscriber_task: asyncio.Task | None = None
_started = False


def _redis_url() -> str:
    return (config.server.redis_url or "").strip()


async def _make_client(*, for_subscriber: bool):
    """Build an async Redis client, or return None when Redis isn't configured
    / the async client isn't importable / it can't be reached. Mirrors
    redis_bus._try_connect()'s fail-soft contract.

    The publish client keeps a short socket_timeout so a best-effort publish
    to a wedged Redis fails fast instead of stalling the delivery coroutine.
    The subscriber client sets socket_timeout=None: pubsub.listen() blocks
    indefinitely between messages, and a short read timeout would otherwise
    make an *idle* subscription (no traffic for a couple seconds) raise and
    reconnect in a tight loop. Liveness is kept by health_check_interval,
    which PINGs the idle connection and surfaces a genuinely dead one."""
    url = _redis_url()
    if not url:
        return None
    try:
        import redis.asyncio as aioredis  # redis-py >= 4.2 ships the async client
    except ImportError:
        _log.warning("REDIS_URL is set but redis.asyncio is unavailable — "
                     "WebSocket delivery stays single-process.")
        return None
    try:
        client = aioredis.from_url(
            url,
            socket_timeout=None if for_subscriber else 2,
            socket_connect_timeout=2,
            decode_responses=True,
            health_check_interval=30,
        )
        await client.ping()
        return client
    except Exception as e:
        _log.warning("WS backplane could not connect to Redis (%s); delivery "
                     "stays single-process.", e)
        return None


async def publish(op: str, payload: dict) -> None:
    """Best-effort publish of one delivery intent to every other process.
    No-op (and never raises) when Redis isn't active — the caller has already
    delivered locally, so a publish failure only costs cross-process reach,
    never a same-process message."""
    if _client is None:
        return
    try:
        await _client.publish(_CHANNEL, json.dumps(
            {"o": ORIGIN, "op": op, "p": payload}, ensure_ascii=False, default=str
        ))
    except Exception as e:
        _log.debug("WS backplane publish failed (%s) — local delivery already done.", e)


# How long get_message() blocks per read before returning None. Bounded (not
# None/blocking-forever) on purpose: each returning call re-runs redis-py's
# health check, which PINGs an idle connection and surfaces a half-open one
# (peer vanished without a TCP reset — NAT/idle timeout, network partition).
# A plain `listen()` blocks inside a single read and never gets back to the
# health check, so a wedged-but-not-reset connection would leave this process
# publishing yet silently receiving nothing. The bound also lets the loop
# notice _started flipping to False promptly on shutdown.
_READ_TIMEOUT = 15.0


async def _run_subscriber(manager) -> None:
    """Receive envelopes and replay non-local ones against this process's
    own sockets. Reconnects with backoff if the subscription genuinely drops."""
    global _sub_client
    backoff = 1
    while _started:
        try:
            pubsub = _sub_client.pubsub()
            await pubsub.subscribe(_CHANNEL)
            backoff = 1
            while _started:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=_READ_TIMEOUT
                )
                if message is None:
                    continue  # idle read; health check ran, keep waiting
                if message.get("type") != "message":
                    continue
                try:
                    env = json.loads(message["data"])
                except Exception:
                    continue
                if env.get("o") == ORIGIN:
                    continue  # our own publish — already delivered locally
                try:
                    await manager.dispatch_remote(env.get("op", ""), env.get("p", {}))
                except Exception as e:
                    _log.debug("WS backplane dispatch error: %s", e)
        except asyncio.CancelledError:
            break
        except Exception as e:
            if not _started:
                break
            _log.warning("WS backplane subscriber dropped (%s); retrying in %ss.", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


async def start(manager) -> None:
    """Connect (if REDIS_URL is set), wire the manager's publisher, and launch
    the subscriber. Safe to call when Redis is absent — leaves the manager in
    pure single-process mode. Called from main.py's lifespan startup."""
    global _client, _sub_client, _subscriber_task, _started
    if _started:
        return
    _client = await _make_client(for_subscriber=False)
    if _client is None:
        return
    _sub_client = await _make_client(for_subscriber=True)
    if _sub_client is None:
        # Publish client is up but the subscribe client isn't — without a
        # subscriber this process would emit but never receive, so stay
        # single-process rather than run half a backplane.
        try:
            await _client.aclose()
        except Exception:
            pass
        _client = None
        return
    manager.set_publisher(publish)
    _started = True
    _subscriber_task = asyncio.create_task(_run_subscriber(manager))
    _log.info("WS backplane active (origin=%s) — delivery is now cross-process.", ORIGIN[:8])


async def stop() -> None:
    """Tear down on shutdown: stop the loop, cancel the subscriber, close the
    client. Idempotent."""
    global _client, _sub_client, _subscriber_task, _started
    _started = False
    if _subscriber_task is not None:
        _subscriber_task.cancel()
        try:
            await _subscriber_task
        except (asyncio.CancelledError, Exception):
            pass
        _subscriber_task = None
    for attr in ("_client", "_sub_client"):
        client = globals().get(attr)
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
            globals()[attr] = None
