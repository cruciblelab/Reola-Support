"""
Security / hardening tests for the mechanisms built across Faz 1-3.

All run against SQLite with no Redis (in-memory fallbacks), so they need no
infrastructure and run anywhere — including a phone/Termux setup.
"""
import asyncio
import pytest


def _force_no_redis():
    from server import redis_bus
    redis_bus._client = None
    redis_bus._initialised = True


def test_encryption_roundtrip_long_value():
    """A >512-char encrypted value must round-trip — the case that would break
    on Postgres if EncryptedCharField were stored as VARCHAR(512)."""
    from server import database as db
    db.init_db()
    long_name = "şçğüö-" * 120  # ~720 chars, non-ASCII
    c = db.Conversation.create(visitor_id="v4_" + "a" * 32,
                               visitor_name=long_name, status="open")
    got = db.Conversation.get(db.Conversation.id == c.id)
    assert got.visitor_name == long_name


def test_rate_limit_window():
    _force_no_redis()
    from server import ratelimit
    key = "pytest-rl"
    results = [ratelimit.allow(key, max_count=3, window_seconds=60) for _ in range(5)]
    assert results == [True, True, True, False, False]


def test_login_lockout_and_reset():
    _force_no_redis()
    from server import auth
    from fastapi import HTTPException
    ip, user = "203.0.113.7", "admin"
    auth.reset_login_rate(ip, user)
    auth.check_login_rate(ip, user)  # not locked yet
    for _ in range(5):
        auth.record_login_failure(ip, user)
    with pytest.raises(HTTPException) as exc:
        auth.check_login_rate(ip, user)
    assert exc.value.status_code == 429
    # a successful login clears the lockout
    auth.reset_login_rate(ip, user)
    auth.check_login_rate(ip, user)  # must not raise


def test_login_does_not_reset_rate_limit_before_2fa_is_verified():
    """A correct password must NOT reset the ip+username rate-limit counter
    when the account still has a 2FA step outstanding — /login/2fa reuses
    that same counter to throttle TOTP/backup-code guesses. Resetting it on
    every correct password would let a password-holder loop
    login -> (reset) -> guess codes up to the limit -> login again -> repeat,
    defeating the lockout on the second factor entirely."""
    _force_no_redis()
    import pyotp
    from fastapi.testclient import TestClient
    from server import database as db, auth
    import server.main as m

    db.init_db()
    db.Agent.delete().execute()
    auth._rl_store.clear()

    secret = auth.generate_totp_secret()
    db.Agent.create(username="totp_admin", password_hash=auth.hash_password("correct horse"),
                    role="admin", totp_enabled=True, totp_secret=secret)
    client = TestClient(m.app)

    # Exhaust the login_max_attempts budget on wrong 2FA codes, re-entering
    # the correct password before every single guess (the exploit shape).
    for _ in range(auth._MAX_ATTEMPTS):
        resp = client.post("/api/admin/login", json={"username": "totp_admin", "password": "correct horse"})
        assert resp.status_code == 200
        pending_token = resp.json()["pending_token"]
        client.post("/api/admin/login/2fa", json={"pending_token": pending_token, "code": "000000"})

    # The account must now be locked out — even with the correct password.
    resp = client.post("/api/admin/login", json={"username": "totp_admin", "password": "correct horse"})
    assert resp.status_code == 429

    auth._rl_store.clear()

    # Sanity check: a genuinely correct TOTP code still logs in cleanly when
    # not rate-limited (proves the fix didn't just break 2FA outright).
    resp = client.post("/api/admin/login", json={"username": "totp_admin", "password": "correct horse"})
    pending_token = resp.json()["pending_token"]
    code = pyotp.TOTP(secret).now()
    resp = client.post("/api/admin/login/2fa", json={"pending_token": pending_token, "code": code})
    assert resp.status_code == 200
    assert "token" in resp.json()
    auth._rl_store.clear()
    db.Agent.delete().execute()


def test_password_hash_handles_overlong_password():
    """bcrypt>=4 raises ValueError above 72 bytes instead of truncating —
    hash_password/verify_password must absorb that so an overlong password
    400s/401s normally instead of 500ing the login or signup endpoint."""
    from server import auth
    long_pw = "a" * 200
    h = auth.hash_password(long_pw)
    assert auth.verify_password(long_pw, h) is True
    assert auth.verify_password("b" * 200, h) is False


def test_audit_log_clamps_limit_and_offset():
    from server import database as db
    from server.routes.admin import audit_log
    db.init_db()
    # Other test files' admin-route calls legitimately write audit rows and
    # don't all clear them; this test's count assertions need a known table.
    db.AuditLog.delete().execute()
    for i in range(5):
        db.AuditLog.create(agent_name="tester", action=f"action_{i}", target_type="", details="")

    # An absurdly large limit and a negative offset must not pass through
    # to the query unclamped.
    result = audit_log.get_audit_log(limit=10**9, offset=-50, agent=None)
    assert len(result) == 5  # bounded by the actual row count, not the limit
    assert len(result) <= audit_log._MAX_LIMIT


def test_export_conversations_clamps_days():
    from server.routes.admin import export_data
    # A huge `days` must not overflow datetime arithmetic (timedelta/datetime
    # have finite bounds) — clamped before reaching `utcnow() - timedelta(...)`.
    resp = export_data.export_all_conversations(days=10**9, agent=None)
    assert resp.status_code == 200


def test_webhook_formatters_escape_visitor_text():
    from server import webhook_sender as w
    data = {
        "visitor_name": "<!channel> @everyone",
        "visitor_email": "x@example.com",
        "message": "click <https://evil.example|here>",
    }
    slack_text = w._fmt_slack("offline_message", data)
    assert "<!channel>" not in slack_text
    assert "&lt;!channel&gt;" in slack_text

    discord_text = w._fmt_discord("offline_message", data)
    assert "@everyone" not in discord_text
    assert "@​everyone" in discord_text


def test_admin_schemas_reject_oversized_fields():
    """Pydantic max_length is the only protection against oversized text on
    SQLite, which (unlike Postgres) doesn't enforce CharField length limits
    at write time."""
    import pytest as _pytest
    from pydantic import ValidationError
    from server.routes.admin._schemas import AgentCreate, SendMessageRequest

    with _pytest.raises(ValidationError):
        AgentCreate(username="a" * 65, password="Str0ng!Passw0rd")
    with _pytest.raises(ValidationError):
        SendMessageRequest(conversation_id=1, content="a" * 50_001)
    # Valid input still passes.
    AgentCreate(username="agent1", password="Str0ng!Passw0rd")


def test_geoip_cache_is_bounded(monkeypatch):
    from server import geoip
    monkeypatch.setattr(geoip, "_CACHE_MAX_ENTRIES", 3)
    geoip._cache.clear()

    def _no_network(*args, **kwargs):
        raise OSError("no network in test")
    monkeypatch.setattr(geoip.urllib.request, "urlopen", _no_network)

    for i in range(5):
        geoip.lookup(f"203.0.113.{i}")
    assert len(geoip._cache) <= 3
    geoip._cache.clear()


def test_backup_prune_keeps_most_recent_snapshots(tmp_path, monkeypatch):
    import os
    import time
    from server import backup as backup_mod
    monkeypatch.setattr(backup_mod, "SNAPSHOT_DIR", tmp_path)
    monkeypatch.setattr(backup_mod, "_MAX_SNAPSHOTS", 3)

    for i in range(5):
        f = tmp_path / f"pre_restore_{i}.zip"
        f.write_bytes(b"x")
        t = time.time() + i
        os.utime(f, (t, t))

    backup_mod._prune_old_snapshots()
    remaining = {f.name for f in tmp_path.glob("*.zip")}
    assert remaining == {"pre_restore_2.zip", "pre_restore_3.zip", "pre_restore_4.zip"}


def test_webhook_ssrf_guard():
    from server import webhook_sender as w

    async def run():
        blocked = [
            "http://169.254.169.254/latest/meta-data/",  # cloud metadata
            "http://127.0.0.1/internal",                 # loopback
            "http://10.0.0.5/hook",                      # private
            "http://192.168.1.1/hook",                   # private
            "ftp://example.com/x",                       # bad scheme
            "not-a-url",
        ]
        for url in blocked:
            assert await w._url_is_safe(url) is False, f"should block {url}"
        allowed = [
            "https://api.telegram.org/bot1/sendMessage",
            "https://discord.com/api/webhooks/1/abc",
        ]
        for url in allowed:
            assert await w._url_is_safe(url) is True, f"should allow {url}"

    asyncio.run(run())


def test_webhook_build_safe_target_pins_to_validated_ip(monkeypatch):
    """The DNS-rebinding fix: _build_safe_target must pin the connection to the
    exact IP it validated (so httpx dials that literal, not a re-resolved name),
    while preserving the original hostname for the Host header + TLS SNI."""
    from server import webhook_sender as w
    import socket

    # Public IP for the safe case; getaddrinfo tuple shape is (fam, type, proto, canon, sockaddr).
    def _fake_getaddrinfo_public(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo_public)

    async def run():
        t = await w._build_safe_target("https://hook.example.test/path?x=1")
        assert t is not None
        assert "93.184.216.34" in t.url and "/path" in t.url   # dialed by IP
        assert "hook.example.test" not in t.url                 # name not in the dial URL
        assert t.host_header == "hook.example.test"             # Host header keeps the name
        assert t.sni_hostname == "hook.example.test"            # TLS validates against the name

        # Rebinding: the host now resolves to a private address → refused.
        def _fake_getaddrinfo_private(host, port, *a, **k):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]
        monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo_private)
        assert await w._build_safe_target("https://hook.example.test/path") is None

    asyncio.run(run())


def test_webhook_dispatch_blocks_when_target_unsafe(monkeypatch):
    """_dispatch must not POST anything when the target fails the guard."""
    from server import webhook_sender as w

    async def _unsafe(url):
        return None
    monkeypatch.setattr(w, "_build_safe_target", _unsafe)

    posted = []

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): posted.append((a, k))
    monkeypatch.setattr(w.httpx, "AsyncClient", _Client)

    class _Hook:
        url = "http://10.0.0.5/hook"; type = "generic"; telegram_chat_id = ""
    asyncio.run(w._dispatch(_Hook(), "new_conversation", {"x": 1}))
    assert posted == []


def test_security_headers_present_on_every_response():
    from fastapi.testclient import TestClient
    from server import database as db
    import server.main as m

    db.init_db()
    client = TestClient(m.app)
    r = client.get("/health")
    for header, expected_substr in [
        ("x-content-type-options", "nosniff"),
        ("x-frame-options", "SAMEORIGIN"),
        ("strict-transport-security", "max-age="),
        ("permissions-policy", "camera=()"),
        ("content-security-policy", "default-src 'self'"),
    ]:
        assert expected_substr in r.headers.get(header, ""), f"missing/wrong {header}"


def test_health_reports_not_configured_when_no_redis_url():
    _force_no_redis()
    from fastapi.testclient import TestClient
    from server import database as db
    from server.config import config
    import server.main as m

    db.init_db()
    config.server.redis_url = ""
    client = TestClient(m.app)
    body = client.get("/health").json()
    assert body["redis"] == "not_configured"
    assert body["database"] == "ok"
    assert body["status"] == "ok"


def test_health_reports_redis_error_when_configured_but_unreachable(monkeypatch):
    from fastapi.testclient import TestClient
    from server import database as db
    from server import redis_bus
    from server.config import config
    import server.main as m

    db.init_db()
    config.server.redis_url = "redis://example.invalid:6379/0"
    monkeypatch.setattr(redis_bus, "get_client", lambda: None)
    try:
        client = TestClient(m.app)
        r = client.get("/health")
        body = r.json()
        assert body["redis"] == "error"
        assert body["status"] == "degraded"
        assert r.status_code == 503
    finally:
        config.server.redis_url = ""


def test_health_reports_redis_ok_when_ping_succeeds():
    from fastapi.testclient import TestClient
    from server import database as db
    from server import redis_bus
    from server.config import config
    import server.main as m

    class _FakeRedis:
        def ping(self):
            return True

    db.init_db()
    config.server.redis_url = "redis://example.invalid:6379/0"
    redis_bus._client = _FakeRedis()
    redis_bus._initialised = True
    try:
        client = TestClient(m.app)
        body = client.get("/health").json()
        assert body["redis"] == "ok"
        assert body["status"] == "ok"
    finally:
        config.server.redis_url = ""
        _force_no_redis()


def test_lifespan_awaits_cancelled_background_tasks_before_exit():
    """Regression test for the shutdown path: calling .cancel() alone (with
    no subsequent await) only *requests* cancellation — the task isn't
    actually done until the event loop gets a chance to deliver it. Checked
    inside the runner coroutine, immediately after lifespan's __aexit__
    returns and before this coroutine itself returns — asyncio.run()'s own
    end-of-run cleanup also cancels+awaits any leftover tasks, which would
    quietly paper over a missing await if checked after asyncio.run()."""
    import unittest.mock as mock
    from server import database as db
    from server.config import config
    import server.main as m

    db.init_db()
    # _seed_admin() (called from inside lifespan startup) refuses to run
    # without an ADMIN_PASSWORD, which conftest.py deliberately doesn't set —
    # pre-create the default admin account so that startup step is a no-op.
    if not db.Agent.get_or_none(db.Agent.username == config.admin.default_username):
        db.Agent.create(username=config.admin.default_username, password_hash="x", role="admin")
    created_tasks = []
    real_create_task = asyncio.create_task

    def _tracking_create_task(coro, *a, **kw):
        t = real_create_task(coro, *a, **kw)
        created_tasks.append(t)
        return t

    result = {}

    async def run():
        with mock.patch("asyncio.create_task", side_effect=_tracking_create_task):
            async with m.lifespan(m.app):
                pass
        result["done"] = [t.done() for t in created_tasks]

    asyncio.run(run())
    assert len(result["done"]) == 9  # cleanup, SLA-check, email-poll, email-broadcast-worker, automation-time-check, seo-auto-audit, ws-presence-heartbeat, discord-gateway, retention-purge loops
    assert all(result["done"]), "background tasks were not awaited to completion before lifespan exited"


def test_max_request_body_middleware_rejects_oversized_body():
    from server.main import MaxRequestBodyMiddleware

    async def dummy_app(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body"):
                break

    middleware = MaxRequestBodyMiddleware(dummy_app, get_limit_bytes=lambda: 10)
    sent = []

    async def send(message):
        sent.append(message)

    chunks = [b"a" * 6, b"b" * 6, b""]  # 12 bytes total, over the 10-byte limit

    async def receive():
        chunk = chunks.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(chunk)}

    async def run():
        await middleware({"type": "http"}, receive, send)

    asyncio.run(run())
    statuses = [m["status"] for m in sent if m["type"] == "http.response.start"]
    assert statuses == [413]


def test_max_request_body_middleware_allows_body_under_limit():
    from server.main import MaxRequestBodyMiddleware

    received = []

    async def dummy_app(scope, receive, send):
        while True:
            message = await receive()
            received.append(message["body"])
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = MaxRequestBodyMiddleware(dummy_app, get_limit_bytes=lambda: 1000)
    sent = []

    async def send(message):
        sent.append(message)

    chunks = [b"hello", b""]

    async def receive():
        chunk = chunks.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(chunk)}

    async def run():
        await middleware({"type": "http"}, receive, send)

    asyncio.run(run())
    statuses = [m["status"] for m in sent if m["type"] == "http.response.start"]
    assert statuses == [200]
    assert b"".join(received) == b"hello"


def test_oversized_json_body_rejected_with_413_on_real_endpoint():
    """End-to-end: hitting a real unauthenticated POST endpoint with a body
    larger than the configured per-type upload limit must 413 before the
    handler ever runs, not 500 from exhausting memory or DB-level limits."""
    from fastapi.testclient import TestClient
    from server import database as db
    from server.config import config
    import server.main as m

    db.init_db()
    oversized = b"x" * ((max(config.limits.max_file_size_mb, config.limits.max_image_size_mb) + 3) * 1024 * 1024)
    client = TestClient(m.app)
    r = client.post(
        "/api/offline-message",
        content=oversized,
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413


# ── JWT purpose claim: whitelist, not blacklist ───────────────────────────────
# get_current_agent/verify_ws_token must accept ONLY purpose=="session", not
# merely reject purpose=="2fa_pending" — otherwise a not-yet-existing token
# purpose (e.g. a future password-reset token) would silently pass through as
# a valid session simply because it isn't "2fa_pending".

def test_get_current_agent_rejects_non_session_purpose():
    import jwt as pyjwt
    from datetime import timedelta
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials
    from server import database as db, auth
    from server.clock import utcnow

    db.init_db()
    agent = db.Agent.get_or_none(db.Agent.username == "purpose_test_agent") or \
        db.Agent.create(username="purpose_test_agent", password_hash="x", role="agent")
    token = pyjwt.encode(
        {"sub": str(agent.id), "role": "agent", "purpose": "password_reset",
         "exp": utcnow() + timedelta(hours=1)},
        auth._SECRET, algorithm="HS256",
    )
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as exc:
        auth.get_current_agent(creds)
    assert exc.value.status_code == 401


def test_get_current_agent_still_accepts_real_session_token():
    from fastapi.security import HTTPAuthorizationCredentials
    from server import database as db, auth

    db.init_db()
    agent = db.Agent.get_or_none(db.Agent.username == "purpose_test_agent2") or \
        db.Agent.create(username="purpose_test_agent2", password_hash="x", role="agent")
    token = auth.create_token(agent.id, agent.role)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    assert auth.get_current_agent(creds).id == agent.id


def test_verify_ws_token_rejects_non_session_purpose():
    import jwt as pyjwt
    from datetime import timedelta
    from server import database as db, auth
    from server.clock import utcnow

    db.init_db()
    agent = db.Agent.get_or_none(db.Agent.username == "purpose_test_agent3") or \
        db.Agent.create(username="purpose_test_agent3", password_hash="x", role="agent")
    token = pyjwt.encode(
        {"sub": str(agent.id), "purpose": "password_reset", "exp": utcnow() + timedelta(hours=1)},
        auth._SECRET, algorithm="HS256",
    )
    assert auth.verify_ws_token(token) is None


def test_verify_ws_token_still_accepts_real_session_token():
    from server import database as db, auth

    db.init_db()
    agent = db.Agent.get_or_none(db.Agent.username == "purpose_test_agent4") or \
        db.Agent.create(username="purpose_test_agent4", password_hash="x", role="agent")
    token = auth.create_token(agent.id, agent.role)
    result = auth.verify_ws_token(token)
    assert result is not None and result.id == agent.id


def test_get_current_agent_still_rejects_2fa_pending_token():
    """Existing behaviour preserved: a pending-2FA token still isn't a
    session token, just via the whitelist rather than the old blacklist."""
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials
    from server import database as db, auth

    db.init_db()
    agent = db.Agent.get_or_none(db.Agent.username == "purpose_test_agent5") or \
        db.Agent.create(username="purpose_test_agent5", password_hash="x", role="agent")
    token = auth.create_pending_2fa_token(agent.id)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as exc:
        auth.get_current_agent(creds)
    assert exc.value.status_code == 401
