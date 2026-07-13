"""
Tests for server/routes/admin/external_auth.py: manage_external_auth
permission gating, secret-masking in GET responses, and the test-token
endpoint's {"ok": true/false} shape. Calls the route functions directly
(admin=...), the same convention used by tests/test_templates_admin.py.
"""
import asyncio
import json

import pytest
from fastapi import HTTPException

from server import database as db
from server import external_auth as ea
from server.auth import require_permission
from server.routes.admin import external_auth as ea_routes
from server.routes.admin._schemas import ExternalAuthConfigUpdate, ExternalAuthTestRequest


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.Setting.delete().where(db.Setting.key == ea._SETTING_KEY).execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()
    ea._cache = None
    ea._expires_at = 0.0
    ea._cache_version = None
    yield
    db.Setting.delete().where(db.Setting.key == ea._SETTING_KEY).execute()
    ea._cache = None
    ea._expires_at = 0.0
    ea._cache_version = None


def _admin():
    return db.Agent.create(username=f"ea_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── manage_external_auth permission gating ───────────────────────────────────

def test_manage_external_auth_denied_without_permission():
    agent = db.Agent.create(username="ea_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_external_auth")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_external_auth_allowed_for_admin_role():
    agent = db.Agent.create(username="ea_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_external_auth")
    assert dep(agent=agent) is agent


def test_manage_external_auth_allowed_with_explicit_permission():
    agent = db.Agent.create(
        username="ea_perm_explicit", password_hash="x", role="agent",
        permissions=json.dumps(["manage_external_auth"]),
    )
    dep = require_permission("manage_external_auth")
    assert dep(agent=agent) is agent


# ── GET /external-auth/config ─────────────────────────────────────────────────

def test_get_config_never_echoes_raw_secrets():
    admin = _admin()
    ea.save_config({
        "mode": "hmac_secret", "hmac_secret": "topsecret",
        "public_key_pem": "-----BEGIN PUBLIC KEY-----\nabc\n-----END PUBLIC KEY-----",
        "simple_hash_secret": "shh", "webhook_headers_json": json.dumps({"X-Api-Key": "abc"}),
    })
    result = ea_routes.get_external_auth_config(admin=admin)
    body = json.dumps(result)
    assert "topsecret" not in body
    assert "shh" not in body
    assert "abc" not in body
    assert result["secrets_set"] == {
        "hmac_secret": True, "public_key_pem": True,
        "simple_hash_secret": True, "webhook_headers_json": True,
    }


def test_get_config_reports_unset_secrets():
    admin = _admin()
    result = ea_routes.get_external_auth_config(admin=admin)
    assert result["secrets_set"] == {
        "hmac_secret": False, "public_key_pem": False,
        "simple_hash_secret": False, "webhook_headers_json": False,
    }
    assert result["enabled"] is False


# ── PUT /external-auth/config ─────────────────────────────────────────────────

def test_update_config_route_success_audits():
    admin = _admin()
    result = ea_routes.update_external_auth_config(
        ExternalAuthConfigUpdate(enabled=True, mode="hmac_secret", hmac_secret="newsecret", algorithm="HS256"),
        admin=admin,
    )
    assert result["enabled"] is True
    assert result["mode"] == "hmac_secret"
    assert "newsecret" not in json.dumps(result)
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "external_auth_config_update"


def test_update_config_route_400_on_invalid_mode():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        ea_routes.update_external_auth_config(
            ExternalAuthConfigUpdate(mode="bogus"), admin=admin,
        )
    assert exc.value.status_code == 400


def test_update_config_route_leaves_secret_intact_when_blank():
    """PUT with hmac_secret unset (exclude_unset) must not clobber an
    already-saved secret — exercised via exclude_unset's same mechanism the
    real admin UI relies on (blank field => omit from payload)."""
    admin = _admin()
    ea_routes.update_external_auth_config(
        ExternalAuthConfigUpdate(mode="hmac_secret", hmac_secret="keepme", algorithm="HS256"),
        admin=admin,
    )
    ea_routes.update_external_auth_config(
        ExternalAuthConfigUpdate(enabled=True), admin=admin,
    )
    assert ea.get_config()["hmac_secret"] == "keepme"


# ── POST /external-auth/test ──────────────────────────────────────────────────

def test_test_token_route_returns_ok_false_on_failure():
    admin = _admin()
    result = asyncio.run(ea_routes.test_external_auth(
        ExternalAuthTestRequest(token="garbage"), admin=admin,
    ))
    assert result["ok"] is False
    assert "error" in result


def test_test_token_route_returns_ok_true_with_claims():
    import jwt as pyjwt
    admin = _admin()
    ea.save_config({"enabled": True, "mode": "hmac_secret", "algorithm": "HS256", "hmac_secret": "ts"})
    token = pyjwt.encode({"sub": "u1", "name": "Ada", "email": "ada@example.com", "exp": 4102444800}, "ts", algorithm="HS256")
    result = asyncio.run(ea_routes.test_external_auth(
        ExternalAuthTestRequest(token=token), admin=admin,
    ))
    assert result["ok"] is True
    assert result["claims"]["user_id"] == "u1"


def test_test_token_route_simple_hash_mode_uses_hash_fields():
    import hashlib
    import hmac as hmac_mod
    admin = _admin()
    ea.save_config({"enabled": True, "mode": "simple_hash", "simple_hash_secret": "shh"})
    expected = hmac_mod.new(b"shh", b"u9", hashlib.sha256).hexdigest()
    result = asyncio.run(ea_routes.test_external_auth(
        ExternalAuthTestRequest(user_id="u9", name="Grace", email="g@example.com", hash=expected),
        admin=admin,
    ))
    assert result["ok"] is True
    assert result["claims"]["user_id"] == "u9"
