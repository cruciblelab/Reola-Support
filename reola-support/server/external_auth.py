"""External Auth Bridge: lets a self-hosted customer plug their OWN existing
auth system into the chat widget, so visitor identity (name/email) comes
from their backend instead of being purely self-reported.

Default-off. enabled() is False until an admin explicitly turns this on from
the admin panel (see routes/admin/external_auth.py); every call site that
consults this module must treat "disabled" as "behave exactly like before
this feature existed" — self-reported visitor_name/visitor_email, untouched.

Five supported modes, all using only what's already a pinned dependency
(PyJWT, cryptography, httpx — no new packages):

  * hmac_secret  — JWT signed with a shared secret (HS256/384/512).
  * public_key   — JWT signed with the customer's private key, verified here
                    against a pasted PEM public key (RS256/ES256).
  * jwks_url     — JWT verified against a live JWKS endpoint, so the
                    customer's key rotation is automatic. This is also what
                    Auth0/Clerk/Okta/Keycloak/Firebase/Cognito and
                    Google/Apple social-login ID tokens use, so "JWKS URL"
                    covers all of those without dedicated integrations.
  * simple_hash  — Intercom/Crisp-style: hash = HMAC-SHA256(secret, user_id).
                    No JWT library needed on the customer's side at all.
  * webhook      — server-to-server introspection call to a customer-
                    supplied verify-session URL, for opaque/session-based
                    auth with no JWT involved. SSRF-guarded like template
                    import's URL fetch.

Config is a single global JSON blob (one Setting row) — reola-support is a
self-hosted, single-instance-per-customer product, not multi-tenant SaaS,
so there is exactly one auth bridge configuration per install, mirroring
how template_catalog_cache is also just one Setting row.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import threading
import time
from typing import Any

import httpx
import jwt

from .clock import utcnow
from . import crypto
from . import redis_bus
from . import ssrf_guard

_SETTING_KEY = "external_auth_config"
_TTL = 30.0

_ALGOS_HMAC = ("HS256", "HS384", "HS512")
_ALGOS_PUBKEY = ("RS256", "ES256")
_MODES = ("hmac_secret", "public_key", "jwks_url", "simple_hash", "webhook")

# Fields encrypted at rest inside the config blob, same model as every
# channel secret (see key_rotation.ENCRYPTED_SETTING_KEYS): a copied DB file
# or backup must not leak the shared secret an attacker could use to forge
# visitor identities. webhook_headers_json is included because customers put
# API keys in it. public_key_pem is deliberately NOT here — it's public key
# material by definition. Legacy plaintext rows keep working (crypto.decrypt
# passes unprefixed values through) and get encrypted on the next save.
_ENCRYPTED_FIELDS = ("hmac_secret", "simple_hash_secret", "webhook_headers_json")

_lock = threading.Lock()
_cache: dict | None = None
_expires_at: float = 0.0
_cache_version = None

# One PyJWKClient per configured jwks_url, reused across calls so each
# verification doesn't refetch the JWKS document — PyJWKClient has its own
# internal signing-key cache with a lifespan.
_jwks_clients: dict[str, "jwt.PyJWKClient"] = {}
_jwks_lock = threading.Lock()


class ExternalAuthError(ValueError):
    """Raised on a malformed/rejected config or a failed test-token
    verification — carries a human-readable reason for the admin UI."""


DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "mode": "",
    "hmac_secret": "",
    "algorithm": "HS256",
    "public_key_pem": "",
    "jwks_url": "",
    "simple_hash_secret": "",
    "webhook_url": "",
    "webhook_headers_json": "",   # optional JSON object of extra headers (e.g. an API key)
    "field_user_id": "sub",
    "field_name": "name",
    "field_email": "email",
    "audience": "",   # optional; enforced as the JWT "aud" claim when set (see _verify_jwt)
    "updated_at": None,
}


def _fetch_persisted() -> dict | None:
    from .database import Setting
    row = Setting.get_or_none(Setting.key == _SETTING_KEY)
    if not row or not row.value:
        return None
    try:
        data = json.loads(row.value)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def get_config() -> dict:
    """Current config, cached. Always returns a complete dict (missing keys
    filled from DEFAULT_CONFIG) so callers never need a `.get(..., default)`
    dance."""
    global _cache, _expires_at, _cache_version
    now = time.monotonic()
    remote_version = redis_bus.get_version(_SETTING_KEY)

    with _lock:
        if _cache is not None:
            if remote_version is not None:
                if remote_version == _cache_version:
                    return _cache
            elif now < _expires_at:
                return _cache

    persisted = _fetch_persisted() or {}
    data = {**DEFAULT_CONFIG, **persisted}
    for field in _ENCRYPTED_FIELDS:
        data[field] = crypto.decrypt(data.get(field) or "")
    with _lock:
        _cache = data
        _expires_at = time.monotonic() + _TTL
        _cache_version = remote_version
    return data


def save_config(updates: dict) -> dict:
    """Merge `updates` onto the current config and persist. Validates mode
    and algorithm values; raises ExternalAuthError on anything malformed so
    the admin route can 400 with a clear message."""
    from .database import Setting

    current = get_config()
    merged = {**current, **updates}

    mode = merged.get("mode") or ""
    if mode and mode not in _MODES:
        raise ExternalAuthError(f"Unknown mode '{mode}'")
    if merged.get("enabled") and not mode:
        raise ExternalAuthError("Select a verification mode before enabling external auth")

    algo = merged.get("algorithm") or "HS256"
    if mode == "hmac_secret" and algo not in _ALGOS_HMAC:
        raise ExternalAuthError(f"Algorithm must be one of {_ALGOS_HMAC} for the shared-secret mode")
    if mode in ("public_key", "jwks_url") and algo not in _ALGOS_PUBKEY:
        raise ExternalAuthError(f"Algorithm must be one of {_ALGOS_PUBKEY} for this mode")

    if merged.get("webhook_headers_json"):
        try:
            parsed = json.loads(merged["webhook_headers_json"])
            if not isinstance(parsed, dict):
                raise ValueError
        except Exception:
            raise ExternalAuthError("Webhook headers must be a JSON object, e.g. {\"X-Api-Key\": \"...\"}")

    merged["updated_at"] = utcnow().isoformat()
    stored = dict(merged)
    for field in _ENCRYPTED_FIELDS:
        stored[field] = crypto.encrypt(stored.get(field) or "")
    value = json.dumps(stored)
    (Setting.insert(key=_SETTING_KEY, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())
    redis_bus.bump_version(_SETTING_KEY)

    global _cache, _expires_at, _cache_version
    with _lock:
        _cache = None
        _expires_at = 0.0
        _cache_version = None
    return get_config()


def enabled() -> bool:
    cfg = get_config()
    return bool(cfg.get("enabled") and cfg.get("mode") in _MODES)


def _get_jwks_client(url: str) -> "jwt.PyJWKClient":
    with _jwks_lock:
        client = _jwks_clients.get(url)
        if client is None:
            client = jwt.PyJWKClient(url, lifespan=300)
            _jwks_clients[url] = client
        return client


def _map_claims(cfg: dict, claims: dict) -> dict:
    user_id = str(claims.get(cfg["field_user_id"], "") or "")
    name = str(claims.get(cfg["field_name"], "") or "")
    email = str(claims.get(cfg["field_email"], "") or "")
    if not user_id:
        raise ExternalAuthError(f"Token is missing the configured user-id claim '{cfg['field_user_id']}'")
    return {"user_id": user_id, "name": name, "email": email}


async def _verify_jwt(cfg: dict, token: str) -> dict:
    mode = cfg["mode"]
    # require "exp" on every mode: PyJWT only checks expiry when the claim is
    # present, so a token minted without one would otherwise verify forever —
    # a captured/leaked token (browser storage, a log line) could be replayed
    # indefinitely to keep asserting that visitor's identity.
    options = {"require": ["exp"]}
    # audience is optional (many self-hosted integrations mint their own
    # single-purpose tokens with no "aud" claim at all) but enforced the
    # moment it's configured — see DEFAULT_CONFIG's docstring on why this
    # matters most for jwks_url, where the JWKS document often belongs to a
    # shared IdP used by many of that IdP's other customer apps.
    audience = cfg.get("audience") or None
    if mode == "hmac_secret":
        if not cfg.get("hmac_secret"):
            raise ExternalAuthError("No shared secret configured")
        claims = jwt.decode(token, cfg["hmac_secret"], algorithms=[cfg["algorithm"]],
                            audience=audience, options=options)
    elif mode == "public_key":
        if not cfg.get("public_key_pem"):
            raise ExternalAuthError("No public key configured")
        claims = jwt.decode(token, cfg["public_key_pem"], algorithms=[cfg["algorithm"]],
                            audience=audience, options=options)
    elif mode == "jwks_url":
        if not cfg.get("jwks_url"):
            raise ExternalAuthError("No JWKS URL configured")
        # SSRF guard: the JWKS URL is admin-configured, same trust level as
        # the webhook mode's verify-session URL — an admin pointing it at an
        # internal host (by mistake or via a compromised admin session)
        # shouldn't get a free internal HTTP fetch triggered by any visitor
        # presenting a token. url_is_safe() (not build_safe_target()) here:
        # PyJWKClient performs its own internal fetch, so there's no httpx
        # call of ours to pin to a validated IP the way _verify_webhook does.
        if not await ssrf_guard.url_is_safe(cfg["jwks_url"]):
            raise ExternalAuthError(
                "The configured JWKS URL can't be used — it resolves to a private, "
                "loopback, or otherwise disallowed address."
            )
        client = _get_jwks_client(cfg["jwks_url"])
        signing_key = client.get_signing_key_from_jwt(token)
        claims = jwt.decode(token, signing_key.key, algorithms=list(_ALGOS_PUBKEY),
                            audience=audience, options=options)
    else:
        raise ExternalAuthError(f"Mode '{mode}' is not a JWT mode")
    return _map_claims(cfg, claims)


def _verify_simple_hash(cfg: dict, user_id: str, name: str, email: str, provided_hash: str) -> dict:
    secret = cfg.get("simple_hash_secret") or ""
    if not secret:
        raise ExternalAuthError("No shared secret configured")
    if not user_id:
        raise ExternalAuthError("Missing user_id")
    expected = hmac.new(secret.encode("utf-8"), user_id.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, (provided_hash or "").strip().lower()):
        raise ExternalAuthError("Hash does not match — wrong secret or tampered identity payload")
    return {"user_id": user_id, "name": name or "", "email": email or ""}


async def _verify_webhook(cfg: dict, token: str) -> dict:
    url = cfg.get("webhook_url") or ""
    if not url:
        raise ExternalAuthError("No webhook URL configured")
    target = await ssrf_guard.build_safe_target(url)
    if target is None:
        raise ExternalAuthError(
            "The configured webhook URL can't be used — it resolves to a private, "
            "loopback, or otherwise disallowed address."
        )
    headers = {"Content-Type": "application/json"}
    if target.host_header:
        headers["Host"] = target.host_header
    if cfg.get("webhook_headers_json"):
        try:
            headers.update(json.loads(cfg["webhook_headers_json"]))
        except Exception:
            pass
    extensions = {"sni_hostname": target.sni_hostname} if target.sni_hostname else {}
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.post(target.url, json={"token": token}, headers=headers, extensions=extensions)
    except Exception as e:
        raise ExternalAuthError(f"Could not reach the verification webhook: {e}")
    if resp.status_code != 200:
        raise ExternalAuthError(f"Webhook rejected the token (HTTP {resp.status_code})")
    try:
        body = resp.json()
    except Exception:
        raise ExternalAuthError("Webhook response was not valid JSON")
    if not body.get("valid"):
        raise ExternalAuthError(body.get("reason") or "Webhook reported the token/session as invalid")
    return _map_claims(cfg, body)


async def verify(payload: dict) -> dict:
    """Dispatch to the configured mode. `payload` shape depends on mode:
      - hmac_secret / public_key / jwks_url / webhook: {"token": "..."}
      - simple_hash: {"user_id": "...", "name": "...", "email": "...", "hash": "..."}
    Returns {"user_id", "name", "email"} on success.
    Raises ExternalAuthError on any failure — callers decide whether that
    means "reject" (admin test-token UI) or "fall back to self-reported,
    don't trust the claim" (live visitor WS path)."""
    cfg = get_config()
    if not cfg.get("enabled"):
        raise ExternalAuthError("External auth is not enabled")
    mode = cfg.get("mode")
    try:
        if mode == "simple_hash":
            return _verify_simple_hash(
                cfg,
                str(payload.get("user_id") or ""),
                str(payload.get("name") or ""),
                str(payload.get("email") or ""),
                str(payload.get("hash") or ""),
            )
        if mode == "webhook":
            return await _verify_webhook(cfg, str(payload.get("token") or ""))
        if mode in ("hmac_secret", "public_key", "jwks_url"):
            return await _verify_jwt(cfg, str(payload.get("token") or ""))
        raise ExternalAuthError(f"Unknown or unconfigured mode '{mode}'")
    except ExternalAuthError:
        raise
    except jwt.ExpiredSignatureError:
        raise ExternalAuthError("Token has expired")
    except jwt.InvalidTokenError as e:
        raise ExternalAuthError(f"Invalid token: {e}")
    except Exception as e:
        raise ExternalAuthError(f"Verification failed: {e}")


async def verify_or_none(payload: dict) -> dict | None:
    """Same as verify(), but never raises — for the live visitor WS path,
    where a bad/missing token should silently fall back to self-reported
    identity rather than breaking the chat."""
    try:
        return await verify(payload)
    except ExternalAuthError:
        return None
