from __future__ import annotations
import json
import asyncio
from typing import Dict, Set
from fastapi import WebSocket
from datetime import datetime
from .clock import utcnow
from . import ws_presence

# A socket that can't accept a small JSON frame within this many seconds is
# treated as dead/too-slow and dropped, rather than being allowed to stall a
# broadcast to everyone behind it (head-of-line blocking).
_SEND_TIMEOUT = 5.0


class ConnectionManager:
    def __init__(self):
        # visitor_id → set of WebSockets. A visitor_id can have more than one
        # live socket (same browser, multiple tabs sharing localStorage), so
        # this must NOT collapse to a single socket or the older tab's
        # connection gets silently orphaned the moment a second tab opens.
        self._visitors: Dict[str, Set[WebSocket]] = {}
        # agent_id → WebSocket
        self._agents: Dict[int, WebSocket] = {}
        # conversation_id → set of agent_ids watching it
        self._watching: Dict[int, Set[int]] = {}
        # agent_id → the single conversation_id they're currently watching.
        # The admin UI only ever shows one open conversation per agent, so
        # this enforces that invariant server-side too: a backstop in case a
        # client forgets to send "unwatch" before watching a new one (which
        # would otherwise leave the agent double-subscribed and receiving —
        # and acting on — every future message in that old conversation twice).
        self._agent_watching: Dict[int, int] = {}
        self._visitor_connected_at: Dict[str, str] = {}
        # visitor_id → IP address
        self._visitor_ips: Dict[str, str] = {}
        # socket → IP it was accepted from, plus a running count per IP.
        # Tracked per-socket (not per-visitor_id) so a script opening many
        # sockets under many different fake visitor_ids from one IP is still
        # caught — see connection_count_for_ip().
        self._socket_ip: Dict[WebSocket, str] = {}
        self._ip_counts: Dict[str, int] = {}
        # Optional async publisher installed by ws_backplane.start() when a
        # Redis backplane is active. None = single-process mode (the default),
        # in which every delivery method below is purely local and this hook is
        # never called — identical to before the backplane existed.
        self._publish = None

    # ── Cross-process backplane hooks ─────────────────────────────────────────

    def set_publisher(self, publish) -> None:
        """Install the async publish(op, payload) callable. Called once by
        ws_backplane.start(); leaving it None keeps delivery single-process."""
        self._publish = publish

    async def _emit(self, op: str, payload: dict) -> None:
        """Fan a delivery intent out to other processes, if a backplane is
        active. No-op single-process. Never raises into the caller."""
        if self._publish is None:
            return
        try:
            await self._publish(op, payload)
        except Exception:
            pass

    async def dispatch_remote(self, op: str, payload: dict) -> None:
        """Replay an envelope received from another process against THIS
        process's own sockets — local delivery only, never re-published (that
        would loop). Called by ws_backplane's subscriber."""
        if op == "send_to_visitor":
            await self._local_send_to_visitor(payload["visitor_id"], payload["data"])
        elif op == "send_to_agent":
            await self._local_send_to_agent(payload["agent_id"], payload["data"])
        elif op == "broadcast_to_agents":
            await self._local_broadcast_to_agents(payload["data"])
        elif op == "broadcast_to_visitors":
            await self._local_broadcast_to_visitors(payload["data"])
        elif op == "broadcast_to_watchers":
            await self._local_broadcast_to_watchers(payload["conversation_id"], payload["data"])
        elif op == "broadcast_to_watchers_except":
            await self._local_broadcast_to_watchers_except(
                payload["conversation_id"], payload["data"], payload["except_agent_id"])
        elif op == "broadcast_to_agents_not_watching":
            await self._local_broadcast_to_agents_not_watching(payload["conversation_id"], payload["data"])

    # ── Delivery primitives ──────────────────────────────────────────────────

    @staticmethod
    async def _safe_send(ws: WebSocket, text: str) -> bool:
        """Send one pre-serialised frame to one socket with a hard timeout.
        Returns True on success, False if the socket errored or was too slow
        (so the caller can prune it). Never raises."""
        try:
            await asyncio.wait_for(ws.send_text(text), timeout=_SEND_TIMEOUT)
            return True
        except Exception:
            return False

    async def _fanout(self, targets: list[tuple], data: dict) -> int:
        """Deliver `data` to many sockets concurrently, then prune the ones
        that failed. Returns how many sockets actually received the frame.

        `targets` is a list of (owner_kind, owner_id, ws) tuples. Serialising
        once and using asyncio.gather means a single slow/dead socket only
        delays its OWN send (up to _SEND_TIMEOUT) instead of blocking delivery
        to everyone after it — the head-of-line problem with sequential awaits.
        """
        if not targets:
            return 0
        text = json.dumps(data, ensure_ascii=False, default=str)
        results = await asyncio.gather(
            *[self._safe_send(ws, text) for (_k, _id, ws) in targets]
        )
        ok_count = 0
        for (kind, owner_id, ws), ok in zip(targets, results):
            if ok:
                ok_count += 1
                continue
            if kind == "visitor":
                self.disconnect_visitor(owner_id, ws)
            elif kind == "agent":
                self.disconnect_agent(owner_id)
        return ok_count

    # ── Visitor ──────────────────────────────────────────────────────────────

    async def connect_visitor(self, visitor_id: str, ws: WebSocket, ip: str = ""):
        await ws.accept()
        new_visitor = visitor_id not in self._visitors
        self._visitors.setdefault(visitor_id, set()).add(ws)
        self._visitor_connected_at[visitor_id] = utcnow().isoformat()
        if new_visitor:
            ws_presence.mark_visitor(visitor_id, True, self._visitor_connected_at[visitor_id])
        if ip:
            self._visitor_ips[visitor_id] = ip
            self._socket_ip[ws] = ip
            self._ip_counts[ip] = self._ip_counts.get(ip, 0) + 1

    def _release_ip_slot(self, ws: WebSocket) -> None:
        ip = self._socket_ip.pop(ws, None)
        if ip is None:
            return
        remaining = self._ip_counts.get(ip, 0) - 1
        if remaining <= 0:
            self._ip_counts.pop(ip, None)
        else:
            self._ip_counts[ip] = remaining

    def connection_count_for_ip(self, ip: str) -> int:
        """Live visitor WebSocket count from this IP, across every visitor_id —
        used by the pre-accept cap in chat.py to stop one IP from multiplying
        its effective message budget by opening many sockets under fake ids."""
        return self._ip_counts.get(ip, 0)

    def disconnect_visitor(self, visitor_id: str, ws: WebSocket | None = None):
        sockets = self._visitors.get(visitor_id)
        if sockets is None:
            return
        if ws is not None:
            sockets.discard(ws)
            self._release_ip_slot(ws)
        else:
            for s in sockets:
                self._release_ip_slot(s)
            sockets.clear()
        if not sockets:
            self._visitors.pop(visitor_id, None)
            self._visitor_connected_at.pop(visitor_id, None)
            self._visitor_ips.pop(visitor_id, None)
            # This process no longer holds any socket for the visitor; drop our
            # presence claim (they may still be live on another worker, which
            # keeps its own claim).
            ws_presence.mark_visitor(visitor_id, False)

    def find_visitor_by_ip(self, ip: str) -> str | None:
        for vid, vip in self._visitor_ips.items():
            if vip == ip:
                return vid
        return None

    def visitor_ip(self, visitor_id: str) -> str:
        """The IP this process saw the visitor connect from, or "" if unknown
        (visitor connected to a different worker process, or isn't live at
        all). Local-only, like _visitor_ips itself — there's no cross-process
        registry for it (see live_visitors()'s docstring for the same caveat
        on connected_at)."""
        return self._visitor_ips.get(visitor_id, "")

    async def _local_send_to_visitor(self, visitor_id: str, data: dict) -> bool:
        targets = [("visitor", visitor_id, ws)
                   for ws in list(self._visitors.get(visitor_id, ()))]
        return await self._fanout(targets, data) > 0

    async def send_to_visitor(self, visitor_id: str, data: dict) -> bool:
        """Returns True if the frame reached at least one of the visitor's
        live sockets ON THIS PROCESS. With a Redis backplane the frame is also
        published so the visitor's sockets on other processes receive it too;
        the bool still reflects only local delivery (used as a best-effort
        delivered-receipt), so it may under-report when the visitor is
        connected to a different process."""
        delivered = await self._local_send_to_visitor(visitor_id, data)
        await self._emit("send_to_visitor", {"visitor_id": visitor_id, "data": data})
        return delivered

    # ── Agent ────────────────────────────────────────────────────────────────

    async def connect_agent(self, agent_id: int, ws: WebSocket):
        await ws.accept()
        self._agents[agent_id] = ws
        ws_presence.mark_agent(agent_id, True)

    def disconnect_agent(self, agent_id: int):
        existed = agent_id in self._agents
        self._agents.pop(agent_id, None)
        self._agent_watching.pop(agent_id, None)
        for watchers in self._watching.values():
            watchers.discard(agent_id)
        if existed:
            # Drop our presence claim; if the agent has another socket on a
            # different worker, that worker still reports them online.
            ws_presence.mark_agent(agent_id, False)

    async def _local_send_to_agent(self, agent_id: int, data: dict):
        ws = self._agents.get(agent_id)
        if not ws:
            return
        text = json.dumps(data, ensure_ascii=False, default=str)
        if not await self._safe_send(ws, text):
            self.disconnect_agent(agent_id)

    async def send_to_agent(self, agent_id: int, data: dict):
        await self._local_send_to_agent(agent_id, data)
        await self._emit("send_to_agent", {"agent_id": agent_id, "data": data})

    async def _local_broadcast_to_agents(self, data: dict):
        targets = [("agent", aid, ws) for aid, ws in list(self._agents.items())]
        await self._fanout(targets, data)

    async def broadcast_to_agents(self, data: dict):
        await self._local_broadcast_to_agents(data)
        await self._emit("broadcast_to_agents", {"data": data})

    async def _local_broadcast_to_visitors(self, data: dict):
        targets = []
        for visitor_id, sockets in list(self._visitors.items()):
            for ws in list(sockets):
                targets.append(("visitor", visitor_id, ws))
        await self._fanout(targets, data)

    async def broadcast_to_visitors(self, data: dict):
        await self._local_broadcast_to_visitors(data)
        await self._emit("broadcast_to_visitors", {"data": data})

    # ── Watch / Unwatch ──────────────────────────────────────────────────────

    def watch(self, agent_id: int, conversation_id: int):
        prev = self._agent_watching.get(agent_id)
        if prev is not None and prev != conversation_id:
            self.unwatch(agent_id, prev)
        self._agent_watching[agent_id] = conversation_id
        self._watching.setdefault(conversation_id, set()).add(agent_id)

    def unwatch(self, agent_id: int, conversation_id: int):
        if conversation_id in self._watching:
            self._watching[conversation_id].discard(agent_id)
        if self._agent_watching.get(agent_id) == conversation_id:
            self._agent_watching.pop(agent_id, None)

    async def _local_broadcast_to_watchers(self, conversation_id: int, data: dict):
        targets = []
        for agent_id in list(self._watching.get(conversation_id, set())):
            ws = self._agents.get(agent_id)
            if ws:
                targets.append(("agent", agent_id, ws))
        await self._fanout(targets, data)

    async def broadcast_to_watchers(self, conversation_id: int, data: dict):
        await self._local_broadcast_to_watchers(conversation_id, data)
        await self._emit("broadcast_to_watchers",
                         {"conversation_id": conversation_id, "data": data})

    async def _local_broadcast_to_watchers_except(self, conversation_id: int, data: dict, except_agent_id: int):
        targets = []
        for agent_id in list(self._watching.get(conversation_id, set())):
            if agent_id == except_agent_id:
                continue
            ws = self._agents.get(agent_id)
            if ws:
                targets.append(("agent", agent_id, ws))
        await self._fanout(targets, data)

    async def broadcast_to_watchers_except(self, conversation_id: int, data: dict, except_agent_id: int):
        await self._local_broadcast_to_watchers_except(conversation_id, data, except_agent_id)
        await self._emit("broadcast_to_watchers_except",
                         {"conversation_id": conversation_id, "data": data,
                          "except_agent_id": except_agent_id})

    async def _local_broadcast_to_agents_not_watching(self, conversation_id: int, data: dict):
        watching = self._watching.get(conversation_id, set())
        targets = [("agent", aid, ws) for aid, ws in list(self._agents.items())
                   if aid not in watching]
        await self._fanout(targets, data)

    async def broadcast_to_agents_not_watching(self, conversation_id: int, data: dict):
        """Broadcast to all agents who are NOT currently watching this conversation.
        Use together with broadcast_to_watchers to avoid double-delivery. Each
        process resolves "not watching" against its own local watch table, so
        the union across processes is exactly the intended set."""
        await self._local_broadcast_to_agents_not_watching(conversation_id, data)
        await self._emit("broadcast_to_agents_not_watching",
                         {"conversation_id": conversation_id, "data": data})

    def stats(self) -> dict:
        """Live connection counts for metrics / health."""
        return {
            "visitors": len(self._visitors),
            "visitor_sockets": sum(len(s) for s in self._visitors.values()),
            "agents": len(self._agents),
        }

    # ── Shutdown ─────────────────────────────────────────────────────────────

    async def close_all(self, code: int = 1001):
        """Close every live socket cleanly on server shutdown.

        Sends a proper WebSocket close frame (1001 = "going away") to each
        client so the widget/admin sees a clean disconnect and can reconnect,
        instead of an abrupt TCP reset. Closes run concurrently with the same
        per-socket timeout so one stuck socket can't hold up shutdown.
        """
        sockets = []
        for socks in self._visitors.values():
            sockets.extend(socks)
        sockets.extend(self._agents.values())

        async def _close(ws):
            try:
                await asyncio.wait_for(ws.close(code=code), timeout=_SEND_TIMEOUT)
            except Exception:
                pass

        if sockets:
            await asyncio.gather(*[_close(ws) for ws in sockets])
        # Drop this process's cross-process presence claims immediately on a
        # graceful shutdown, so a restart doesn't leave agents/visitors showing
        # online until their entries age out.
        for aid in list(self._agents.keys()):
            ws_presence.mark_agent(aid, False)
        for vid in list(self._visitors.keys()):
            ws_presence.mark_visitor(vid, False)
        self._visitors.clear()
        self._agents.clear()
        self._watching.clear()
        self._agent_watching.clear()
        self._visitor_connected_at.clear()
        self._visitor_ips.clear()
        self._socket_ip.clear()
        self._ip_counts.clear()

    # ── Helpers ──────────────────────────────────────────────────────────────

    # Presence helpers below union this process's own sockets with the
    # cross-process Redis registry (ws_presence) when a Redis backplane is
    # active, so online/offline indicators are correct under multi-worker. With
    # no Redis, ws_presence.* returns None and these fall back to the local
    # count — identical to single-process behaviour.

    def online_agents(self) -> list[int]:
        remote = ws_presence.online_agent_ids()
        if remote is None:
            return list(self._agents.keys())
        return sorted(remote | set(self._agents.keys()))

    def visitor_online(self, visitor_id: str) -> bool:
        if visitor_id in self._visitors:
            return True
        remote = ws_presence.visitor_online(visitor_id)
        return bool(remote)  # None → False (not seen anywhere)

    def agent_count(self) -> int:
        remote = ws_presence.online_agent_ids()
        if remote is None:
            return len(self._agents)
        return len(remote | set(self._agents.keys()))

    def visitor_count(self) -> int:
        remote = ws_presence.online_visitor_ids()
        if remote is None:
            return len(self._visitors)
        return len(remote | set(self._visitors.keys()))

    def live_visitors(self) -> dict:
        local = {vid: self._visitor_connected_at.get(vid, "") for vid in self._visitors}
        remote = ws_presence.live_visitors()
        if remote is None:
            return local
        # Local connected-at wins (this process saw them directly).
        merged = dict(remote)
        merged.update(local)
        return merged

    def local_presence_snapshot(self):
        """(agent_ids, [(visitor_id, connected_at)]) for THIS process's own
        sockets — what the heartbeat republishes to keep the Redis registry
        fresh. Local-only by construction (never consults Redis)."""
        agents = list(self._agents.keys())
        visitors = [(vid, self._visitor_connected_at.get(vid, "")) for vid in self._visitors]
        return agents, visitors


manager = ConnectionManager()
