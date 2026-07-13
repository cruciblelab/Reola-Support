"""Deferred (asyncio.create_task'd) reply senders shared by visitor_ws.py and
channels.py: a matched bot keyword rule, an AI auto-reply, or a matched
automation rule's auto_reply action all land here after a short delay, each
re-checking the conversation hasn't since been claimed by a human agent."""
from __future__ import annotations
import asyncio
from ...clock import utcnow
from ...database import Conversation, Message
from ...ai_handler import handle_ai_reply
from ...channels import registry as channel_registry
from ._base import manager, _msg_dict


async def _bot_rule_reply(conv: Conversation, match: dict):
    await asyncio.sleep(0.6)
    fresh = Conversation.get_by_id(conv.id)
    if fresh.status == "assigned":
        return
    updates = {"updated_at": utcnow()}
    if match.get("department_id"):
        updates["department_id"] = match["department_id"]
    Conversation.update(**updates).where(Conversation.id == conv.id).execute()

    msg = Message.create(
        conversation=conv,
        sender_type="bot",
        sender_id="bot",
        sender_name=match.get("bot_name") or "Bot",
        content=match["reply"],
    )
    payload = {
        "type": "message",
        "conversation_id": conv.id,
        "message": _msg_dict(msg),
    }
    await manager.send_to_visitor(conv.visitor_id, payload)
    await manager.broadcast_to_watchers(conv.id, {**payload, "visitor_name": conv.visitor_name})
    await manager.broadcast_to_agents_not_watching(conv.id, {**payload, "visitor_name": conv.visitor_name})


async def _ai_reply(conv: Conversation, trigger_msg: Message):
    await asyncio.sleep(1.2)
    # Re-check if agent took over while we waited
    fresh = Conversation.get_by_id(conv.id)
    if fresh.status == "assigned":
        return
    reply_text = await handle_ai_reply(conv, trigger_msg.content)
    if not reply_text:
        return
    msg = Message.create(
        conversation=conv,
        sender_type="bot",
        sender_name="Support Bot",
        content=reply_text,
    )
    payload = {
        "type": "message",
        "conversation_id": conv.id,
        "message": {
            "id": msg.id,
            "sender_type": "bot",
            "sender_name": "Support Bot",
            "content": reply_text,
            "file_url": "",
            "file_name": "",
            "created_at": msg.created_at.isoformat(),
        }
    }
    await manager.send_to_visitor(conv.visitor_id, payload)
    await manager.broadcast_to_watchers(conv.id, payload)


async def _automation_reply(conv: Conversation, reply: dict):
    """Sends a matched AutomationRule's auto_reply action text. Channel-aware
    like admin/conversations.py:send_message — a non-website conversation has
    no WS to push over, the message goes out via that channel's adapter
    instead."""
    await asyncio.sleep(0.6)
    fresh = Conversation.get_by_id(conv.id)
    if fresh.status == "assigned":
        return
    msg = Message.create(
        conversation=conv,
        sender_type="bot",
        sender_id="bot",
        sender_name="Automation",
        content=reply["text"],
    )
    Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()
    payload = {
        "type": "message",
        "conversation_id": conv.id,
        "message": _msg_dict(msg),
    }
    adapter = channel_registry.get(conv.channel)
    if adapter:
        external_id = conv.visitor_id.split(":", 1)[-1]
        await adapter.send_message(external_id, reply["text"], sender_name=msg.sender_name)
    else:
        await manager.send_to_visitor(conv.visitor_id, payload)
    await manager.broadcast_to_watchers(conv.id, {**payload, "visitor_name": conv.visitor_name})
    await manager.broadcast_to_agents_not_watching(conv.id, {**payload, "visitor_name": conv.visitor_name})
