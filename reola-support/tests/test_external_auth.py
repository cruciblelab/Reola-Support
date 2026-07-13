"""
Tests for server/external_auth.py: config save/load round-trip + secret
masking convention, and each of the 5 verification modes' success/failure
paths. Fixture pattern mirrors tests/test_license_manager.py (db.init_db()
+ cache reset).
"""
import asyncio
import hashlib
import hmac
import json

import jwt
import pytest

from server import database as db
from server import external_auth as ea

_FUTURE = 4102444800  # 2100-01-01, far enough out not to expire mid-test-run


async def _async_true(*a, **kw):
    return True


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    db.init_db()
    db.Setting.delete().where(db.Setting.key == ea._SETTING_KEY).execute()
    ea._cache = None
    ea._expires_at = 0.0
    ea._cache_version = None
    ea._jwks_clients.clear()
    yield
    db.Setting.delete().where(db.Setting.key == ea._SETTING_KEY).execute()
    ea._cache = None
    ea._expires_at = 0.0
    ea._cache_version = None
    ea._jwks_clients.clear()


# ── config save/load + masking ───────────────────────────────────────────────

def test_default_config_is_disabled():
    cfg = ea.get_config()
    assert cfg["enabled"] is False
    assert cfg["mode"] == ""
    assert ea.enabled() is False


def test_save_config_round_trips_and_bumps_cache():
    ea.save_config({"mode": "hmac_secret", "hmac_secret": "s3cr3t", "enabled": True})
    cfg = ea.get_config()
    assert cfg["enabled"] is True
    assert cfg["mode"] == "hmac_secret"
    assert cfg["hmac_secret"] == "s3cr3t"
    assert ea.enabled() is True


def test_secrets_are_encrypted_at_rest():
    """A copied DB file / backup must not leak external-auth secrets: the
    stored JSON blob's secret fields carry enc:v1: ciphertext, never the
    plaintext, while get_config() still returns the usable plaintext."""
    ea.save_config({
        "mode": "hmac_secret", "hmac_secret": "jwt-shared-secret",
        "simple_hash_secret": "hash-secret",
        "webhook_headers_json": '{"X-Api-Key": "hook-key"}',
    })
    raw = db.Setting.get(db.Setting.key == ea._SETTING_KEY).value
    stored = json.loads(raw)
    for field in ea._ENCRYPTED_FIELDS:
        assert stored[field].startswith("enc:v1:"), field
        assert "secret" not in stored[field] and "hook-key" not in stored[field]
    assert "jwt-shared-secret" not in raw
    cfg = ea.get_config()
    assert cfg["hmac_secret"] == "jwt-shared-secret"
    assert cfg["webhook_headers_json"] == '{"X-Api-Key": "hook-key"}'


def test_legacy_plaintext_secrets_still_read_and_reencrypt_on_save():
    """Configs saved before at-rest encryption existed are plain JSON —
    get_config() must keep reading them, and the next save re-encrypts."""
    from server.clock import utcnow
    legacy = {**ea.DEFAULT_CONFIG, "mode": "hmac_secret", "hmac_secret": "old-plain"}
    db.Setting.insert(key=ea._SETTING_KEY, value=json.dumps(legacy),
                      updated_at=utcnow()).execute()
    ea._cache = None
    assert ea.get_config()["hmac_secret"] == "old-plain"
    ea.save_config({"enabled": True})  # touch nothing sensitive
    raw = db.Setting.get(db.Setting.key == ea._SETTING_KEY).value
    assert json.loads(raw)["hmac_secret"].startswith("enc:v1:")
    assert ea.get_config()["hmac_secret"] == "old-plain"


def test_save_config_rejects_unknown_mode():
    with pytest.raises(ea.ExternalAuthError):
        ea.save_config({"mode": "carrier_pigeon"})


def test_save_config_rejects_enabling_without_mode():
    with pytest.raises(ea.ExternalAuthError):
        ea.save_config({"enabled": True, "mode": ""})


def test_save_config_rejects_bad_algorithm_for_mode():
    with pytest.raises(ea.ExternalAuthError):
        ea.save_config({"mode": "hmac_secret", "algorithm": "RS256"})
    with pytest.raises(ea.ExternalAuthError):
        ea.save_config({"mode": "public_key", "algorithm": "HS256"})


def test_save_config_rejects_non_object_webhook_headers():
    with pytest.raises(ea.ExternalAuthError):
        ea.save_config({"webhook_headers_json": "[1, 2, 3]"})
    with pytest.raises(ea.ExternalAuthError):
        ea.save_config({"webhook_headers_json": "not json"})


def test_save_config_accepts_valid_webhook_headers():
    cfg = ea.save_config({"webhook_headers_json": json.dumps({"X-Api-Key": "abc"})})
    assert cfg["webhook_headers_json"]


def test_disabled_is_default_and_self_reported_flow_untouched():
    """The core business requirement: with nothing configured, enabled() is
    False and verify_or_none() always returns None — callers must fall back
    to self-reported identity exactly as before this feature existed."""
    assert ea.enabled() is False
    result = asyncio.run(ea.verify_or_none({"token": "anything"}))
    assert result is None


# ── mode 1: hmac_secret ──────────────────────────────────────────────────────

def test_hmac_secret_mode_success():
    ea.save_config({"enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret"})
    token = jwt.encode({"sub": "u1", "name": "Ada", "email": "ada@example.com", "exp": _FUTURE}, "topsecret", algorithm="HS256")
    claims = asyncio.run(ea.verify({"token": token}))
    assert claims == {"user_id": "u1", "name": "Ada", "email": "ada@example.com"}


def test_hmac_secret_mode_rejects_wrong_secret():
    ea.save_config({"enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret"})
    token = jwt.encode({"sub": "u1"}, "wrongsecret", algorithm="HS256")
    with pytest.raises(ea.ExternalAuthError):
        asyncio.run(ea.verify({"token": token}))


def test_hmac_secret_mode_rejects_expired_token():
    ea.save_config({"enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret"})
    token = jwt.encode({"sub": "u1", "exp": 1}, "topsecret", algorithm="HS256")
    with pytest.raises(ea.ExternalAuthError, match="expired"):
        asyncio.run(ea.verify({"token": token}))


def test_hmac_secret_mode_rejects_missing_user_id_claim():
    ea.save_config({"enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret"})
    token = jwt.encode({"name": "Ada", "exp": _FUTURE}, "topsecret", algorithm="HS256")
    with pytest.raises(ea.ExternalAuthError, match="missing"):
        asyncio.run(ea.verify({"token": token}))


def test_hmac_secret_mode_rejects_missing_exp_claim():
    """PyJWT only checks 'exp' when present — require it on every mode so a
    leaked/captured token (browser storage, a log line) can't be replayed
    forever to keep asserting that visitor's identity."""
    ea.save_config({"enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret"})
    token = jwt.encode({"sub": "u1", "name": "Ada"}, "topsecret", algorithm="HS256")
    with pytest.raises(ea.ExternalAuthError, match="exp"):
        asyncio.run(ea.verify({"token": token}))


def test_hmac_secret_mode_respects_custom_field_mapping():
    ea.save_config({
        "enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret",
        "field_user_id": "uid", "field_name": "full_name", "field_email": "mail",
    })
    token = jwt.encode({"uid": "u9", "full_name": "Grace", "mail": "g@example.com", "exp": _FUTURE}, "topsecret", algorithm="HS256")
    claims = asyncio.run(ea.verify({"token": token}))
    assert claims == {"user_id": "u9", "name": "Grace", "email": "g@example.com"}


def test_hmac_secret_mode_enforces_configured_audience():
    """When an audience is configured (matters most for jwks_url — a JWKS
    document from a shared IdP is often reused across many customer apps —
    but enforced uniformly across all JWT modes), a token minted for a
    different audience must be rejected even though the signature is valid."""
    ea.save_config({
        "enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "topsecret",
        "audience": "my-app",
    })
    wrong_aud = jwt.encode({"sub": "u1", "aud": "other-app", "exp": _FUTURE}, "topsecret", algorithm="HS256")
    with pytest.raises(ea.ExternalAuthError):
        asyncio.run(ea.verify({"token": wrong_aud}))
    right_aud = jwt.encode({"sub": "u1", "aud": "my-app", "exp": _FUTURE}, "topsecret", algorithm="HS256")
    claims = asyncio.run(ea.verify({"token": right_aud}))
    assert claims["user_id"] == "u1"


# ── mode 2: public_key ───────────────────────────────────────────────────────

def _rsa_keypair():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv_pem, pub_pem


def test_public_key_mode_success():
    priv_pem, pub_pem = _rsa_keypair()
    ea.save_config({"enabled": True, "mode": "public_key", "algorithm": "RS256", "public_key_pem": pub_pem.decode()})
    token = jwt.encode({"sub": "u2", "name": "Bob", "email": "bob@example.com", "exp": _FUTURE}, priv_pem, algorithm="RS256")
    claims = asyncio.run(ea.verify({"token": token}))
    assert claims["user_id"] == "u2"


def test_public_key_mode_rejects_wrong_key():
    priv_pem, _ = _rsa_keypair()
    _, other_pub_pem = _rsa_keypair()
    ea.save_config({"enabled": True, "mode": "public_key", "algorithm": "RS256", "public_key_pem": other_pub_pem.decode()})
    token = jwt.encode({"sub": "u2"}, priv_pem, algorithm="RS256")
    with pytest.raises(ea.ExternalAuthError):
        asyncio.run(ea.verify({"token": token}))


def test_public_key_mode_requires_configured_key():
    ea.save_config({"enabled": True, "mode": "public_key", "algorithm": "RS256"})
    with pytest.raises(ea.ExternalAuthError, match="No public key"):
        asyncio.run(ea.verify({"token": "whatever"}))


# ── mode 3: jwks_url ─────────────────────────────────────────────────────────

def test_jwks_url_mode_success(monkeypatch):
    priv_pem, pub_pem = _rsa_keypair()
    ea.save_config({"enabled": True, "mode": "jwks_url", "algorithm": "RS256", "jwks_url": "https://idp.example.test/.well-known/jwks.json"})
    token = jwt.encode({"sub": "u3", "name": "Cleo", "email": "cleo@example.com", "exp": _FUTURE}, priv_pem, algorithm="RS256", headers={"kid": "k1"})

    class _FakeSigningKey:
        key = pub_pem

    class _FakeClient:
        def get_signing_key_from_jwt(self, t):
            return _FakeSigningKey()

    monkeypatch.setattr(ea, "_get_jwks_client", lambda url: _FakeClient())
    monkeypatch.setattr(ea.ssrf_guard, "url_is_safe", _async_true)
    claims = asyncio.run(ea.verify({"token": token}))
    assert claims["user_id"] == "u3"


def test_jwks_url_mode_requires_configured_url():
    ea.save_config({"enabled": True, "mode": "jwks_url", "algorithm": "RS256"})
    with pytest.raises(ea.ExternalAuthError, match="No JWKS URL"):
        asyncio.run(ea.verify({"token": "whatever"}))


def test_jwks_url_mode_blocks_private_address(monkeypatch):
    """The jwks_url is admin-configured but any visitor's token verification
    triggers a fetch against it — an admin pointing it at an internal host
    (mistake or compromised admin session) shouldn't get a free internal
    HTTP request out of every login attempt."""
    ea.save_config({"enabled": True, "mode": "jwks_url", "algorithm": "RS256", "jwks_url": "http://127.0.0.1/jwks.json"})
    with pytest.raises(ea.ExternalAuthError, match="private|loopback|disallowed"):
        asyncio.run(ea.verify({"token": "whatever"}))


# ── mode 4: simple_hash ──────────────────────────────────────────────────────

def test_simple_hash_mode_success():
    ea.save_config({"enabled": True, "mode": "simple_hash", "simple_hash_secret": "shh"})
    expected = hmac.new(b"shh", b"u4", hashlib.sha256).hexdigest()
    claims = asyncio.run(ea.verify({"user_id": "u4", "name": "Dee", "email": "dee@example.com", "hash": expected}))
    assert claims == {"user_id": "u4", "name": "Dee", "email": "dee@example.com"}


def test_simple_hash_mode_rejects_tampered_hash():
    ea.save_config({"enabled": True, "mode": "simple_hash", "simple_hash_secret": "shh"})
    with pytest.raises(ea.ExternalAuthError, match="does not match"):
        asyncio.run(ea.verify({"user_id": "u4", "hash": "deadbeef"}))


def test_simple_hash_mode_rejects_missing_user_id():
    ea.save_config({"enabled": True, "mode": "simple_hash", "simple_hash_secret": "shh"})
    with pytest.raises(ea.ExternalAuthError, match="Missing user_id"):
        asyncio.run(ea.verify({"hash": "whatever"}))


def test_simple_hash_mode_is_case_insensitive_on_provided_hash():
    ea.save_config({"enabled": True, "mode": "simple_hash", "simple_hash_secret": "shh"})
    expected = hmac.new(b"shh", b"u4", hashlib.sha256).hexdigest()
    claims = asyncio.run(ea.verify({"user_id": "u4", "hash": expected.upper()}))
    assert claims["user_id"] == "u4"


# ── mode 5: webhook ───────────────────────────────────────────────────────────

class _FakeResp:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body or {}

    def json(self):
        return self._body


def test_webhook_mode_success(monkeypatch):
    ea.save_config({"enabled": True, "mode": "webhook", "webhook_url": "https://auth.example.test/verify"})

    async def _fake_build_safe_target(url):
        return ea.ssrf_guard.SafeTarget(url=url, host_header="auth.example.test", sni_hostname="auth.example.test")

    monkeypatch.setattr(ea.ssrf_guard, "build_safe_target", _fake_build_safe_target)

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, extensions=None):
            return _FakeResp(200, {"valid": True, "sub": "u5", "name": "Eve", "email": "eve@example.com"})

    monkeypatch.setattr(ea.httpx, "AsyncClient", lambda *a, **kw: _FakeClient())
    claims = asyncio.run(ea.verify({"token": "session-abc"}))
    assert claims == {"user_id": "u5", "name": "Eve", "email": "eve@example.com"}


def test_webhook_mode_rejects_ssrf_blocked_url(monkeypatch):
    ea.save_config({"enabled": True, "mode": "webhook", "webhook_url": "http://127.0.0.1/verify"})

    async def _fake_build_safe_target(url):
        return None

    monkeypatch.setattr(ea.ssrf_guard, "build_safe_target", _fake_build_safe_target)
    with pytest.raises(ea.ExternalAuthError, match="private, loopback"):
        asyncio.run(ea.verify({"token": "x"}))


def test_webhook_mode_rejects_invalid_session(monkeypatch):
    ea.save_config({"enabled": True, "mode": "webhook", "webhook_url": "https://auth.example.test/verify"})

    async def _fake_build_safe_target(url):
        return ea.ssrf_guard.SafeTarget(url=url, host_header=None, sni_hostname=None)

    monkeypatch.setattr(ea.ssrf_guard, "build_safe_target", _fake_build_safe_target)

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, extensions=None):
            return _FakeResp(200, {"valid": False, "reason": "session expired"})

    monkeypatch.setattr(ea.httpx, "AsyncClient", lambda *a, **kw: _FakeClient())
    with pytest.raises(ea.ExternalAuthError, match="session expired"):
        asyncio.run(ea.verify({"token": "x"}))


def test_webhook_mode_rejects_non_200(monkeypatch):
    ea.save_config({"enabled": True, "mode": "webhook", "webhook_url": "https://auth.example.test/verify"})

    async def _fake_build_safe_target(url):
        return ea.ssrf_guard.SafeTarget(url=url, host_header=None, sni_hostname=None)

    monkeypatch.setattr(ea.ssrf_guard, "build_safe_target", _fake_build_safe_target)

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, extensions=None):
            return _FakeResp(503, {})

    monkeypatch.setattr(ea.httpx, "AsyncClient", lambda *a, **kw: _FakeClient())
    with pytest.raises(ea.ExternalAuthError, match="503"):
        asyncio.run(ea.verify({"token": "x"}))


# ── verify() top-level dispatch ──────────────────────────────────────────────

def test_verify_raises_when_disabled():
    with pytest.raises(ea.ExternalAuthError, match="not enabled"):
        asyncio.run(ea.verify({"token": "x"}))


def test_verify_or_none_swallows_error():
    assert asyncio.run(ea.verify_or_none({"token": "x"})) is None
