"""Tests for @mention parsing (server/mentions.py) and its wiring into Notes
(server/routes/admin/conversations.py:create_note). The Notes admin routes
had zero prior test coverage, so basic CRUD is exercised here alongside the
new mention behaviour.
"""
import asyncio

import pytest
from fastapi import HTTPException

from server import database as db
from server import mentions
from server.routes.admin import conversations as conv_routes
from server.routes.admin._schemas import NoteCreate


def _clear_tables():
    db.Note.delete().execute()
    db.Conversation.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


# ── parse_mentions ────────────────────────────────────────────────────────────

def test_parse_mentions_matches_case_insensitively():
    a = db.Agent.create(username="Alice", password_hash="x")
    matched = mentions.parse_mentions("hey @alice can you check this", db.Agent.select())
    assert [m.id for m in matched] == [a.id]


def test_parse_mentions_ignores_unknown_handles():
    db.Agent.create(username="alice", password_hash="x")
    matched = mentions.parse_mentions("hey @bob check this", db.Agent.select())
    assert matched == []


def test_parse_mentions_dedups_repeated_mentions_of_same_agent():
    a = db.Agent.create(username="alice", password_hash="x")
    matched = mentions.parse_mentions("@alice @Alice @ALICE", db.Agent.select())
    assert [m.id for m in matched] == [a.id]


def test_parse_mentions_matches_multiple_distinct_agents():
    a = db.Agent.create(username="alice", password_hash="x")
    b = db.Agent.create(username="bob", password_hash="x")
    matched = mentions.parse_mentions("@alice and @bob please look", db.Agent.select())
    assert {m.id for m in matched} == {a.id, b.id}


def test_parse_mentions_no_at_tokens_returns_empty():
    db.Agent.create(username="alice", password_hash="x")
    assert mentions.parse_mentions("no mentions here", db.Agent.select()) == []


def test_parse_mentions_handles_empty_content():
    db.Agent.create(username="alice", password_hash="x")
    assert mentions.parse_mentions("", db.Agent.select()) == []
    assert mentions.parse_mentions(None, db.Agent.select()) == []


# ── notify_mentioned ──────────────────────────────────────────────────────────

def test_notify_mentioned_sends_to_each_mentioned_agent(monkeypatch):
    a = db.Agent.create(username="alice", password_hash="x")
    b = db.Agent.create(username="bob", password_hash="x")
    sent = []

    async def fake_send(agent_id, data):
        sent.append((agent_id, data))

    monkeypatch.setattr(mentions.manager, "send_to_agent", fake_send)

    async def run():
        await mentions.notify_mentioned(
            [a, b], conv_id=42, note_id=7, author_name="Carol", content="@alice @bob fyi",
        )

    asyncio.run(run())

    assert {s[0] for s in sent} == {a.id, b.id}
    for agent_id, data in sent:
        assert data["type"] == "mention"
        assert data["conversation_id"] == 42
        assert data["note_id"] == 7
        assert data["author_name"] == "Carol"
        assert data["content"] == "@alice @bob fyi"


def test_notify_mentioned_empty_list_sends_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(mentions.manager, "send_to_agent", lambda *a, **k: calls.append(1))
    asyncio.run(mentions.notify_mentioned([], conv_id=1, note_id=1, author_name="X", content=""))
    assert calls == []


def test_notify_mentioned_offline_agent_is_silently_skipped():
    # No monkeypatch: the real ws_manager has no connected socket for this
    # agent, so send_to_agent's own "not found -> return" path runs for real
    # and notify_mentioned must not raise.
    a = db.Agent.create(username="alice", password_hash="x")
    asyncio.run(mentions.notify_mentioned([a], conv_id=1, note_id=1, author_name="X", content="@alice"))


# ── Notes CRUD (no prior coverage) + create_note's mention wiring ────────────

def test_get_notes_empty_for_new_conversation():
    conv = db.Conversation.create(visitor_id="v_notes1", status="open")
    agent = db.Agent.create(username="n1", password_hash="x")
    assert conv_routes.get_notes(conv.id, agent=agent) == []


def test_get_notes_404_for_unknown_conversation():
    agent = db.Agent.create(username="n2", password_hash="x")
    with pytest.raises(HTTPException) as exc:
        conv_routes.get_notes(999999, agent=agent)
    assert exc.value.status_code == 404


def test_create_note_without_mention_returns_note_and_sends_nothing(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_notes2", status="open")
    author = db.Agent.create(username="erin", password_hash="x")
    sent = []

    async def fake_send(agent_id, data):
        sent.append((agent_id, data))

    monkeypatch.setattr(conv_routes.mentions.manager, "send_to_agent", fake_send)

    result = asyncio.run(conv_routes.create_note(conv.id, NoteCreate(content="just a plain note"), agent=author))

    assert result["content"] == "just a plain note"
    assert result["agent_name"] == author.username
    assert sent == []
    assert db.Note.select().where(db.Note.conversation == conv).count() == 1


def test_create_note_with_mention_notifies_target_agent(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_notes3", status="open")
    author = db.Agent.create(username="carol", password_hash="x", display_name="Carol C")
    target = db.Agent.create(username="dave", password_hash="x")
    sent = []

    async def fake_send(agent_id, data):
        sent.append((agent_id, data))

    monkeypatch.setattr(conv_routes.mentions.manager, "send_to_agent", fake_send)

    result = asyncio.run(
        conv_routes.create_note(conv.id, NoteCreate(content="@dave please take a look"), agent=author)
    )

    assert len(sent) == 1
    agent_id, data = sent[0]
    assert agent_id == target.id
    assert data["type"] == "mention"
    assert data["conversation_id"] == conv.id
    assert data["note_id"] == result["id"]
    assert data["author_name"] == "Carol C"
    assert data["content"] == "@dave please take a look"


def test_create_note_404_for_unknown_conversation():
    agent = db.Agent.create(username="n3", password_hash="x")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(conv_routes.create_note(999999, NoteCreate(content="hi"), agent=agent))
    assert exc.value.status_code == 404


def test_delete_note_removes_row():
    conv = db.Conversation.create(visitor_id="v_notes4", status="open")
    agent = db.Agent.create(username="n4", password_hash="x")
    n = db.Note.create(conversation=conv, agent=agent, agent_name=agent.username, content="bye")
    conv_routes.delete_note(conv.id, n.id, agent=agent)
    assert db.Note.get_or_none(db.Note.id == n.id) is None
