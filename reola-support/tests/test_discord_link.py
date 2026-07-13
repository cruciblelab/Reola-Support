"""Tests for Discord account linking (server/discord_link.py, the
/profile/discord-link/* admin routes) and the /link + /blacklist slash
commands (server/routes/chat/discord_interactions.py), including
authorization gating and ban enforcement at ticket-open time and Gateway
message ingestion."""
import asyncio
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from fastapi import HTTPException

from server import database as db
from server import discord_channel, discord_link, ratelimit
from server.routes.admin import auth as auth_routes
from server.routes.chat import discord_interactions as di


def _clear_tables():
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


_PRIVATE_KEY = Ed25519PrivateKey.generate()
_PUBLIC_HEX = _PRIVATE_KEY.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def _configure():
    discord_channel.save_settings(
        token="fake-bot-token", app_id="app123", pub_key=_PUBLIC_HEX,
        gid="guild456", enabled=True)


def _agent(username="alice", perms=None, role="agent", active=True):
    return db.Agent.create(
        username=username, password_hash="x", role=role, is_active=active,
        permissions=json.dumps(perms or []))


def _command_payload(name, uid="42", options=None, resolved_users=None):
    return {
        "type": 2, "token": "tok",
        "member": {"user": {"id": uid, "username": "zed", "global_name": "Zed"}, "roles": []},
        "data": {"name": name, "options": options or [], "resolved": {"users": resolved_users or {}}},
    }


def _blacklist_payload(sub_name, uid="42", target="999", reason=None):
    sub_opts = [{"name": "user", "value": target}]
    if reason is not None:
        sub_opts.append({"name": "reason", "value": reason})
    return _command_payload("blacklist", uid=uid,
                            options=[{"name": sub_name, "options": sub_opts}])


# ── discord_link.py ─────────────────────────────────────────────────────────

def test_generate_code_is_unique_per_call():
    a = _agent()
    c1 = discord_link.generate_link_code(a)
    c2 = discord_link.generate_link_code(a)
    assert c1 != c2


def test_generating_new_code_invalidates_old_one():
    a = _agent()
    old = discord_link.generate_link_code(a)
    discord_link.generate_link_code(a)
    assert discord_link.consume_link_code(old) is None


def test_consume_unknown_code_returns_none():
    assert discord_link.consume_link_code("NOPE-NOPE") is None


def test_consume_is_single_use():
    a = _agent()
    code = discord_link.generate_link_code(a)
    assert discord_link.consume_link_code(code).id == a.id
    assert discord_link.consume_link_code(code) is None


def test_consume_expired_code_returns_none(monkeypatch):
    import datetime
    a = _agent()
    code = discord_link.generate_link_code(a)
    # Push the row's created_at into the past beyond the 10-minute TTL.
    row = db.DiscordLinkCode.get(db.DiscordLinkCode.code == code)
    from server.clock import utcnow
    db.DiscordLinkCode.update(created_at=utcnow() - datetime.timedelta(minutes=11)).where(
        db.DiscordLinkCode.id == row.id).execute()
    assert discord_link.consume_link_code(code) is None


def test_consume_code_case_and_whitespace_insensitive():
    a = _agent()
    code = discord_link.generate_link_code(a)
    assert discord_link.consume_link_code(f"  {code.lower()}  ").id == a.id


# ── /profile/discord-link/* admin routes ────────────────────────────────────

def test_start_link_returns_code():
    a = _agent()
    res = auth_routes.start_discord_link(agent=a)
    assert res["expires_in_seconds"] == 600
    assert discord_link.consume_link_code(res["code"]).id == a.id


def test_remove_discord_link_clears_field():
    a = _agent()
    db.Agent.update(discord_user_id="123").where(db.Agent.id == a.id).execute()
    auth_routes.remove_discord_link(agent=db.Agent.get_by_id(a.id))
    assert db.Agent.get_by_id(a.id).discord_user_id == ""


def test_admin_force_unlink_another_agent():
    admin = _agent(username="admin1", role="admin")
    target = _agent(username="bob")
    db.Agent.update(discord_user_id="555").where(db.Agent.id == target.id).execute()
    auth_routes.admin_remove_discord_link(target.id, admin=admin)
    assert db.Agent.get_by_id(target.id).discord_user_id == ""


def test_admin_force_unlink_unknown_agent_404():
    admin = _agent(username="admin1", role="admin")
    with pytest.raises(HTTPException) as exc:
        auth_routes.admin_remove_discord_link(999999, admin=admin)
    assert exc.value.status_code == 404


def test_profile_includes_discord_user_id():
    a = _agent()
    db.Agent.update(discord_user_id="777").where(db.Agent.id == a.id).execute()
    data = auth_routes.get_profile(agent=db.Agent.get_by_id(a.id))
    assert data["discord_user_id"] == "777"


# ── /link slash command ──────────────────────────────────────────────────────

def test_link_command_success():
    a = _agent()
    code = discord_link.generate_link_code(a)
    payload = _command_payload("link", uid="42", options=[{"name": "code", "value": code}])
    res = asyncio.run(di._handle_link_command(payload))
    assert "Linked" in res["data"]["content"]
    assert db.Agent.get_by_id(a.id).discord_user_id == "42"


def test_link_command_invalid_code():
    payload = _command_payload("link", options=[{"name": "code", "value": "BOGUS-CODE"}])
    res = asyncio.run(di._handle_link_command(payload))
    assert "invalid or has expired" in res["data"]["content"]


def test_link_command_rejects_hijack_of_already_linked_discord_id():
    a1 = _agent(username="alice")
    a2 = _agent(username="bob")
    db.Agent.update(discord_user_id="42").where(db.Agent.id == a1.id).execute()
    code = discord_link.generate_link_code(a2)
    payload = _command_payload("link", uid="42", options=[{"name": "code", "value": code}])
    res = asyncio.run(di._handle_link_command(payload))
    assert "already linked to a different" in res["data"]["content"]
    assert db.Agent.get_by_id(a2.id).discord_user_id == ""


def test_link_command_relink_same_agent_ok():
    a = _agent()
    db.Agent.update(discord_user_id="42").where(db.Agent.id == a.id).execute()
    code = discord_link.generate_link_code(a)
    payload = _command_payload("link", uid="42", options=[{"name": "code", "value": code}])
    res = asyncio.run(di._handle_link_command(payload))
    assert "Linked" in res["data"]["content"]


# ── authorization gating ─────────────────────────────────────────────────────

def test_authorized_agent_unlinked_denied():
    payload = _command_payload("blacklist", uid="999")
    agent, err = di._authorized_agent(payload, required_permission="manage_blacklist")
    assert agent is None
    assert "isn't linked" in err


def test_authorized_agent_lacks_permission_denied():
    a = _agent(perms=["manage_tags"])
    db.Agent.update(discord_user_id="42").where(db.Agent.id == a.id).execute()
    payload = _command_payload("blacklist", uid="42")
    agent, err = di._authorized_agent(payload, required_permission="manage_blacklist")
    assert agent is None
    assert "permission" in err


def test_authorized_agent_admin_bypasses_permission_check():
    a = _agent(role="admin")
    db.Agent.update(discord_user_id="42").where(db.Agent.id == a.id).execute()
    payload = _command_payload("blacklist", uid="42")
    agent, err = di._authorized_agent(payload, required_permission="manage_blacklist")
    assert agent is not None and err == ""


def test_authorized_agent_deactivated_denied():
    a = _agent(perms=["manage_blacklist"], active=False)
    db.Agent.update(discord_user_id="42").where(db.Agent.id == a.id).execute()
    payload = _command_payload("blacklist", uid="42")
    agent, err = di._authorized_agent(payload, required_permission="manage_blacklist")
    assert agent is None
    assert "deactivated" in err


# ── /blacklist add/remove/list ───────────────────────────────────────────────

def _authorized_uid():
    a = _agent(perms=["manage_blacklist"])
    db.Agent.update(discord_user_id="1").where(db.Agent.id == a.id).execute()
    return a


def test_blacklist_add_creates_row_and_denies_repeat():
    _authorized_uid()
    payload = _blacklist_payload("add", uid="1", target="999", reason="spamming")
    sub = payload["data"]["options"][0]
    res = asyncio.run(di._handle_blacklist_add(payload, sub))
    assert "Blocked" in res["data"]["content"]
    row = db.BlacklistedIP.get(db.BlacklistedIP.ip == "discord:999")
    assert row.kind == "visitor" and row.reason == "spamming"

    res2 = asyncio.run(di._handle_blacklist_add(payload, sub))
    assert "already blocked" in res2["data"]["content"]


def test_blacklist_add_closes_open_ticket():
    _authorized_uid()
    contact = db.Contact.create(name="Target")
    conv = db.Conversation.create(
        visitor_id="discord:999", status="open", channel="discord", contact=contact,
        discord_channel_id="chan1", discord_webhook_id="wh", discord_webhook_token="tok")
    payload = _blacklist_payload("add", uid="1", target="999")
    sub = payload["data"]["options"][0]
    asyncio.run(di._handle_blacklist_add(payload, sub))
    assert db.Conversation.get_by_id(conv.id).status == "closed"


def test_blacklist_add_denied_without_permission():
    _agent(perms=[])  # no manage_blacklist, not linked either
    payload = _blacklist_payload("add", uid="999", target="42")
    sub = payload["data"]["options"][0]
    res = asyncio.run(di._handle_blacklist_add(payload, sub))
    assert "🚫" in res["data"]["content"]
    assert db.BlacklistedIP.select().count() == 0


def test_blacklist_remove_deletes_row():
    _authorized_uid()
    db.BlacklistedIP.create(ip="discord:999", kind="visitor", reason="x")
    payload = _blacklist_payload("remove", uid="1", target="999")
    sub = payload["data"]["options"][0]
    res = asyncio.run(di._handle_blacklist_remove(payload, sub))
    assert "Unblocked" in res["data"]["content"]
    assert db.BlacklistedIP.select().where(db.BlacklistedIP.ip == "discord:999").count() == 0


def test_blacklist_remove_not_blocked():
    _authorized_uid()
    payload = _blacklist_payload("remove", uid="1", target="999")
    sub = payload["data"]["options"][0]
    res = asyncio.run(di._handle_blacklist_remove(payload, sub))
    assert "isn't currently blocked" in res["data"]["content"]


def test_blacklist_list_empty():
    _authorized_uid()
    payload = _command_payload("blacklist", uid="1")
    res = asyncio.run(di._handle_blacklist_list(payload))
    assert "No Discord users" in res["data"]["content"]


def test_blacklist_list_shows_entries_and_ignores_non_discord_bans():
    _authorized_uid()
    db.BlacklistedIP.create(ip="discord:111", kind="visitor", reason="abuse")
    db.BlacklistedIP.create(ip="1.2.3.4", kind="ip", reason="scraper")  # not Discord — excluded
    payload = _command_payload("blacklist", uid="1")
    res = asyncio.run(di._handle_blacklist_list(payload))
    content = res["data"]["content"]
    assert "<@111>" in content and "abuse" in content
    assert "1.2.3.4" not in content


# ── ban enforcement at ticket-open time ─────────────────────────────────────

def test_ticket_button_click_blocked_for_banned_user():
    _configure()
    db.BlacklistedIP.create(ip="discord:42", kind="visitor", reason="banned reason")
    payload = {"type": 3, "token": "tok",
              "member": {"user": {"id": "42", "username": "z"}, "roles": []},
              "data": {"custom_id": di.BUTTON_ID}}
    body = json.dumps(payload).encode()
    from fastapi.testclient import TestClient
    import server.main as m
    ts = "1700000000"
    sig = _PRIVATE_KEY.sign(ts.encode() + body).hex()
    resp = TestClient(m.app).post("/api/discord/interactions", content=body,
                                  headers={"Content-Type": "application/json",
                                          "X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts})
    assert resp.status_code == 200
    data = resp.json()
    assert data["type"] == 4  # direct ephemeral message, not the modal (type 9)
    assert "banned reason" in data["data"]["content"]


def test_create_ticket_inner_blocked_for_banned_user(monkeypatch):
    _configure()
    db.BlacklistedIP.create(ip="discord:42", kind="visitor", reason="")
    edits = []

    async def fake_edit(app_id, token, content):
        edits.append(content)

    monkeypatch.setattr(di, "_edit_deferred", fake_edit)
    payload = {
        "token": "tok",
        "member": {"user": {"id": "42", "username": "z", "global_name": "Z"}, "roles": []},
        "data": {"components": [
            {"components": [{"custom_id": "name", "value": "Z"}]},
            {"components": [{"custom_id": "email", "value": ""}]},
            {"components": [{"custom_id": "issue", "value": ""}]},
        ]},
    }
    asyncio.run(di._create_ticket_inner(payload))
    assert edits and "not able to open a ticket" in edits[0]
    assert db.Conversation.select().where(db.Conversation.visitor_id == "discord:42").count() == 0


def test_gateway_message_dropped_for_banned_visitor():
    _configure()
    contact = db.Contact.create(name="Banned")
    conv = db.Conversation.create(
        visitor_id="discord:42", status="open", channel="discord", contact=contact,
        discord_channel_id="chan1", discord_webhook_id="wh", discord_webhook_token="tok")
    db.BlacklistedIP.create(ip="discord:42", kind="visitor", reason="")
    event = {
        "id": "m1", "channel_id": "chan1", "content": "hello",
        "attachments": [], "author": {"id": "42", "username": "z", "bot": False},
    }
    asyncio.run(discord_channel._handle_message_create(event))
    assert db.Message.select().where(db.Message.conversation == conv.id).count() == 0
