"""Tests for server/web_push.py: VAPID key generation/persistence + the raw
base64url encodings pywebpush/the browser actually need, send_notification's
404/410-triggers-cleanup self-healing, notify_agent fan-out across a agent's
several devices, and notify_agent_if_offline's online-agent skip."""
import asyncio
import base64

import pytest
from pywebpush import WebPushException

from server import database as db
from server import web_push


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.PushSubscription.delete().execute()
    db.Setting.delete().where(
        db.Setting.key.in_([web_push._PRIVATE_KEY_SETTING, web_push._PUBLIC_KEY_SETTING])
    ).execute()
    yield
    db.PushSubscription.delete().execute()
    db.Setting.delete().where(
        db.Setting.key.in_([web_push._PRIVATE_KEY_SETTING, web_push._PUBLIC_KEY_SETTING])
    ).execute()


def _agent():
    return db.Agent.create(username=f"wp_agent_{db.Agent.select().count()}", password_hash="x", role="agent")


# ── VAPID key generation/persistence ─────────────────────────────────────────

def test_get_or_create_vapid_keys_generates_once_and_persists():
    priv1, pub1 = web_push.get_or_create_vapid_keys()
    priv2, pub2 = web_push.get_or_create_vapid_keys()
    assert priv1 == priv2
    assert pub1 == pub2
    assert priv1 and pub1


def test_private_key_stored_encrypted_at_rest():
    web_push.get_or_create_vapid_keys()
    row = db.Setting.get(db.Setting.key == web_push._PRIVATE_KEY_SETTING)
    assert row.value.startswith("enc:")


def test_public_key_stored_plain():
    _, pub = web_push.get_or_create_vapid_keys()
    row = db.Setting.get(db.Setting.key == web_push._PUBLIC_KEY_SETTING)
    assert row.value == pub
    assert not row.value.startswith("enc:")


def test_public_key_is_valid_uncompressed_p256_point():
    """This is exactly what the browser's applicationServerKey needs -- a
    raw (not PEM/DER) 65-byte uncompressed EC point, base64url encoded."""
    pub = web_push.vapid_public_key()
    padded = pub + "=" * (-len(pub) % 4)
    raw = base64.urlsafe_b64decode(padded)
    assert len(raw) == 65
    assert raw[0] == 0x04  # uncompressed point marker


def test_vapid_public_key_matches_get_or_create():
    _, pub = web_push.get_or_create_vapid_keys()
    assert web_push.vapid_public_key() == pub


# ── send_notification ─────────────────────────────────────────────────────────

def _sub_for(agent, endpoint="https://push.example.test/abc"):
    return db.PushSubscription.create(
        agent=agent, endpoint=endpoint,
        p256dh="BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM",
        auth="tBHItJI5svbpez7KI4CCXg",
    )


def test_send_notification_success(monkeypatch):
    agent = _agent()
    sub = _sub_for(agent)
    calls = []

    def _fake_webpush(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(web_push, "webpush", _fake_webpush)
    ok = web_push.send_notification(sub, "Title", "Body", "/admin/")
    assert ok is True
    assert len(calls) == 1
    assert calls[0]["subscription_info"]["endpoint"] == sub.endpoint
    assert "vapid_private_key" in calls[0]


def test_send_notification_410_deletes_subscription(monkeypatch):
    agent = _agent()
    sub = _sub_for(agent)

    class _Resp:
        status_code = 410

    def _fake_webpush(**kwargs):
        raise WebPushException("gone", response=_Resp())

    monkeypatch.setattr(web_push, "webpush", _fake_webpush)
    ok = web_push.send_notification(sub, "Title", "Body")
    assert ok is False
    assert db.PushSubscription.select().where(db.PushSubscription.id == sub.id).count() == 0


def test_send_notification_404_deletes_subscription(monkeypatch):
    agent = _agent()
    sub = _sub_for(agent)

    class _Resp:
        status_code = 404

    def _fake_webpush(**kwargs):
        raise WebPushException("not found", response=_Resp())

    monkeypatch.setattr(web_push, "webpush", _fake_webpush)
    web_push.send_notification(sub, "Title", "Body")
    assert db.PushSubscription.select().count() == 0


def test_send_notification_other_error_keeps_subscription(monkeypatch):
    agent = _agent()
    sub = _sub_for(agent)

    class _Resp:
        status_code = 500

    def _fake_webpush(**kwargs):
        raise WebPushException("server error", response=_Resp())

    monkeypatch.setattr(web_push, "webpush", _fake_webpush)
    ok = web_push.send_notification(sub, "Title", "Body")
    assert ok is False
    assert db.PushSubscription.select().where(db.PushSubscription.id == sub.id).count() == 1


# ── notify_agent (fan-out) ────────────────────────────────────────────────────

def test_notify_agent_sends_to_every_subscription(monkeypatch):
    agent = _agent()
    _sub_for(agent, endpoint="https://push.example.test/device1")
    _sub_for(agent, endpoint="https://push.example.test/device2")
    sent_to = []

    monkeypatch.setattr(web_push, "send_notification", lambda sub, *a, **kw: sent_to.append(sub.endpoint) or True)
    count = web_push.notify_agent(agent.id, "T", "B")
    assert count == 2
    assert set(sent_to) == {"https://push.example.test/device1", "https://push.example.test/device2"}


def test_notify_agent_counts_only_successes(monkeypatch):
    agent = _agent()
    _sub_for(agent, endpoint="https://push.example.test/ok")
    _sub_for(agent, endpoint="https://push.example.test/fail")

    def _fake(sub, *a, **kw):
        return sub.endpoint.endswith("ok")

    monkeypatch.setattr(web_push, "send_notification", _fake)
    assert web_push.notify_agent(agent.id, "T", "B") == 1


def test_notify_agent_no_subscriptions_returns_zero():
    agent = _agent()
    assert web_push.notify_agent(agent.id, "T", "B") == 0


# ── notify_agent_if_offline ───────────────────────────────────────────────────

def test_notify_agent_if_offline_skips_when_online(monkeypatch):
    from server import ws_manager
    agent = _agent()
    _sub_for(agent)
    monkeypatch.setattr(ws_manager.manager, "online_agents", lambda: [agent.id])
    called = []
    monkeypatch.setattr(web_push, "notify_agent", lambda *a, **kw: called.append(a) or 1)
    asyncio.run(web_push.notify_agent_if_offline(agent.id, "T", "B"))
    assert called == []


def test_notify_agent_if_offline_sends_when_not_online(monkeypatch):
    from server import ws_manager
    agent = _agent()
    _sub_for(agent)
    monkeypatch.setattr(ws_manager.manager, "online_agents", lambda: [])
    called = []
    monkeypatch.setattr(web_push, "notify_agent", lambda *a, **kw: called.append(a) or 1)
    asyncio.run(web_push.notify_agent_if_offline(agent.id, "Title", "Body", "/admin/"))
    assert called == [(agent.id, "Title", "Body", "/admin/")]
