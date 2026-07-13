"""Tests for the Discord ticket bridge: settings encryption, Ed25519
interaction signatures, the bounded 429-retry REST wrapper, the adapter's
webhook-targeted outbound send, the Interactions endpoint (PING handshake,
signature rejection, button→modal, modal→ticket incl. the no-email-merge
policy and the one-open-ticket guard), redis_bus.refresh_lock semantics,
and the Gateway handler's attachment mapping + empty-content
intent-detection counter."""
import asyncio
import json

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient

from server import database as db
from server import discord_channel, ratelimit, redis_bus
from server.channels import registry as channel_registry
from server.channels.discord import DiscordAdapter
from server.routes.chat import discord_interactions as di
import server.main as m


def _clear_tables():
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.ContactIdentity.delete().execute()
    db.Contact.delete().execute()
    db.DiscordLinkCode.delete().execute()
    db.Agent.delete().execute()
    db.BlacklistedIP.delete().execute()
    db.Setting.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    ratelimit._store.clear()
    discord_channel.STATUS.update(
        connected=False, last_error="", last_ready_at=None,
        content_intent_suspected_missing=False)
    discord_channel._empty_content_streak = 0
    discord_channel.invalidate_roles_cache()
    yield
    _clear_tables()
    ratelimit._store.clear()


# One signing keypair for the whole module — what the Discord app's
# "Public Key" field would hold, hex-encoded.
_PRIVATE_KEY = Ed25519PrivateKey.generate()
_PUBLIC_HEX = _PRIVATE_KEY.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def _configure(enabled=True):
    discord_channel.save_settings(
        token="fake-bot-token", app_id="app123", pub_key=_PUBLIC_HEX,
        gid="guild456", enabled=enabled)


def _sign(body: bytes, timestamp: str = "1700000000") -> dict:
    sig = _PRIVATE_KEY.sign(timestamp.encode() + body).hex()
    return {"X-Signature-Ed25519": sig, "X-Signature-Timestamp": timestamp}


# ── settings ────────────────────────────────────────────────────────────────

def test_bot_token_encrypted_at_rest():
    _configure()
    raw = db.Setting.get(db.Setting.key == "discord_bot_token").value
    assert raw.startswith("enc:v1:")
    assert discord_channel.bot_token() == "fake-bot-token"


def test_save_settings_blank_token_keeps_stored_one():
    _configure()
    discord_channel.save_settings(token="", app_id="app123", pub_key=_PUBLIC_HEX,
                                  gid="guild456", enabled=True)
    assert discord_channel.bot_token() == "fake-bot-token"


def test_is_enabled_requires_token_and_guild():
    assert discord_channel.is_enabled() is False
    _configure(enabled=True)
    assert discord_channel.is_enabled() is True
    _configure(enabled=False)
    assert discord_channel.is_enabled() is False


# ── Ed25519 signature ───────────────────────────────────────────────────────

def test_signature_valid():
    _configure()
    body = b'{"type": 1}'
    assert discord_channel.verify_interaction_signature(_sign(body), body) is True


def test_signature_tampered_body_rejected():
    _configure()
    headers = _sign(b'{"type": 1}')
    assert discord_channel.verify_interaction_signature(headers, b'{"type": 2}') is False


def test_signature_missing_headers_rejected():
    _configure()
    assert discord_channel.verify_interaction_signature({}, b"{}") is False


def test_signature_no_configured_key_rejected():
    body = b"{}"
    assert discord_channel.verify_interaction_signature(_sign(body), body) is False


# ── 429 retry wrapper ───────────────────────────────────────────────────────

def test_discord_request_retries_429_then_succeeds(monkeypatch):
    calls = []

    async def fake_request(self, method, url, json=None, headers=None):
        calls.append(url)
        if len(calls) < 3:
            return httpx.Response(429, json={"retry_after": 0.01},
                                  request=httpx.Request(method, url))
        return httpx.Response(200, json={"ok": True}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    resp = asyncio.run(discord_channel._discord_request("GET", "/users/@me", token="t"))
    assert resp.status_code == 200
    assert len(calls) == 3


def test_discord_request_gives_up_after_three_429s(monkeypatch):
    calls = []

    async def fake_request(self, method, url, json=None, headers=None):
        calls.append(url)
        return httpx.Response(429, json={"retry_after": 0.01},
                              request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    resp = asyncio.run(discord_channel._discord_request("GET", "/users/@me", token="t"))
    assert resp.status_code == 429
    assert len(calls) == 3  # bounded — never an unbounded retry loop


# ── adapter outbound ────────────────────────────────────────────────────────

def test_adapter_registered():
    assert channel_registry.get("discord") is not None
    assert channel_registry.get("discord").channel_key == "discord"


def test_send_message_targets_conversation_webhook_with_agent_name(monkeypatch):
    _configure()
    db.Conversation.create(
        visitor_id="discord:777", status="open", channel="discord",
        discord_channel_id="chan1", discord_webhook_id="wh1", discord_webhook_token="tok1")
    sent = {}

    async def fake_execute(webhook_id, webhook_token, *, content, username):
        sent.update(webhook_id=webhook_id, webhook_token=webhook_token,
                    content=content, username=username)
        return True

    monkeypatch.setattr(discord_channel, "execute_webhook", fake_execute)
    ok = asyncio.run(DiscordAdapter().send_message("777", "hello there", sender_name="Alice"))
    assert ok is True
    assert sent == {"webhook_id": "wh1", "webhook_token": "tok1",
                    "content": "hello there", "username": "Alice"}


def test_send_message_no_open_conversation_returns_false():
    _configure()
    ok = asyncio.run(DiscordAdapter().send_message("nobody", "hi", sender_name="A"))
    assert ok is False


# ── Interactions endpoint ───────────────────────────────────────────────────

def _post_interaction(payload: dict, sign=True):
    body = json.dumps(payload).encode()
    headers = _sign(body) if sign else {}
    client = TestClient(m.app)
    return client.post("/api/discord/interactions", content=body,
                       headers={**headers, "Content-Type": "application/json"})


def test_interactions_ping_pong():
    _configure()
    resp = _post_interaction({"type": 1})
    assert resp.status_code == 200
    assert resp.json() == {"type": 1}


def test_interactions_unsigned_rejected_401():
    _configure()
    resp = _post_interaction({"type": 1}, sign=False)
    assert resp.status_code == 401


def test_interactions_button_click_opens_modal(monkeypatch):
    _configure()
    resp = _post_interaction({"type": 3, "data": {"custom_id": di.BUTTON_ID}})
    assert resp.status_code == 200
    data = resp.json()
    assert data["type"] == 9  # MODAL
    assert data["data"]["custom_id"] == di.MODAL_ID


def _modal_submit_payload(uid="42", name="Zed", email="zed@example.com", issue="It broke"):
    return {
        "type": 5,
        "token": "interaction-token",
        "member": {"user": {"id": uid, "username": "zed", "global_name": "Zed G",
                            "avatar": "abc123"},
                   "roles": ["r1"]},
        "data": {
            "custom_id": di.MODAL_ID,
            "components": [
                {"components": [{"custom_id": "name", "value": name}]},
                {"components": [{"custom_id": "email", "value": email}]},
                {"components": [{"custom_id": "issue", "value": issue}]},
            ],
        },
    }


@pytest.fixture
def _fake_discord_rest(monkeypatch):
    """Stub every REST side effect _create_ticket performs."""
    state = {"edits": [], "messages": []}

    async def fake_create_channel(*, name, user_id, topic=""):
        return {"id": "chan-new"}

    async def fake_create_webhook(channel_id, name):
        return {"id": "wh-new", "token": "wh-tok"}

    async def fake_edit(app_id, token, content):
        state["edits"].append(content)

    async def fake_post(channel_id, payload):
        state["messages"].append((channel_id, payload))
        return {"id": "msg1"}

    async def fake_roles():
        return {"r1": "Moderator"}

    monkeypatch.setattr(discord_channel, "create_ticket_channel", fake_create_channel)
    monkeypatch.setattr(discord_channel, "create_channel_webhook", fake_create_webhook)
    monkeypatch.setattr(discord_channel, "post_channel_message", fake_post)
    monkeypatch.setattr(discord_channel, "get_guild_roles", fake_roles)
    monkeypatch.setattr(di, "_edit_deferred", fake_edit)
    return state


def test_modal_submit_creates_ticket(monkeypatch, _fake_discord_rest):
    _configure()
    asyncio.run(di._create_ticket(_modal_submit_payload()))

    conv = db.Conversation.get(db.Conversation.visitor_id == "discord:42")
    assert conv.channel == "discord"
    assert conv.discord_channel_id == "chan-new"
    assert conv.discord_webhook_id == "wh-new"
    assert conv.visitor_name == "Zed"
    # first message = the modal's issue text
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "It broke"
    assert msg.sender_type == "visitor"
    # contact created + enriched (roles resolved to names, avatar URL built)
    contact = db.Contact.get_by_id(conv.contact_id)
    assert contact.name == "Zed"
    assert contact.email == "zed@example.com"
    assert json.loads(contact.discord_roles_json) == ["Moderator"]
    assert "cdn.discordapp.com/avatars/42/abc123" in contact.avatar_url
    # welcome message posted + deferred response edited with the channel link
    assert _fake_discord_rest["messages"], "welcome message not posted"
    assert any("chan-new" in e for e in _fake_discord_rest["edits"])


def test_modal_submit_second_ticket_blocked(monkeypatch, _fake_discord_rest):
    _configure()
    asyncio.run(di._create_ticket(_modal_submit_payload()))
    asyncio.run(di._create_ticket(_modal_submit_payload(issue="again")))
    convs = list(db.Conversation.select().where(db.Conversation.visitor_id == "discord:42"))
    assert len(convs) == 1
    assert any("already have an open ticket" in e for e in _fake_discord_rest["edits"])


def test_concurrent_modal_submits_from_same_member_create_only_one_ticket(monkeypatch):
    """Two modal submits arriving at nearly the same instant (double-click,
    or a resubmitted interaction) must not both pass the "existing ticket"
    check before either has committed its Conversation row — that would
    create two Discord channels/webhooks for one member and make the
    visitor_id -> conversation mapping ambiguous. The per-visitor lock in
    _create_ticket_inner must serialize the whole check-through-create
    sequence, not just the DB write."""
    _configure()

    state = {"edits": [], "channel_create_calls": 0}

    async def fake_create_channel(*, name, user_id, topic=""):
        state["channel_create_calls"] += 1
        # Yield control here (mirroring a real awaited Discord REST call) so
        # a second racing coroutine gets a chance to run before this one
        # finishes — this is exactly the window the lock must close.
        await asyncio.sleep(0.02)
        return {"id": f"chan-{state['channel_create_calls']}"}

    async def fake_create_webhook(channel_id, name):
        return {"id": "wh-new", "token": "wh-tok"}

    async def fake_edit(app_id, token, content):
        state["edits"].append(content)

    async def fake_post(channel_id, payload):
        return {"id": "msg1"}

    async def fake_roles():
        return {}

    monkeypatch.setattr(discord_channel, "create_ticket_channel", fake_create_channel)
    monkeypatch.setattr(discord_channel, "create_channel_webhook", fake_create_webhook)
    monkeypatch.setattr(discord_channel, "post_channel_message", fake_post)
    monkeypatch.setattr(discord_channel, "get_guild_roles", fake_roles)
    monkeypatch.setattr(di, "_edit_deferred", fake_edit)

    async def _run_both():
        await asyncio.gather(
            di._create_ticket(_modal_submit_payload()),
            di._create_ticket(_modal_submit_payload(issue="second submit")),
        )

    asyncio.run(_run_both())

    convs = list(db.Conversation.select().where(db.Conversation.visitor_id == "discord:42"))
    assert len(convs) == 1, "the race created more than one ticket for the same member"
    assert state["channel_create_calls"] == 1, "both submits reached Discord channel creation concurrently"
    assert any("already have an open ticket" in e for e in state["edits"])


def test_modal_submit_failure_resolves_spinner(monkeypatch):
    """If ticket-channel creation fails, the member's deferred 'thinking…'
    response must still be edited (spinner resolved), and no exception may
    escape the background task."""
    _configure()
    edits = []

    async def boom(*a, **k):
        raise RuntimeError("discord API down")

    async def fake_edit(app_id, token, content):
        edits.append(content)

    monkeypatch.setattr(discord_channel, "create_ticket_channel", boom)
    monkeypatch.setattr(di, "_edit_deferred", fake_edit)
    # Must NOT raise despite the inner failure.
    asyncio.run(di._create_ticket(_modal_submit_payload()))
    assert edits and "went wrong" in edits[-1]
    assert not db.Conversation.select().where(db.Conversation.visitor_id == "discord:42").exists()


def test_modal_email_never_merges_contacts(monkeypatch, _fake_discord_rest):
    """The typed email is display metadata — a Discord ticket claiming an
    email that belongs to an existing unrelated Contact must NOT merge into
    it (the documented no-auto-merge policy)."""
    _configure()
    existing = db.Contact.create(name="Someone Else", email="zed@example.com")
    asyncio.run(di._create_ticket(_modal_submit_payload()))
    conv = db.Conversation.get(db.Conversation.visitor_id == "discord:42")
    assert conv.contact_id != existing.id
    assert db.Contact.get_by_id(existing.id).merged_into is None


def test_same_member_reuses_contact_across_tickets(monkeypatch, _fake_discord_rest):
    _configure()
    asyncio.run(di._create_ticket(_modal_submit_payload()))
    conv1 = db.Conversation.get(db.Conversation.visitor_id == "discord:42")
    db.Conversation.update(status="closed").where(db.Conversation.id == conv1.id).execute()
    asyncio.run(di._create_ticket(_modal_submit_payload(issue="second issue")))
    conv2 = (db.Conversation.select()
             .where(db.Conversation.visitor_id == "discord:42")
             .order_by(db.Conversation.id.desc()).first())
    assert conv2.id != conv1.id
    assert conv2.contact_id == conv1.contact_id  # identity persists


# ── redis_bus.refresh_lock ──────────────────────────────────────────────────

class _FakeRedis:
    def __init__(self):
        self.store = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    def expire(self, key, ttl):
        return key in self.store

    def delete(self, key):
        self.store.pop(key, None)


def test_refresh_lock_true_only_while_held(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(redis_bus, "get_client", lambda: fake)
    assert redis_bus.acquire_lock("gw", 45) is True
    assert redis_bus.acquire_lock("gw", 45) is False  # someone already holds it
    assert redis_bus.refresh_lock("gw", 45) is True   # holder extends fine
    redis_bus.release_lock("gw")
    assert redis_bus.refresh_lock("gw", 45) is False  # key gone -> lost


def test_refresh_lock_without_redis_returns_true(monkeypatch):
    monkeypatch.setattr(redis_bus, "get_client", lambda: None)
    assert redis_bus.refresh_lock("gw", 45) is True


def test_run_gateway_once_awaits_async_lock_refresh_and_disconnects_on_false(monkeypatch):
    """lock_refresh is an ASYNC callable (background_tasks._discord_gateway_loop
    wraps the blocking redis_bus.refresh_lock in asyncio.to_thread so a slow/
    half-open Redis can't stall the event loop — see Faz 3 resilience audit).
    run_gateway_once must `await` it, not call it synchronously — a leftover
    sync call here would raise "object bool can't be used in 'await'
    expression" the moment lock_refresh fires, tearing down the connection
    with a TypeError instead of a clean, documented disconnect."""
    import types

    class FakeWS:
        def __init__(self):
            self.sent = []
            self._hello_sent = False

        async def recv(self):
            if not self._hello_sent:
                self._hello_sent = True
                return json.dumps({"op": 10, "d": {"heartbeat_interval": 45000}})
            # After HELLO/IDENTIFY, the loop should hit the lock-refresh
            # branch (forced due immediately via the fake clock below) and
            # return before ever calling recv() again.
            raise AssertionError("recv() called again after lock_refresh should have disconnected")

        async def send(self, data):
            self.sent.append(data)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    fake_ws = FakeWS()
    fake_websockets_module = types.SimpleNamespace(connect=lambda *a, **kw: fake_ws)
    monkeypatch.setitem(__import__("sys").modules, "websockets", fake_websockets_module)
    monkeypatch.setattr(discord_channel, "bot_token", lambda: "tok")

    refresh_calls = {"n": 0}

    async def fake_lock_refresh():
        refresh_calls["n"] += 1
        return False  # leadership lost -> run_gateway_once must return cleanly

    async def _run():
        loop = asyncio.get_running_loop()
        # Fake clock that jumps forward a lot on every call so the
        # lock-refresh deadline (now real_time + 20s) is already in the past
        # by the time the main loop's first `now = loop.time()` runs —
        # forces the lock_refresh branch on the very first iteration instead
        # of waiting a real 20 seconds.
        counter = {"t": 0.0}

        def fake_time():
            counter["t"] += 100.0
            return counter["t"]

        loop.time = fake_time
        await discord_channel.run_gateway_once(lock_refresh=fake_lock_refresh)

    asyncio.run(_run())
    assert refresh_calls["n"] == 1
    # IDENTIFY was sent (op 2) before the (forced-early) lock-refresh check —
    # confirms the fake HELLO/IDENTIFY handshake actually ran.
    assert any(json.loads(s).get("op") == 2 for s in fake_ws.sent)


# ── Gateway MESSAGE_CREATE handling ─────────────────────────────────────────

def _msg_event(channel_id="tchan", uid="42", content="hello", attachments=None,
               bot=False, webhook_id=None, mid="m1"):
    d = {
        "id": mid, "channel_id": channel_id, "content": content,
        "attachments": attachments or [],
        "author": {"id": uid, "username": "zed", "global_name": "Zed", "bot": bot},
    }
    if webhook_id:
        d["webhook_id"] = webhook_id
    return d


def _ticket_conv(uid="42", channel_id="tchan", status="open"):
    contact = db.Contact.create(name="Zed")
    db.ContactIdentity.create(contact=contact, visitor_id=f"discord:{uid}", channel="discord")
    return db.Conversation.create(
        visitor_id=f"discord:{uid}", status=status, channel="discord",
        contact=contact, discord_channel_id=channel_id,
        discord_webhook_id="wh", discord_webhook_token="tok")


def test_message_create_ingests_into_ticket_conversation():
    _configure()
    conv = _ticket_conv()
    asyncio.run(discord_channel._handle_message_create(_msg_event()))
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "hello"
    assert msg.sender_type == "visitor"


def test_message_create_maps_first_attachment():
    _configure()
    conv = _ticket_conv()
    asyncio.run(discord_channel._handle_message_create(_msg_event(
        content="see screenshot",
        attachments=[{"url": "https://cdn.discordapp.com/x/shot.png", "filename": "shot.png"}])))
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.file_url == "https://cdn.discordapp.com/x/shot.png"
    assert msg.file_name == "shot.png"


def test_message_create_ignores_bots_and_webhooks():
    _configure()
    conv = _ticket_conv()
    asyncio.run(discord_channel._handle_message_create(_msg_event(bot=True)))
    asyncio.run(discord_channel._handle_message_create(_msg_event(webhook_id="wh", mid="m2")))
    assert db.Message.select().where(db.Message.conversation == conv).count() == 0


def test_message_create_ignores_non_ticket_channels():
    _configure()
    asyncio.run(discord_channel._handle_message_create(_msg_event(channel_id="random")))
    assert db.Message.select().count() == 0


def test_message_create_reopens_closed_ticket():
    _configure()
    conv = _ticket_conv(status="closed")
    asyncio.run(discord_channel._handle_message_create(_msg_event()))
    assert db.Conversation.get_by_id(conv.id).status == "open"


def test_message_create_dedups_redelivery():
    _configure()
    conv = _ticket_conv()
    asyncio.run(discord_channel._handle_message_create(_msg_event(mid="same")))
    asyncio.run(discord_channel._handle_message_create(_msg_event(mid="same")))
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


def test_empty_content_streak_flips_intent_flag_and_resets():
    _configure()
    for i in range(5):
        asyncio.run(discord_channel._handle_message_create(
            _msg_event(channel_id="random", content="", mid=f"e{i}")))
    assert discord_channel.STATUS["content_intent_suspected_missing"] is True
    asyncio.run(discord_channel._handle_message_create(
        _msg_event(channel_id="random", content="real text", mid="ok")))
    assert discord_channel.STATUS["content_intent_suspected_missing"] is False
