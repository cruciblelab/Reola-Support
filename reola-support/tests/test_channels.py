"""Tests for Phase 2's channel abstraction: the ChannelAdapter registry and
its two concrete adapters (server/channels/), the generic inbound webhook
routes added to routes/chat.py (verification handshake, signature/secret
delivery auth, at-least-once redelivery dedup, and the legacy
/api/telegram/webhook alias), the new WhatsApp admin settings route
(server/routes/admin/whatsapp.py), and the outbound-send generalization
shared by routes/admin/conversations.py, routes/public_api.py, and
routes/chat.py's _automation_reply.
"""
import asyncio
import hashlib
import hmac
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import database as db
from server import ratelimit
from server import telegram_channel
from server import automation_engine as engine
from server.channels import registry as channel_registry
from server.channels import whatsapp, messenger, instagram, line
from server.channels import email as email_channel
from server.routes import chat as chat_routes
from server.routes.admin import conversations as conv_routes
from server.routes.admin import whatsapp as whatsapp_routes
from server.routes.admin import messenger as messenger_routes
from server.routes.admin import instagram as instagram_routes
from server.routes.admin import line as line_routes
from server.routes.admin import email_channel as email_channel_routes
from server.routes.admin._schemas import (
    SendMessageRequest, WhatsAppChannelSetup, MessengerChannelSetup,
    InstagramChannelSetup, LineChannelSetup, EmailChannelSetup,
)
from server.routes import public_api as public_api_routes
from server.routes.public_api import PublicSendMessageRequest
import server.main as m


def _clear_tables():
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.ContactIdentity.delete().execute()
    db.Contact.delete().execute()
    db.AutomationRule.delete().execute()
    db.WebhookConfig.delete().execute()
    db.ApiKey.delete().execute()
    db.Agent.delete().execute()
    db.Setting.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    ratelimit._store.clear()
    engine.invalidate()
    yield
    _clear_tables()
    ratelimit._store.clear()
    engine.invalidate()


def _client():
    return TestClient(m.app)


def _tg_payload(chat_id=99001, text="hi from telegram", first_name="Bob", update_id=555):
    return {
        "update_id": update_id,
        "message": {
            "chat": {"id": chat_id},
            "text": text,
            "from": {"first_name": first_name},
        },
    }


def _wa_payload(wa_id="15550001", text="Hello there", name="Ada", msg_id="wamid.default"):
    return {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{"from": wa_id, "id": msg_id, "type": "text", "text": {"body": text}}],
                    "contacts": [{"wa_id": wa_id, "profile": {"name": name}}],
                },
            }],
        }],
    }


def _wa_signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


# Same HMAC-SHA256-hex-with-"sha256="-prefix scheme as WhatsApp — shared by
# every Meta-family channel (channels/_meta.py:verify_signature).
_meta_signature = _wa_signature


def _line_signature(secret: str, body: bytes) -> str:
    import base64
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _mg_payload(psid="700001", text="Hello via messenger", mid="mid.default"):
    return {"entry": [{"messaging": [{"sender": {"id": psid}, "message": {"text": text, "mid": mid}}]}]}


def _ig_payload(igsid="800001", text="Hello via instagram", mid="mid.default"):
    return {"entry": [{"messaging": [{"sender": {"id": igsid}, "message": {"text": text, "mid": mid}}]}]}


def _ln_payload(user_id="900001", text="hi line", msg_id="msgid.default"):
    return {"events": [{
        "type": "message",
        "source": {"type": "user", "userId": user_id},
        "message": {"type": "text", "text": text, "id": msg_id},
    }]}


# ── registry ──────────────────────────────────────────────────────────────

def test_registry_returns_telegram_and_whatsapp_adapters():
    tg = channel_registry.get("telegram")
    wa = channel_registry.get("whatsapp")
    assert tg.channel_key == "telegram"
    assert wa.channel_key == "whatsapp"


def test_registry_returns_none_for_website_and_unknown_channels():
    assert channel_registry.get("website") is None
    assert channel_registry.get("nope") is None


def test_visitor_id_for_namespaces_by_channel():
    tg = channel_registry.get("telegram")
    wa = channel_registry.get("whatsapp")
    assert tg.visitor_id_for("123") == "telegram:123"
    assert wa.visitor_id_for("4477") == "whatsapp:4477"


def test_all_adapters_includes_every_registered_channel():
    keys = {a.channel_key for a in channel_registry.all_adapters()}
    assert keys == {"telegram", "whatsapp", "messenger", "instagram", "line", "email", "discord"}


# ── TelegramAdapter (unit) ───────────────────────────────────────────────────

def test_telegram_adapter_is_enabled_reflects_settings():
    tg = channel_registry.get("telegram")
    assert tg.is_enabled() is False
    telegram_channel.save_settings("tok", "https://x.example.com", True)
    assert tg.is_enabled() is True


def test_telegram_adapter_verify_webhook_get_always_none():
    tg = channel_registry.get("telegram")
    assert asyncio.run(tg.verify_webhook_get({"hub.mode": "subscribe"})) is None


def test_telegram_adapter_parse_inbound_extracts_message():
    tg = channel_registry.get("telegram")
    out = asyncio.run(tg.parse_inbound(_tg_payload(chat_id=1, text="yo", first_name="Zoe", update_id=42)))
    assert len(out) == 1
    assert out[0].external_id == "1"
    assert out[0].text == "yo"
    assert out[0].visitor_name == "Zoe"
    assert out[0].message_id == "42"


def test_telegram_adapter_parse_inbound_visitor_name_falls_back_when_no_from_field():
    tg = channel_registry.get("telegram")
    payload = {"update_id": 1, "message": {"chat": {"id": 5}, "text": "hi"}}
    out = asyncio.run(tg.parse_inbound(payload))
    assert out[0].visitor_name == "Telegram user"


def test_telegram_adapter_parse_inbound_ignores_non_message_updates():
    tg = channel_registry.get("telegram")
    out = asyncio.run(tg.parse_inbound({"update_id": 1, "edited_message": {}}))
    assert out == []


def test_telegram_adapter_send_message_false_when_disabled():
    tg = channel_registry.get("telegram")
    assert asyncio.run(tg.send_message("123", "hi")) is False


# ── WhatsAppAdapter (unit) ───────────────────────────────────────────────────

def test_whatsapp_adapter_parse_inbound_extracts_text_message():
    wa = channel_registry.get("whatsapp")
    out = asyncio.run(wa.parse_inbound(_wa_payload(wa_id="1", text="hey", name="Sam", msg_id="wamid.abc")))
    assert len(out) == 1
    assert out[0].external_id == "1"
    assert out[0].text == "hey"
    assert out[0].visitor_name == "Sam"
    assert out[0].message_id == "wamid.abc"


def test_whatsapp_adapter_parse_inbound_falls_back_to_placeholder_for_media():
    wa = channel_registry.get("whatsapp")
    payload = {"entry": [{"changes": [{"value": {"messages": [{"from": "2", "type": "image"}]}}]}]}
    out = asyncio.run(wa.parse_inbound(payload))
    assert out[0].text == "[image]"
    assert out[0].visitor_name == "WhatsApp user"


def test_whatsapp_adapter_parse_inbound_ignores_status_pings():
    wa = channel_registry.get("whatsapp")
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "x", "status": "delivered"}]}}]}]}
    out = asyncio.run(wa.parse_inbound(payload))
    assert out == []


def test_whatsapp_adapter_send_message_false_when_disabled():
    wa = channel_registry.get("whatsapp")
    assert asyncio.run(wa.send_message("123", "hi")) is False


def test_whatsapp_adapter_verify_webhook_post_requires_app_secret():
    wa = channel_registry.get("whatsapp")
    assert asyncio.run(wa.verify_webhook_post({"x-hub-signature-256": "sha256=abc"}, b"{}")) is False


def test_whatsapp_adapter_verify_webhook_get_checks_token():
    whatsapp.save_settings("1", "tok", "shh", "expected-token", True)
    wa = channel_registry.get("whatsapp")
    ok = asyncio.run(wa.verify_webhook_get({
        "hub.mode": "subscribe", "hub.verify_token": "expected-token", "hub.challenge": "echo",
    }))
    assert ok == "echo"
    bad = asyncio.run(wa.verify_webhook_get({
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "echo",
    }))
    assert bad is None


# ── generic webhook routes: GET handshake ───────────────────────────────────

def test_webhook_get_unknown_channel_404():
    r = _client().get("/api/channels/bogus/webhook")
    assert r.status_code == 404


def test_webhook_get_telegram_has_no_handshake_returns_403():
    r = _client().get("/api/channels/telegram/webhook")
    assert r.status_code == 403


def test_webhook_get_whatsapp_handshake_success():
    whatsapp.save_settings("12345", "tok", "shh", "my-verify-token", True)
    r = _client().get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "my-verify-token", "hub.challenge": "echo-this",
    })
    assert r.status_code == 200
    assert r.text == "echo-this"


def test_webhook_get_whatsapp_handshake_wrong_token_403():
    whatsapp.save_settings("12345", "tok", "shh", "my-verify-token", True)
    r = _client().get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "x",
    })
    assert r.status_code == 403


def test_webhook_get_whatsapp_handshake_works_even_when_channel_disabled():
    # Meta's "subscribe" click can happen before the admin flips the channel
    # on — the GET handshake is deliberately not gated by is_enabled().
    whatsapp.save_settings("12345", "tok", "shh", "my-verify-token", False)
    r = _client().get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "my-verify-token", "hub.challenge": "ok",
    })
    assert r.status_code == 200
    assert r.text == "ok"


# ── generic webhook routes: POST delivery ───────────────────────────────────

def test_webhook_post_unknown_channel_404():
    r = _client().post("/api/channels/bogus/webhook", json={})
    assert r.status_code == 404


def test_webhook_post_whatsapp_creates_conversation_contact_and_message():
    whatsapp.save_settings("12345", "tok", "shh", "verify", True)
    body = json.dumps(_wa_payload(wa_id="15550001", text="Hello there", name="Ada")).encode()
    sig = _wa_signature("shh", body)
    r = _client().post("/api/channels/whatsapp/webhook", content=body,
                        headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "whatsapp:15550001")
    assert conv.channel == "whatsapp"
    assert conv.visitor_name == "Ada"
    assert conv.contact_id is not None
    identity = db.ContactIdentity.get(db.ContactIdentity.visitor_id == "whatsapp:15550001")
    assert identity.channel == "whatsapp"
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "Hello there"
    assert msg.sender_type == "visitor"


def test_webhook_post_whatsapp_invalid_signature_is_silently_ignored():
    whatsapp.save_settings("12345", "tok", "shh", "verify", True)
    body = json.dumps(_wa_payload(wa_id="bad_sig_user")).encode()
    r = _client().post("/api/channels/whatsapp/webhook", content=body,
                        headers={"X-Hub-Signature-256": "sha256=deadbeef"})
    assert r.status_code == 200  # never error back to the provider
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "whatsapp:bad_sig_user") is None


def test_webhook_post_whatsapp_disabled_channel_is_silently_ignored():
    whatsapp.save_settings("12345", "tok", "shh", "verify", False)  # signature still valid; channel off
    body = json.dumps(_wa_payload(wa_id="disabled_user")).encode()
    sig = _wa_signature("shh", body)
    r = _client().post("/api/channels/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "whatsapp:disabled_user") is None


def test_webhook_post_whatsapp_status_ping_is_a_noop():
    whatsapp.save_settings("12345", "tok", "shh", "verify", True)
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.x", "status": "delivered"}]}}]}]}
    body = json.dumps(payload).encode()
    sig = _wa_signature("shh", body)
    r = _client().post("/api/channels/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200
    assert db.Conversation.select().count() == 0


def test_webhook_post_telegram_creates_conversation_and_message():
    telegram_channel.save_settings("dummy-token", "https://example.com", True)
    secret = telegram_channel.get_or_create_secret()
    body = json.dumps(_tg_payload(chat_id=99001, text="hi from telegram", first_name="Bob", update_id=601)).encode()
    r = _client().post("/api/channels/telegram/webhook", content=body,
                        headers={"X-Telegram-Bot-Api-Secret-Token": secret})
    assert r.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "telegram:99001")
    assert conv.channel == "telegram"
    assert conv.visitor_name == "Bob"
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "hi from telegram"


def test_webhook_post_telegram_wrong_secret_is_silently_ignored():
    telegram_channel.save_settings("dummy-token", "https://example.com", True)
    telegram_channel.get_or_create_secret()
    body = json.dumps(_tg_payload(chat_id=99002, update_id=602)).encode()
    r = _client().post("/api/channels/telegram/webhook", content=body,
                        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "telegram:99002") is None


def test_legacy_telegram_alias_route_behaves_identically():
    telegram_channel.save_settings("dummy-token", "https://example.com", True)
    secret = telegram_channel.get_or_create_secret()
    body = json.dumps(_tg_payload(chat_id=99003, update_id=603)).encode()
    r = _client().post("/api/telegram/webhook", content=body,
                        headers={"X-Telegram-Bot-Api-Secret-Token": secret})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "telegram:99003") is not None


def test_redelivery_with_same_update_id_is_deduped():
    telegram_channel.save_settings("dummy-token", "https://example.com", True)
    secret = telegram_channel.get_or_create_secret()
    body = json.dumps(_tg_payload(chat_id=99004, update_id=999, text="first")).encode()
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret}
    client = _client()
    r1 = client.post("/api/channels/telegram/webhook", content=body, headers=headers)
    r2 = client.post("/api/channels/telegram/webhook", content=body, headers=headers)
    assert r1.status_code == 200 and r2.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "telegram:99004")
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


def test_whatsapp_redelivery_with_same_wamid_is_deduped():
    whatsapp.save_settings("12345", "tok", "shh", "verify", True)
    body = json.dumps(_wa_payload(wa_id="99006", text="first", msg_id="wamid.dup-1")).encode()
    sig = _wa_signature("shh", body)
    client = _client()
    r1 = client.post("/api/channels/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    r2 = client.post("/api/channels/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r1.status_code == 200 and r2.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "whatsapp:99006")
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


def test_second_message_from_same_external_id_reuses_conversation_and_updates_name():
    telegram_channel.save_settings("dummy-token", "https://example.com", True)
    secret = telegram_channel.get_or_create_secret()
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret}
    client = _client()
    body1 = json.dumps(_tg_payload(chat_id=99005, update_id=701, text="first", first_name="Bob")).encode()
    body2 = json.dumps(_tg_payload(chat_id=99005, update_id=702, text="second", first_name="Bobby")).encode()
    client.post("/api/channels/telegram/webhook", content=body1, headers=headers)
    client.post("/api/channels/telegram/webhook", content=body2, headers=headers)
    convs = list(db.Conversation.select().where(db.Conversation.visitor_id == "telegram:99005"))
    assert len(convs) == 1
    assert convs[0].visitor_name == "Bobby"
    assert db.Message.select().where(db.Message.conversation == convs[0]).count() == 2


# ── outbound-send generalization ─────────────────────────────────────────────

def test_admin_send_message_dispatches_to_adapter_for_non_website_channel(monkeypatch):
    conv = db.Conversation.create(visitor_id="telegram:5001", status="open", channel="telegram")
    agent = db.Agent.create(username="agent1", password_hash="x")

    async def _fail(*a, **k):
        raise AssertionError("should not fall back to manager.send_to_visitor for a telegram conversation")
    monkeypatch.setattr(conv_routes.manager, "send_to_visitor", _fail)

    result = asyncio.run(conv_routes.send_message(
        SendMessageRequest(conversation_id=conv.id, content="hello"), agent=agent))
    # Telegram isn't configured/enabled in this test DB, so the adapter's own
    # send_message() just returns False without making a network call — what
    # matters here is *which* path got taken, not the delivery outcome.
    assert result["is_delivered"] is False


def test_admin_send_message_uses_websocket_fallback_for_website_channel(monkeypatch):
    conv = db.Conversation.create(visitor_id="web-v1", status="open", channel="website")
    agent = db.Agent.create(username="agent2", password_hash="x")
    calls = []

    async def _fake_send(visitor_id, payload):
        calls.append(visitor_id)
        return True
    monkeypatch.setattr(conv_routes.manager, "send_to_visitor", _fake_send)

    result = asyncio.run(conv_routes.send_message(
        SendMessageRequest(conversation_id=conv.id, content="hi"), agent=agent))
    assert calls == ["web-v1"]
    assert result["is_delivered"] is True


def test_public_api_send_message_dispatches_to_adapter_for_non_website_channel(monkeypatch):
    conv = db.Conversation.create(visitor_id="whatsapp:7001", status="open", channel="whatsapp")
    key = db.ApiKey.create(name="Test Key", key_prefix="x", key_hash="x", scopes=json.dumps(["write"]))

    async def _fail(*a, **k):
        raise AssertionError("should not fall back to manager.send_to_visitor for a whatsapp conversation")
    monkeypatch.setattr(public_api_routes.manager, "send_to_visitor", _fail)

    asyncio.run(public_api_routes.send_message(conv.id, PublicSendMessageRequest(content="hello"), key=key))
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.is_delivered is False


def test_public_api_send_message_uses_websocket_fallback_for_website_channel(monkeypatch):
    conv = db.Conversation.create(visitor_id="web-v2", status="open", channel="website")
    key = db.ApiKey.create(name="Test Key", key_prefix="x", key_hash="x", scopes=json.dumps(["write"]))
    calls = []

    async def _fake_send(visitor_id, payload):
        calls.append(visitor_id)
        return True
    monkeypatch.setattr(public_api_routes.manager, "send_to_visitor", _fake_send)

    asyncio.run(public_api_routes.send_message(conv.id, PublicSendMessageRequest(content="hi"), key=key))
    assert calls == ["web-v2"]
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.is_delivered is True


def test_automation_reply_dispatches_to_adapter_for_telegram_conversation(monkeypatch):
    conv = db.Conversation.create(visitor_id="telegram:8001", status="open", channel="telegram")

    async def _fail(*a, **k):
        raise AssertionError("should not fall back to manager.send_to_visitor for a telegram conversation")
    monkeypatch.setattr(chat_routes.manager, "send_to_visitor", _fail)

    asyncio.run(chat_routes._automation_reply(conv, {"text": "auto reply text"}))
    msg = db.Message.get(db.Message.conversation == conv, db.Message.sender_type == "bot")
    assert msg.content == "auto reply text"


def test_automation_reply_uses_websocket_fallback_for_website_conversation(monkeypatch):
    conv = db.Conversation.create(visitor_id="web-v3", status="open", channel="website")
    calls = []

    async def _fake_send(visitor_id, payload):
        calls.append(visitor_id)
    monkeypatch.setattr(chat_routes.manager, "send_to_visitor", _fake_send)

    asyncio.run(chat_routes._automation_reply(conv, {"text": "hi from automation"}))
    assert calls == ["web-v3"]


# ── server/routes/admin/whatsapp.py (admin setup route) ──────────────────────

def test_whatsapp_setup_rejects_credentials_meta_refuses(monkeypatch):
    admin = db.Agent.create(username="wa_admin1", password_hash="x", role="admin")

    async def _fake_get_phone_number(pid, token):
        return {"error": {"message": "Invalid OAuth access token"}}
    monkeypatch.setattr(whatsapp_routes.whatsapp, "get_phone_number", _fake_get_phone_number)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(whatsapp_routes.whatsapp_setup(
            WhatsAppChannelSetup(phone_number_id="1", access_token="bad", app_secret="s"),
            admin=admin))
    assert exc.value.status_code == 400


def test_whatsapp_setup_saves_settings_and_generates_verify_token_when_blank(monkeypatch):
    admin = db.Agent.create(username="wa_admin2", password_hash="x", role="admin")

    async def _fake_get_phone_number(pid, token):
        return {"display_phone_number": "+1 555 0100", "verified_name": "Acme Support"}
    monkeypatch.setattr(whatsapp_routes.whatsapp, "get_phone_number", _fake_get_phone_number)

    result = asyncio.run(whatsapp_routes.whatsapp_setup(
        WhatsAppChannelSetup(phone_number_id="555", access_token="tok", app_secret="shh"),
        admin=admin))
    assert result["display_phone_number"] == "+1 555 0100"
    assert result["verify_token"]  # auto-generated since left blank
    assert whatsapp.is_enabled() is True
    assert whatsapp.verify_token() == result["verify_token"]


def test_whatsapp_disable_turns_off_without_clearing_credentials():
    whatsapp.save_settings("555", "tok", "shh", "vtok", True)
    admin = db.Agent.create(username="wa_admin3", password_hash="x", role="admin")
    asyncio.run(whatsapp_routes.whatsapp_disable(admin=admin))
    assert whatsapp.is_enabled() is False
    assert whatsapp.access_token() == "tok"  # credentials preserved, only the flag flips


def test_whatsapp_status_reports_configured_fields():
    whatsapp.save_settings("555", "tok", "shh", "vtok", True)
    admin = db.Agent.create(username="wa_admin4", password_hash="x", role="admin")
    status = whatsapp_routes.whatsapp_status(admin=admin)
    assert status["enabled"] is True
    assert status["has_access_token"] is True
    assert status["has_app_secret"] is True
    assert status["has_verify_token"] is True
    assert status["webhook_path"] == "/api/channels/whatsapp/webhook"


# ── MessengerAdapter (unit) ──────────────────────────────────────────────────

def test_messenger_adapter_parse_inbound_extracts_text_message():
    mg = channel_registry.get("messenger")
    out = asyncio.run(mg.parse_inbound(_mg_payload(psid="1", text="hey", mid="mid.abc")))
    assert len(out) == 1
    assert out[0].external_id == "1"
    assert out[0].text == "hey"
    assert out[0].visitor_name == "Messenger user"
    assert out[0].message_id == "mid.abc"


def test_messenger_adapter_parse_inbound_falls_back_to_placeholder_for_attachment():
    mg = channel_registry.get("messenger")
    payload = {"entry": [{"messaging": [{"sender": {"id": "2"}, "message": {"attachments": [{"type": "image"}]}}]}]}
    out = asyncio.run(mg.parse_inbound(payload))
    assert out[0].text == "[attachment]"


def test_messenger_adapter_parse_inbound_ignores_echo_and_non_message_events():
    mg = channel_registry.get("messenger")
    echo_payload = {"entry": [{"messaging": [{"sender": {"id": "3"}, "message": {"text": "hi", "is_echo": True}}]}]}
    delivery_payload = {"entry": [{"messaging": [{"sender": {"id": "3"}, "delivery": {"mids": ["x"]}}]}]}
    assert asyncio.run(mg.parse_inbound(echo_payload)) == []
    assert asyncio.run(mg.parse_inbound(delivery_payload)) == []


def test_messenger_adapter_send_message_false_when_disabled():
    mg = channel_registry.get("messenger")
    assert asyncio.run(mg.send_message("1", "hi")) is False


def test_webhook_get_messenger_handshake_success():
    messenger.save_settings("tok", "shh", "my-verify-token", True)
    r = _client().get("/api/channels/messenger/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "my-verify-token", "hub.challenge": "echo-this",
    })
    assert r.status_code == 200
    assert r.text == "echo-this"


def test_webhook_get_messenger_handshake_wrong_token_403():
    messenger.save_settings("tok", "shh", "my-verify-token", True)
    r = _client().get("/api/channels/messenger/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "x",
    })
    assert r.status_code == 403


def test_webhook_post_messenger_creates_conversation_contact_and_message():
    messenger.save_settings("tok", "shh", "verify", True)
    body = json.dumps(_mg_payload(psid="700001", text="Hello there", mid="mid.111")).encode()
    sig = _meta_signature("shh", body)
    r = _client().post("/api/channels/messenger/webhook", content=body,
                        headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "messenger:700001")
    assert conv.channel == "messenger"
    assert conv.contact_id is not None
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "Hello there"
    assert msg.sender_type == "visitor"


def test_webhook_post_messenger_invalid_signature_is_silently_ignored():
    messenger.save_settings("tok", "shh", "verify", True)
    body = json.dumps(_mg_payload(psid="bad_sig_user")).encode()
    r = _client().post("/api/channels/messenger/webhook", content=body,
                        headers={"X-Hub-Signature-256": "sha256=deadbeef"})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "messenger:bad_sig_user") is None


def test_webhook_post_messenger_disabled_channel_is_silently_ignored():
    messenger.save_settings("tok", "shh", "verify", False)
    body = json.dumps(_mg_payload(psid="disabled_user")).encode()
    sig = _meta_signature("shh", body)
    r = _client().post("/api/channels/messenger/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "messenger:disabled_user") is None


def test_messenger_redelivery_with_same_mid_is_deduped():
    messenger.save_settings("tok", "shh", "verify", True)
    body = json.dumps(_mg_payload(psid="700002", text="first", mid="mid.dup-1")).encode()
    sig = _meta_signature("shh", body)
    client = _client()
    r1 = client.post("/api/channels/messenger/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    r2 = client.post("/api/channels/messenger/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r1.status_code == 200 and r2.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "messenger:700002")
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


# ── server/routes/admin/messenger.py (admin setup route) ────────────────────

def test_messenger_setup_rejects_credentials_meta_refuses(monkeypatch):
    admin = db.Agent.create(username="mg_admin1", password_hash="x", role="admin")

    async def _fake_get_page_info(token):
        return {"error": {"message": "Invalid OAuth access token"}}
    monkeypatch.setattr(messenger_routes.messenger, "get_page_info", _fake_get_page_info)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(messenger_routes.messenger_setup(
            MessengerChannelSetup(access_token="bad", app_secret="s"), admin=admin))
    assert exc.value.status_code == 400


def test_messenger_setup_saves_settings_and_generates_verify_token_when_blank(monkeypatch):
    admin = db.Agent.create(username="mg_admin2", password_hash="x", role="admin")

    async def _fake_get_page_info(token):
        return {"name": "Acme Support Page"}
    monkeypatch.setattr(messenger_routes.messenger, "get_page_info", _fake_get_page_info)

    result = asyncio.run(messenger_routes.messenger_setup(
        MessengerChannelSetup(access_token="tok", app_secret="shh"), admin=admin))
    assert result["page_name"] == "Acme Support Page"
    assert result["verify_token"]
    assert messenger.is_enabled() is True
    assert messenger.verify_token() == result["verify_token"]


def test_messenger_disable_turns_off_without_clearing_credentials():
    messenger.save_settings("tok", "shh", "vtok", True)
    admin = db.Agent.create(username="mg_admin3", password_hash="x", role="admin")
    asyncio.run(messenger_routes.messenger_disable(admin=admin))
    assert messenger.is_enabled() is False
    assert messenger.access_token() == "tok"


def test_messenger_status_reports_configured_fields():
    messenger.save_settings("tok", "shh", "vtok", True)
    admin = db.Agent.create(username="mg_admin4", password_hash="x", role="admin")
    status = messenger_routes.messenger_status(admin=admin)
    assert status["enabled"] is True
    assert status["has_access_token"] is True
    assert status["has_app_secret"] is True
    assert status["has_verify_token"] is True
    assert status["webhook_path"] == "/api/channels/messenger/webhook"


# ── InstagramAdapter (unit) ──────────────────────────────────────────────────

def test_instagram_adapter_parse_inbound_extracts_text_message():
    ig = channel_registry.get("instagram")
    out = asyncio.run(ig.parse_inbound(_ig_payload(igsid="1", text="hey", mid="mid.abc")))
    assert len(out) == 1
    assert out[0].external_id == "1"
    assert out[0].text == "hey"
    assert out[0].visitor_name == "Instagram user"
    assert out[0].message_id == "mid.abc"


def test_instagram_adapter_parse_inbound_falls_back_to_placeholder_for_attachment():
    ig = channel_registry.get("instagram")
    payload = {"entry": [{"messaging": [{"sender": {"id": "2"}, "message": {"attachments": [{"type": "image"}]}}]}]}
    out = asyncio.run(ig.parse_inbound(payload))
    assert out[0].text == "[attachment]"


def test_instagram_adapter_parse_inbound_ignores_echo_events():
    ig = channel_registry.get("instagram")
    echo_payload = {"entry": [{"messaging": [{"sender": {"id": "3"}, "message": {"text": "hi", "is_echo": True}}]}]}
    assert asyncio.run(ig.parse_inbound(echo_payload)) == []


def test_instagram_adapter_send_message_false_when_disabled():
    ig = channel_registry.get("instagram")
    assert asyncio.run(ig.send_message("1", "hi")) is False


def test_webhook_get_instagram_handshake_success():
    instagram.save_settings("tok", "shh", "my-verify-token", True)
    r = _client().get("/api/channels/instagram/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "my-verify-token", "hub.challenge": "echo-this",
    })
    assert r.status_code == 200
    assert r.text == "echo-this"


def test_webhook_get_instagram_handshake_wrong_token_403():
    instagram.save_settings("tok", "shh", "my-verify-token", True)
    r = _client().get("/api/channels/instagram/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "x",
    })
    assert r.status_code == 403


def test_webhook_post_instagram_creates_conversation_contact_and_message():
    instagram.save_settings("tok", "shh", "verify", True)
    body = json.dumps(_ig_payload(igsid="800001", text="Hello there", mid="mid.222")).encode()
    sig = _meta_signature("shh", body)
    r = _client().post("/api/channels/instagram/webhook", content=body,
                        headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "instagram:800001")
    assert conv.channel == "instagram"
    assert conv.contact_id is not None
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "Hello there"


def test_webhook_post_instagram_invalid_signature_is_silently_ignored():
    instagram.save_settings("tok", "shh", "verify", True)
    body = json.dumps(_ig_payload(igsid="bad_sig_user")).encode()
    r = _client().post("/api/channels/instagram/webhook", content=body,
                        headers={"X-Hub-Signature-256": "sha256=deadbeef"})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "instagram:bad_sig_user") is None


def test_webhook_post_instagram_disabled_channel_is_silently_ignored():
    instagram.save_settings("tok", "shh", "verify", False)
    body = json.dumps(_ig_payload(igsid="disabled_user")).encode()
    sig = _meta_signature("shh", body)
    r = _client().post("/api/channels/instagram/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "instagram:disabled_user") is None


def test_instagram_redelivery_with_same_mid_is_deduped():
    instagram.save_settings("tok", "shh", "verify", True)
    body = json.dumps(_ig_payload(igsid="800002", text="first", mid="mid.dup-1")).encode()
    sig = _meta_signature("shh", body)
    client = _client()
    r1 = client.post("/api/channels/instagram/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    r2 = client.post("/api/channels/instagram/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r1.status_code == 200 and r2.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "instagram:800002")
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


# ── server/routes/admin/instagram.py (admin setup route) ────────────────────

def test_instagram_setup_rejects_credentials_meta_refuses(monkeypatch):
    admin = db.Agent.create(username="ig_admin1", password_hash="x", role="admin")

    async def _fake_get_account_info(token):
        return {"error": {"message": "Invalid OAuth access token"}}
    monkeypatch.setattr(instagram_routes.instagram, "get_account_info", _fake_get_account_info)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(instagram_routes.instagram_setup(
            InstagramChannelSetup(access_token="bad", app_secret="s"), admin=admin))
    assert exc.value.status_code == 400


def test_instagram_setup_saves_settings_and_generates_verify_token_when_blank(monkeypatch):
    admin = db.Agent.create(username="ig_admin2", password_hash="x", role="admin")

    async def _fake_get_account_info(token):
        return {"username": "acme_support", "name": "Acme Support"}
    monkeypatch.setattr(instagram_routes.instagram, "get_account_info", _fake_get_account_info)

    result = asyncio.run(instagram_routes.instagram_setup(
        InstagramChannelSetup(access_token="tok", app_secret="shh"), admin=admin))
    assert result["username"] == "acme_support"
    assert result["verify_token"]
    assert instagram.is_enabled() is True
    assert instagram.verify_token() == result["verify_token"]


def test_instagram_disable_turns_off_without_clearing_credentials():
    instagram.save_settings("tok", "shh", "vtok", True)
    admin = db.Agent.create(username="ig_admin3", password_hash="x", role="admin")
    asyncio.run(instagram_routes.instagram_disable(admin=admin))
    assert instagram.is_enabled() is False
    assert instagram.access_token() == "tok"


def test_instagram_status_reports_configured_fields():
    instagram.save_settings("tok", "shh", "vtok", True)
    admin = db.Agent.create(username="ig_admin4", password_hash="x", role="admin")
    status = instagram_routes.instagram_status(admin=admin)
    assert status["enabled"] is True
    assert status["has_access_token"] is True
    assert status["has_app_secret"] is True
    assert status["has_verify_token"] is True
    assert status["webhook_path"] == "/api/channels/instagram/webhook"


# ── LineAdapter (unit) ───────────────────────────────────────────────────────

def test_line_adapter_parse_inbound_extracts_text_message():
    ln = channel_registry.get("line")
    out = asyncio.run(ln.parse_inbound(_ln_payload(user_id="1", text="hi", msg_id="msg.abc")))
    assert len(out) == 1
    assert out[0].external_id == "1"
    assert out[0].text == "hi"
    assert out[0].visitor_name == "LINE user"
    assert out[0].message_id == "msg.abc"


def test_line_adapter_parse_inbound_falls_back_to_placeholder_for_non_text():
    ln = channel_registry.get("line")
    payload = {"events": [{"type": "message", "source": {"type": "user", "userId": "2"},
                            "message": {"type": "sticker", "id": "s1"}}]}
    out = asyncio.run(ln.parse_inbound(payload))
    assert out[0].text == "[sticker]"


def test_line_adapter_parse_inbound_ignores_non_user_sources():
    ln = channel_registry.get("line")
    payload = {"events": [{"type": "message", "source": {"type": "group", "groupId": "g1"},
                            "message": {"type": "text", "text": "hi", "id": "m1"}}]}
    assert asyncio.run(ln.parse_inbound(payload)) == []


def test_line_adapter_parse_inbound_ignores_non_message_events():
    ln = channel_registry.get("line")
    payload = {"events": [{"type": "follow", "source": {"type": "user", "userId": "3"}}]}
    assert asyncio.run(ln.parse_inbound(payload)) == []


def test_line_adapter_send_message_false_when_disabled():
    ln = channel_registry.get("line")
    assert asyncio.run(ln.send_message("1", "hi")) is False


def test_webhook_get_line_has_no_handshake_returns_403():
    r = _client().get("/api/channels/line/webhook")
    assert r.status_code == 403


def test_webhook_post_line_creates_conversation_contact_and_message():
    line.save_settings("tok", "shh", True)
    body = json.dumps(_ln_payload(user_id="900001", text="Hello there", msg_id="msg.111")).encode()
    sig = _line_signature("shh", body)
    r = _client().post("/api/channels/line/webhook", content=body,
                        headers={"X-Line-Signature": sig, "Content-Type": "application/json"})
    assert r.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "line:900001")
    assert conv.channel == "line"
    assert conv.contact_id is not None
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "Hello there"


def test_webhook_post_line_invalid_signature_is_silently_ignored():
    line.save_settings("tok", "shh", True)
    body = json.dumps(_ln_payload(user_id="bad_sig_user")).encode()
    r = _client().post("/api/channels/line/webhook", content=body,
                        headers={"X-Line-Signature": "bm9wZQ=="})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "line:bad_sig_user") is None


def test_webhook_post_line_disabled_channel_is_silently_ignored():
    line.save_settings("tok", "shh", False)
    body = json.dumps(_ln_payload(user_id="disabled_user")).encode()
    sig = _line_signature("shh", body)
    r = _client().post("/api/channels/line/webhook", content=body, headers={"X-Line-Signature": sig})
    assert r.status_code == 200
    assert db.Conversation.get_or_none(db.Conversation.visitor_id == "line:disabled_user") is None


def test_line_redelivery_with_same_message_id_is_deduped():
    line.save_settings("tok", "shh", True)
    body = json.dumps(_ln_payload(user_id="900002", text="first", msg_id="msg.dup-1")).encode()
    sig = _line_signature("shh", body)
    client = _client()
    r1 = client.post("/api/channels/line/webhook", content=body, headers={"X-Line-Signature": sig})
    r2 = client.post("/api/channels/line/webhook", content=body, headers={"X-Line-Signature": sig})
    assert r1.status_code == 200 and r2.status_code == 200
    conv = db.Conversation.get(db.Conversation.visitor_id == "line:900002")
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


# ── server/routes/admin/line.py (admin setup route) ──────────────────────────

def test_line_setup_rejects_credentials_line_refuses(monkeypatch):
    admin = db.Agent.create(username="ln_admin1", password_hash="x", role="admin")

    async def _fake_get_bot_info(token):
        return {"error": {"message": "LINE rejected the token (HTTP 401)"}}
    monkeypatch.setattr(line_routes.line, "get_bot_info", _fake_get_bot_info)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(line_routes.line_setup(
            LineChannelSetup(access_token="bad", channel_secret="s"), admin=admin))
    assert exc.value.status_code == 400


def test_line_setup_saves_settings(monkeypatch):
    admin = db.Agent.create(username="ln_admin2", password_hash="x", role="admin")

    async def _fake_get_bot_info(token):
        return {"displayName": "Acme Bot"}
    monkeypatch.setattr(line_routes.line, "get_bot_info", _fake_get_bot_info)

    result = asyncio.run(line_routes.line_setup(
        LineChannelSetup(access_token="tok", channel_secret="shh"), admin=admin))
    assert result["display_name"] == "Acme Bot"
    assert "verify_token" not in result  # LINE has no handshake — nothing to hand back
    assert line.is_enabled() is True


def test_line_disable_turns_off_without_clearing_credentials():
    line.save_settings("tok", "shh", True)
    admin = db.Agent.create(username="ln_admin3", password_hash="x", role="admin")
    asyncio.run(line_routes.line_disable(admin=admin))
    assert line.is_enabled() is False
    assert line.access_token() == "tok"


def test_line_status_reports_configured_fields():
    line.save_settings("tok", "shh", True)
    admin = db.Agent.create(username="ln_admin4", password_hash="x", role="admin")
    status = line_routes.line_status(admin=admin)
    assert status["enabled"] is True
    assert status["has_access_token"] is True
    assert status["has_channel_secret"] is True
    assert status["webhook_path"] == "/api/channels/line/webhook"


# ── EmailAdapter (unit) ──────────────────────────────────────────────────────

def test_email_adapter_is_enabled_requires_host_and_username():
    assert email_channel.is_enabled() is False
    email_channel.save_settings("imap.example.com", 993, "smtp.example.com", 587,
                                 "support@example.com", "pw", "Support", True)
    assert email_channel.is_enabled() is True


def test_email_adapter_webhook_methods_are_unreachable_noops():
    em = channel_registry.get("email")
    assert asyncio.run(em.verify_webhook_get({"hub.mode": "subscribe"})) is None
    assert asyncio.run(em.verify_webhook_post({}, b"{}")) is False
    assert asyncio.run(em.parse_inbound({"anything": True})) == []


def test_email_adapter_send_message_false_when_disabled():
    em = channel_registry.get("email")
    assert asyncio.run(em.send_message("visitor@example.com", "hi")) is False


def test_poll_inbox_noop_when_disabled(monkeypatch):
    calls = []
    monkeypatch.setattr(email_channel, "_poll_inbox_sync", lambda: calls.append(1))
    asyncio.run(email_channel.poll_inbox())
    assert calls == []


def test_poll_inbox_creates_conversation_and_stamps_threading_fields(monkeypatch):
    email_channel.save_settings("imap.example.com", 993, "smtp.example.com", 587,
                                 "support@example.com", "pw", "Support", True)
    monkeypatch.setattr(email_channel, "_poll_inbox_sync", lambda: [{
        "from_addr": "visitor@example.com", "display_name": "Vera Visitor",
        "subject": "Need help", "message_id": "<msg-1@mail.example.com>",
        "body": "Can you help me?",
    }])
    asyncio.run(email_channel.poll_inbox())
    conv = db.Conversation.get(db.Conversation.visitor_id == "email:visitor@example.com")
    assert conv.channel == "email"
    assert conv.visitor_name == "Vera Visitor"
    assert conv.email_subject == "Need help"
    assert conv.email_message_id == "<msg-1@mail.example.com>"
    msg = db.Message.get(db.Message.conversation == conv)
    assert msg.content == "Can you help me?"


def test_poll_inbox_dedupes_by_message_id(monkeypatch):
    email_channel.save_settings("imap.example.com", 993, "smtp.example.com", 587,
                                 "support@example.com", "pw", "Support", True)
    raw = [{
        "from_addr": "dup@example.com", "display_name": "Dup User",
        "subject": "Hi", "message_id": "<dup-1@mail.example.com>", "body": "first",
    }]
    monkeypatch.setattr(email_channel, "_poll_inbox_sync", lambda: raw)
    asyncio.run(email_channel.poll_inbox())
    asyncio.run(email_channel.poll_inbox())
    conv = db.Conversation.get(db.Conversation.visitor_id == "email:dup@example.com")
    assert db.Message.select().where(db.Message.conversation == conv).count() == 1


def test_email_send_message_sets_reply_threading_headers(monkeypatch):
    email_channel.save_settings("imap.example.com", 993, "smtp.example.com", 587,
                                 "support@example.com", "pw", "Support", True)
    db.Conversation.create(visitor_id="email:visitor@example.com", status="open", channel="email",
                            email_subject="Need help", email_message_id="<msg-1@mail.example.com>")
    captured = {}

    async def _fake_send(to_addr, subject, body, *, in_reply_to=""):
        captured["to"] = to_addr
        captured["subject"] = subject
        captured["body"] = body
        captured["in_reply_to"] = in_reply_to
    monkeypatch.setattr(email_channel, "_send", _fake_send)

    ok = asyncio.run(email_channel.send_message("visitor@example.com", "Sure, here's how..."))
    assert ok is True
    assert captured["to"] == "visitor@example.com"
    assert captured["subject"] == "Re: Need help"
    assert captured["in_reply_to"] == "<msg-1@mail.example.com>"
    assert captured["body"] == "Sure, here's how..."


# ── server/routes/admin/email_channel.py (admin setup route) ────────────────

def test_email_channel_setup_rejects_bad_credentials(monkeypatch):
    admin = db.Agent.create(username="em_admin1", password_hash="x", role="admin")

    async def _fake_test_connection(*a, **k):
        return {"error": {"message": "IMAP login failed: auth error"}}
    monkeypatch.setattr(email_channel_routes.email_channel, "test_connection", _fake_test_connection)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(email_channel_routes.email_channel_setup(
            EmailChannelSetup(imap_host="imap.example.com", smtp_host="smtp.example.com",
                               username="support@example.com", password="badpw"),
            admin=admin))
    assert exc.value.status_code == 400


def test_email_channel_setup_saves_settings(monkeypatch):
    admin = db.Agent.create(username="em_admin2", password_hash="x", role="admin")

    async def _fake_test_connection(*a, **k):
        return {"ok": True}
    monkeypatch.setattr(email_channel_routes.email_channel, "test_connection", _fake_test_connection)

    result = asyncio.run(email_channel_routes.email_channel_setup(
        EmailChannelSetup(imap_host="imap.example.com", smtp_host="smtp.example.com",
                           username="support@example.com", password="goodpw", from_name="Acme Support"),
        admin=admin))
    assert result["ok"] is True
    assert email_channel.is_enabled() is True
    assert email_channel.username() == "support@example.com"


def test_email_channel_disable_turns_off_without_clearing_credentials():
    email_channel.save_settings("imap.example.com", 993, "smtp.example.com", 587,
                                 "support@example.com", "pw", "Support", True)
    admin = db.Agent.create(username="em_admin3", password_hash="x", role="admin")
    asyncio.run(email_channel_routes.email_channel_disable(admin=admin))
    assert email_channel.is_enabled() is False
    assert email_channel.username() == "support@example.com"


def test_email_channel_status_reports_configured_fields():
    email_channel.save_settings("imap.example.com", 993, "smtp.example.com", 587,
                                 "support@example.com", "pw", "Support", True)
    admin = db.Agent.create(username="em_admin4", password_hash="x", role="admin")
    status = email_channel_routes.email_channel_status(admin=admin)
    assert status["enabled"] is True
    assert status["imap_host"] == "imap.example.com"
    assert status["smtp_host"] == "smtp.example.com"
    assert status["has_password"] is True
