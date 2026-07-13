"""Agent-side WebSocket: online/offline presence broadcasts (including the
per-assignment targeted signals) and the watch/unwatch/typing action loop."""
from __future__ import annotations
import json
from fastapi import WebSocket, WebSocketDisconnect
from ...database import Conversation, Message, Agent
from ...auth import verify_ws_token
from ._base import router, manager


@router.websocket("/ws/agent/{token}")
async def agent_ws(ws: WebSocket, token: str):
    """Agent WebSocket served under /ws/ so existing nginx upgrade rules apply."""
    agent = verify_ws_token(token)
    if not agent:
        await ws.close(code=4001)
        return

    await manager.connect_agent(agent.id, ws)
    Agent.update(is_online=True).where(Agent.id == agent.id).execute()
    await manager.broadcast_to_agents({"type": "agent_online", "agent_id": agent.id})
    if manager.agent_count() == 1:
        # First agent of the bunch just came online — let every connected
        # visitor know, since the widget currently only listens for this
        # over the agent socket and visitors never actually received it.
        await manager.broadcast_to_visitors({"type": "agent_online"})
    # Targeted signal, additive to the broadcast above: a visitor whose
    # conversation is durably assigned to THIS agent (Conversation.assigned_to)
    # learns specifically that their own agent is back, not just "someone is
    # online" — useful once other agents were already online and the global
    # 0->1 broadcast above never fired.
    for c in Conversation.select().where(
        Conversation.assigned_to == agent.id, Conversation.status == "assigned"
    ):
        await manager.send_to_visitor(c.visitor_id, {"type": "assigned_agent_online"})

    try:
        while True:
            raw = await ws.receive_text()
            data = json.loads(raw)
            action = data.get("action")

            if action == "watch":
                manager.watch(agent.id, int(data["conversation_id"]))
                conv_obj = Conversation.get_or_none(Conversation.id == int(data["conversation_id"]))
                if conv_obj:
                    updated = (Message.update(is_read=True)
                               .where(Message.conversation == conv_obj,
                                      Message.sender_type == "visitor",
                                      Message.is_read == False)
                               .execute())
                    if updated > 0:
                        await manager.send_to_visitor(conv_obj.visitor_id, {"type": "messages_read"})
                        # Tell every connected agent this conversation is now
                        # read — otherwise their conv-list badge (and the local
                        # `convs` cache behind it) stays stale until they
                        # manually reload, even though the DB is already
                        # correct and only the agent who opened it sees 0.
                        await manager.broadcast_to_agents({
                            "type": "conversation_read",
                            "conversation_id": conv_obj.id,
                        })
            elif action == "unwatch":
                manager.unwatch(agent.id, int(data["conversation_id"]))
            elif action == "typing":
                conv_id = int(data.get("conversation_id", 0))
                conv = Conversation.get_or_none(Conversation.id == conv_id)
                if conv:
                    await manager.send_to_visitor(conv.visitor_id, {
                        "type": "agent_typing",
                        "agent_name": agent.display_name or agent.username,
                    })

    except WebSocketDisconnect:
        manager.disconnect_agent(agent.id)
        Agent.update(is_online=False).where(Agent.id == agent.id).execute()
        await manager.broadcast_to_agents({"type": "agent_offline", "agent_id": agent.id})
        if manager.agent_count() == 0:
            # No agents left at all — tell every connected visitor so their
            # widget can stop implying someone is about to reply.
            await manager.broadcast_to_visitors({"type": "agent_offline"})
        # Targeted signal, additive to the broadcast above: a visitor whose
        # conversation is durably assigned to THIS agent learns their own
        # agent specifically went offline, even while other agents remain
        # online (so the global all-offline broadcast above stays silent).
        for c in Conversation.select().where(
            Conversation.assigned_to == agent.id, Conversation.status == "assigned"
        ):
            await manager.send_to_visitor(c.visitor_id, {"type": "assigned_agent_offline"})
