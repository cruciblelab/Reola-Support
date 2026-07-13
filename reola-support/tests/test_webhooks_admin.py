"""Tests for the outbound webhook signing key (server/database.py's
WebhookConfig.secret) and its admin CRUD: the secret is never echoed back
once set (only a has_secret flag), and webhook_sender._dispatch signs the
raw JSON body with HMAC-SHA256 when a secret is configured."""
import hashlib
import hmac
import json

import pytest

from server import database as db
from server import webhook_sender
from server.routes.admin import webhooks as webhooks_routes
from server.routes.admin._schemas import WebhookCreate, WebhookUpdate


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.WebhookConfig.delete().execute()
    yield
    db.WebhookConfig.delete().execute()


def _agent():
    return db.Agent.create(username=f"wh_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── admin CRUD: secret is write-only ──────────────────────────────────────────

def test_create_webhook_with_secret_never_echoes_it_back():
    agent = _agent()
    webhooks_routes.create_webhook(
        WebhookCreate(name="CRM", type="generic", url="https://crm.example.test/hook", secret="topsecret"),
        admin=agent,
    )
    listed = webhooks_routes.list_webhooks(admin=agent)
    assert len(listed) == 1
    assert listed[0]["has_secret"] is True
    assert "secret" not in listed[0]

    row = db.WebhookConfig.get(db.WebhookConfig.name == "CRM")
    assert row.secret == "topsecret"  # stored (encrypted at rest), just not returned


def test_create_webhook_without_secret_has_secret_false():
    agent = _agent()
    webhooks_routes.create_webhook(
        WebhookCreate(name="Plain", type="generic", url="https://x.test/hook"),
        admin=agent,
    )
    listed = webhooks_routes.list_webhooks(admin=agent)
    assert listed[0]["has_secret"] is False


def test_update_can_set_and_clear_secret():
    agent = _agent()
    created = webhooks_routes.create_webhook(
        WebhookCreate(name="X", type="generic", url="https://x.test/hook"),
        admin=agent,
    )
    wid = created["id"]
    webhooks_routes.update_webhook(wid, WebhookUpdate(secret="s3cr3t"), admin=agent)
    assert db.WebhookConfig.get(db.WebhookConfig.id == wid).secret == "s3cr3t"

    webhooks_routes.update_webhook(wid, WebhookUpdate(secret=""), admin=agent)
    assert db.WebhookConfig.get(db.WebhookConfig.id == wid).secret == ""


# ── HMAC signing ───────────────────────────────────────────────────────────────

def test_signed_post_kwargs_includes_matching_signature():
    payload = {"event": "test", "data": {"a": 1}}
    kwargs = webhook_sender._signed_post_kwargs(payload, "my-secret")
    body = kwargs["content"]
    assert body == json.dumps(payload).encode("utf-8")
    expected = hmac.new(b"my-secret", body, hashlib.sha256).hexdigest()
    assert kwargs["headers"]["X-Webhook-Signature"] == f"sha256={expected}"


def test_signed_post_kwargs_omits_header_when_no_secret():
    kwargs = webhook_sender._signed_post_kwargs({"event": "test"}, "")
    assert "X-Webhook-Signature" not in kwargs["headers"]


def test_dispatch_sends_signature_header_when_secret_configured(monkeypatch):
    hook = db.WebhookConfig.create(name="Signed", type="generic", url="https://x.test/hook", secret="k1")

    async def _fake_safe_target(url):
        return webhook_sender.SafeTarget(url=url, host_header=None, sni_hostname=None)
    monkeypatch.setattr(webhook_sender, "_build_safe_target", _fake_safe_target)

    posted = {}

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, **kw): posted.update(kw)
    monkeypatch.setattr(webhook_sender.httpx, "AsyncClient", _Client)

    import asyncio
    asyncio.run(webhook_sender._dispatch(hook, "new_conversation", {"x": 1}))

    assert "X-Webhook-Signature" in posted["headers"]
    body = posted["content"]
    expected = hmac.new(b"k1", body, hashlib.sha256).hexdigest()
    assert posted["headers"]["X-Webhook-Signature"] == f"sha256={expected}"


def test_dispatch_sends_no_signature_header_without_secret(monkeypatch):
    hook = db.WebhookConfig.create(name="Unsigned", type="generic", url="https://x.test/hook", secret="")

    async def _fake_safe_target(url):
        return webhook_sender.SafeTarget(url=url, host_header=None, sni_hostname=None)
    monkeypatch.setattr(webhook_sender, "_build_safe_target", _fake_safe_target)

    posted = {}

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, **kw): posted.update(kw)
    monkeypatch.setattr(webhook_sender.httpx, "AsyncClient", _Client)

    import asyncio
    asyncio.run(webhook_sender._dispatch(hook, "new_conversation", {"x": 1}))

    assert "X-Webhook-Signature" not in posted["headers"]
