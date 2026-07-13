"""Tests for Discord Phase 1: /whoami, /ticket-close, /ticket-assign, and
ticket transcript archiving (server/discord_transcripts.py + its wiring
into the generic panel close route, the blacklist auto-close, and the new
/ticket-close command)."""
import asyncio
import json

import pytest

from server import database as db
from server import discord_channel, discord_transcripts, ratelimit
from server.routes.admin import conversations as conv_routes
from server.routes.admin._schemas import CloseRequest
from server.routes.chat import discord_interactions as di


def _clear_tables():
    db.TicketTranscript.delete().execute()
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.ContactIdentity.delete().execute()
    db.Contact.delete().execute()
    db.DiscordLinkCode.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()
    db.BlacklistedIP.delete().execute()
    db.Setting.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    ratelimit._store.clear()
    yield
    _clear_tables()
    ratelimit._store.clear()


def _agent(username="alice", perms=None, role="agent", discord_uid=""):
    return db.Agent.create(
        username=username, password_hash="x", role=role,
        permissions=json.dumps(perms or []), discord_user_id=discord_uid)


def _ticket(visitor_uid="42", channel_id="chan1", status="open"):
    contact = db.Contact.create(name="Zed")
    db.ContactIdentity.create(contact=contact, visitor_id=f"discord:{visitor_uid}", channel="discord")
    return db.Conversation.create(
        visitor_id=f"discord:{visitor_uid}", visitor_name="Zed", status=status,
        channel="discord", contact=contact, discord_channel_id=channel_id,
        discord_webhook_id="wh", discord_webhook_token="tok")


def _cmd_payload(name, uid="1", channel_id="chan1", options=None):
    return {
        "type": 2, "token": "tok", "channel_id": channel_id,
        "member": {"user": {"id": uid, "username": "u" + uid}, "roles": []},
        "data": {"name": name, "options": options or []},
    }


# ── discord_transcripts.py ──────────────────────────────────────────────────

def test_generate_transcript_text_includes_messages_in_order():
    conv = _ticket()
    db.Message.create(conversation=conv, sender_type="visitor", sender_name="Zed", content="hello")
    db.Message.create(conversation=conv, sender_type="agent", sender_name="Alice", content="hi there")
    text = discord_transcripts.generate_transcript_text(conv)
    assert text.index("hello") < text.index("hi there")
    assert "Zed" in text and "chan1" in text


def test_generate_transcript_text_notes_attachments():
    conv = _ticket()
    db.Message.create(conversation=conv, sender_type="visitor", sender_name="Zed",
                      content="see this", file_url="https://cdn.discordapp.com/x.png", file_name="x.png")
    text = discord_transcripts.generate_transcript_text(conv)
    assert "attachment: x.png" in text


def test_archive_transcript_noop_for_non_discord_conversation():
    conv = db.Conversation.create(visitor_id="telegram:1", channel="telegram", status="closed")
    result = discord_transcripts.archive_transcript(conv)
    assert result is None
    assert db.TicketTranscript.select().count() == 0


def test_archive_transcript_creates_row_with_message_count():
    conv = _ticket(status="closed")
    db.Message.create(conversation=conv, sender_type="visitor", sender_name="Zed", content="hi")
    db.Message.create(conversation=conv, sender_type="agent", sender_name="Alice", content="hello back")
    t = discord_transcripts.archive_transcript(conv)
    assert t is not None
    assert t.message_count == 2
    assert t.visitor_name == "Zed"
    assert t.discord_channel_id == "chan1"


def test_archive_transcript_allows_multiple_snapshots_per_conversation():
    conv = _ticket(status="closed")
    t1 = discord_transcripts.archive_transcript(conv)
    t2 = discord_transcripts.archive_transcript(conv)
    assert t1.id != t2.id
    assert db.TicketTranscript.select().where(db.TicketTranscript.conversation == conv.id).count() == 2


# ── transcript wiring: generic panel close route ────────────────────────────

def test_panel_close_archives_transcript_for_discord_conversation():
    agent = _agent()
    conv = _ticket()
    db.Message.create(conversation=conv, sender_type="visitor", sender_name="Zed", content="help")
    asyncio.run(conv_routes.close_conversation(CloseRequest(conversation_id=conv.id, send_rating=False), agent=agent))
    assert db.TicketTranscript.select().where(db.TicketTranscript.conversation == conv.id).count() == 1


def test_panel_close_does_not_archive_for_non_discord_conversation():
    agent = _agent()
    conv = db.Conversation.create(visitor_id="telegram:1", channel="telegram", status="open")
    asyncio.run(conv_routes.close_conversation(CloseRequest(conversation_id=conv.id, send_rating=False), agent=agent))
    assert db.TicketTranscript.select().count() == 0


# ── /whoami ──────────────────────────────────────────────────────────────────

def test_whoami_unlinked():
    payload = _cmd_payload("whoami", uid="999")
    res = asyncio.run(di._handle_whoami(payload))
    assert "isn't linked" in res["data"]["content"]


def test_whoami_linked_shows_permissions():
    _agent(username="alice", perms=["manage_tags"], discord_uid="1")
    payload = _cmd_payload("whoami", uid="1")
    res = asyncio.run(di._handle_whoami(payload))
    content = res["data"]["content"]
    assert "alice" in content and "manage_tags" in content


def test_whoami_admin_shows_all_permissions_label():
    _agent(username="root", role="admin", discord_uid="1")
    payload = _cmd_payload("whoami", uid="1")
    res = asyncio.run(di._handle_whoami(payload))
    assert "all permissions" in res["data"]["content"]


# ── /ticket-close ────────────────────────────────────────────────────────────

def test_ticket_close_requires_linked_agent():
    _ticket()
    payload = _cmd_payload("ticket-close", uid="999", channel_id="chan1")
    res = asyncio.run(di._handle_ticket_close(payload))
    assert "🚫" in res["data"]["content"]


def test_ticket_close_requires_ticket_channel():
    _agent(discord_uid="1")
    payload = _cmd_payload("ticket-close", uid="1", channel_id="not-a-ticket")
    res = asyncio.run(di._handle_ticket_close(payload))
    assert "isn't a support ticket" in res["data"]["content"]


def test_ticket_close_closes_and_archives(monkeypatch):
    _agent(username="alice", discord_uid="1")
    conv = _ticket(channel_id="chan1")
    posted = []

    async def fake_post(channel_id, payload):
        posted.append((channel_id, payload))
        return {"id": "m1"}

    monkeypatch.setattr(discord_channel, "post_channel_message", fake_post)
    payload = _cmd_payload("ticket-close", uid="1", channel_id="chan1")
    res = asyncio.run(di._handle_ticket_close(payload))
    assert "closed" in res["data"]["content"].lower()
    assert db.Conversation.get_by_id(conv.id).status == "closed"
    assert db.TicketTranscript.select().where(db.TicketTranscript.conversation == conv.id).count() == 1
    assert posted and "alice" in posted[0][1]["content"]


def test_ticket_close_already_closed():
    _agent(discord_uid="1")
    _ticket(channel_id="chan1", status="closed")
    payload = _cmd_payload("ticket-close", uid="1", channel_id="chan1")
    res = asyncio.run(di._handle_ticket_close(payload))
    assert "already closed" in res["data"]["content"]


# ── /ticket-assign ───────────────────────────────────────────────────────────

def test_ticket_assign_to_self_when_no_target(monkeypatch):
    agent = _agent(username="alice", discord_uid="1")
    conv = _ticket(channel_id="chan1")
    monkeypatch.setattr(discord_channel, "post_channel_message", _noop_post)
    payload = _cmd_payload("ticket-assign", uid="1", channel_id="chan1")
    res = asyncio.run(di._handle_ticket_assign(payload, payload["data"]))
    assert "alice" in res["data"]["content"]
    assert db.Conversation.get_by_id(conv.id).assigned_to_id == agent.id


def test_ticket_assign_to_named_agent(monkeypatch):
    _agent(username="alice", discord_uid="1")
    bob = _agent(username="bob")
    conv = _ticket(channel_id="chan1")
    monkeypatch.setattr(discord_channel, "post_channel_message", _noop_post)
    payload = _cmd_payload("ticket-assign", uid="1", channel_id="chan1",
                           options=[{"name": "agent", "value": "bob"}])
    res = asyncio.run(di._handle_ticket_assign(payload, payload["data"]))
    assert "bob" in res["data"]["content"]
    assert db.Conversation.get_by_id(conv.id).assigned_to_id == bob.id


def test_ticket_assign_unknown_username(monkeypatch):
    _agent(username="alice", discord_uid="1")
    _ticket(channel_id="chan1")
    monkeypatch.setattr(discord_channel, "post_channel_message", _noop_post)
    payload = _cmd_payload("ticket-assign", uid="1", channel_id="chan1",
                           options=[{"name": "agent", "value": "nobody"}])
    res = asyncio.run(di._handle_ticket_assign(payload, payload["data"]))
    assert "No agent found" in res["data"]["content"]


def test_ticket_assign_requires_ticket_channel():
    _agent(discord_uid="1")
    payload = _cmd_payload("ticket-assign", uid="1", channel_id="not-a-ticket")
    res = asyncio.run(di._handle_ticket_assign(payload, payload["data"]))
    assert "isn't a support ticket" in res["data"]["content"]


async def _noop_post(channel_id, payload):
    return {"id": "m1"}


# ── dispatch wiring ──────────────────────────────────────────────────────────

def test_slash_commands_list_includes_new_commands():
    names = {c["name"] for c in discord_channel.SLASH_COMMANDS}
    assert {"whoami", "ticket-close", "ticket-assign"}.issubset(names)
