from __future__ import annotations
import json
import time
import random
import secrets
import bcrypt
import jwt
import pyotp
from datetime import datetime, timedelta
from .clock import utcnow
from threading import Lock
from fastapi import HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from .config import config
from .database import Agent
from . import redis_bus

_SECRET = config.server.secret_key
_HOURS = config.admin.session_hours
_bearer = HTTPBearer(auto_error=False)

PERMISSIONS = [
    {"key": "manage_agents",      "label": "Agent & Role Management",  "desc": "Add/remove agents, assign roles"},
    {"key": "manage_blacklist",   "label": "Blocklist Management",      "desc": "Block/unblock IPs and visitors"},
    {"key": "manage_departments", "label": "Department Management",     "desc": "Create and assign departments"},
    {"key": "manage_settings",    "label": "Site Settings",             "desc": "Widget, language, appearance"},
    {"key": "manage_forms",       "label": "Form Management",           "desc": "Create and edit forms"},
    {"key": "manage_kb",          "label": "Knowledge Base",            "desc": "Create and edit help center articles"},
    {"key": "manage_botflow",     "label": "Bots",                      "desc": "Manage automated bots and keyword rules"},
    {"key": "manage_tags",        "label": "Tag Management",            "desc": "Create and delete tags"},
    {"key": "manage_webhooks",    "label": "Webhook Management",        "desc": "Webhook and integration settings"},
    {"key": "manage_schedule",    "label": "Work Hours",                "desc": "Set agent work schedules"},
    {"key": "delete_data",        "label": "Data Deletion",             "desc": "Permanently delete visitor data"},
    {"key": "view_audit",         "label": "Audit Log",                 "desc": "View admin activity logs"},
    {"key": "export_data",        "label": "Data Export",               "desc": "Download CSV/Excel reports"},
    {"key": "manage_sla",         "label": "SLA Policies",              "desc": "Create and edit SLA policies"},
    {"key": "manage_api_keys",    "label": "API Keys",                  "desc": "Create and revoke public API keys"},
    {"key": "manage_email_marketing", "label": "Email Marketing",       "desc": "Configure SMTP, the signup page, and send campaigns"},
    {"key": "manage_contacts",    "label": "Contact Management",        "desc": "View and merge visitor/contact profiles"},
    {"key": "manage_teams",       "label": "Team Management",           "desc": "Create teams and manage team membership"},
    {"key": "manage_automation",  "label": "Automation Rules",          "desc": "Create and manage conditional routing rules"},
    {"key": "manage_proactive_triggers", "label": "Proactive Triggers", "desc": "Create and manage page/time-based proactive bot messages"},
    {"key": "view_analytics",    "label": "Analytics & Reporting",     "desc": "View aggregated conversation, automation, and SLA reports"},
    {"key": "manage_templates",  "label": "Widget Templates",          "desc": "Browse, apply, and import widget appearance templates"},
    {"key": "manage_languages",  "label": "Language Packs",            "desc": "Browse, apply, and import UI translation packs"},
    {"key": "manage_announcements", "label": "News & Notifications",   "desc": "Create and manage widget News/Notification items"},
    {"key": "manage_external_auth", "label": "External Auth Bridge (BETA)", "desc": "Configure verifying visitor identity against your own auth system"},
    {"key": "manage_static_pages", "label": "Static Pages",              "desc": "Create and edit standalone pages (Privacy Policy, Terms, etc.)"},
    {"key": "manage_seo_tools",   "label": "SEO Tools",                 "desc": "Enable/disable the SEO audit, link check and redirect tools for the support portal"},
    {"key": "manage_status_page", "label": "Status Page",               "desc": "Manage components and incidents on the public status page"},
]
PERMISSION_KEYS = {p["key"] for p in PERMISSIONS}


def agent_permissions(agent: Agent) -> set:
    """Admin gets everything, unconditionally. Otherwise: the agent's own
    individual permissions list UNION whatever its assigned CustomRole
    carries (see database.CustomRole's docstring) — additive, so a role
    provides the baseline and per-agent grants can still extend it."""
    if agent.role == "admin":
        return set(PERMISSION_KEYS)
    result = set()
    if agent.custom_role_id:
        from .database import CustomRole
        role = CustomRole.get_or_none(CustomRole.id == agent.custom_role_id)
        if role:
            try:
                role_perms = json.loads(role.permissions_json or "[]")
                if isinstance(role_perms, list):
                    result |= {p for p in role_perms if p in PERMISSION_KEYS}
            except Exception:
                pass
    try:
        perms = json.loads(agent.permissions or "[]")
        if isinstance(perms, list):
            result |= {p for p in perms if p in PERMISSION_KEYS}
    except Exception:
        pass
    return result


def has_permission(agent: Agent, perm: str) -> bool:
    return perm in agent_permissions(agent)


_COMMON_PASSWORDS = {
    "admin123", "password", "12345678", "qwerty123", "admin1234",
    "password1", "11111111", "123456789", "letmein1", "welcome1",
}


def validate_password_strength(plain: str) -> str | None:
    """Return an error message if the password is too weak, else None.
    Requires 8+ chars and at least two character classes."""
    if not plain or len(plain) < 8:
        return "Password must be at least 8 characters long"
    if plain.lower() in _COMMON_PASSWORDS:
        return "This password is too common, please choose a stronger one"
    classes = sum([
        any(c.islower() for c in plain),
        any(c.isupper() for c in plain),
        any(c.isdigit() for c in plain),
        any(not c.isalnum() for c in plain),
    ])
    if classes < 2:
        return "Password must include at least two of: lowercase, uppercase, digits, symbols"
    return None


# ── Login rate limiter ────────────────────────────────────────────────────────
# Sliding-window counter keyed on IP + username.
# After MAX_ATTEMPTS failures within WINDOW_SECONDS the key is locked for
# LOCKOUT_SECONDS; the counter resets automatically once that period expires.

_MAX_ATTEMPTS = config.rate_limits.login_max_attempts
_LOCKOUT_SECONDS = config.rate_limits.login_lockout_seconds  # also the lock duration after hitting the limit

_rl_store: dict[str, list[float]] = {}
_rl_lock = Lock()


def _rl_key(ip: str, username: str) -> str:
    return f"{ip}\x00{username.lower()}"


# ── In-memory backend (single-process fallback) ───────────────────────────────
def _check_login_rate_memory(ip: str, username: str) -> None:
    key = _rl_key(ip, username)
    now = time.monotonic()
    with _rl_lock:
        ts = [t for t in _rl_store.get(key, []) if now - t < _LOCKOUT_SECONDS]
        _rl_store[key] = ts
        if len(ts) >= _MAX_ATTEMPTS:
            retry_after = int(_LOCKOUT_SECONDS - (now - ts[0]))
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed attempts. Try again in {retry_after // 60 + 1} minutes.",
                headers={"Retry-After": str(max(retry_after, 1))},
            )


def _record_login_failure_memory(ip: str, username: str) -> None:
    key = _rl_key(ip, username)
    now = time.monotonic()
    with _rl_lock:
        ts = [t for t in _rl_store.get(key, []) if now - t < _LOCKOUT_SECONDS]
        ts.append(now)
        _rl_store[key] = ts


def _reset_login_rate_memory(ip: str, username: str) -> None:
    key = _rl_key(ip, username)
    with _rl_lock:
        _rl_store.pop(key, None)


# ── Redis backend (shared across workers / servers) ───────────────────────────
# A sorted set of failure timestamps per ip+username. This is what makes the
# lockout cluster-wide: 5 failures across ANY worker locks the account, instead
# of 5-per-worker (which on N workers would silently allow 5N brute-force tries).
def _login_redis_key(ip: str, username: str) -> str:
    return f"login_fail:{ip}\x00{username.lower()}"


def _check_login_rate_redis(client, ip: str, username: str) -> None:
    key = _login_redis_key(ip, username)
    now_ms = int(time.time() * 1000)
    client.zremrangebyscore(key, 0, now_ms - _LOCKOUT_SECONDS * 1000)
    count = client.zcard(key)
    if count >= _MAX_ATTEMPTS:
        oldest = client.zrange(key, 0, 0, withscores=True)
        oldest_ms = oldest[0][1] if oldest else now_ms
        retry_after = max(int(_LOCKOUT_SECONDS - (now_ms - oldest_ms) / 1000), 1)
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts. Try again in {retry_after // 60 + 1} minutes.",
            headers={"Retry-After": str(retry_after)},
        )


def _record_login_failure_redis(client, ip: str, username: str) -> None:
    key = _login_redis_key(ip, username)
    now_ms = int(time.time() * 1000)
    member = f"{now_ms}-{random.randint(0, 1_000_000)}"
    pipe = client.pipeline()
    pipe.zadd(key, {member: now_ms})
    pipe.pexpire(key, _LOCKOUT_SECONDS * 1000)
    pipe.execute()


def _reset_login_rate_redis(client, ip: str, username: str) -> None:
    client.delete(_login_redis_key(ip, username))


# ── Public API (dispatches to Redis when available, else memory) ──────────────
def check_login_rate(ip: str, username: str) -> None:
    """Raise HTTP 429 if this IP+username combo is currently locked out."""
    client = redis_bus.get_client()
    if client is not None:
        try:
            _check_login_rate_redis(client, ip, username)
            return
        except HTTPException:
            raise  # the lockout 429 — must propagate
        except Exception:
            pass   # Redis error — degrade to local check
    _check_login_rate_memory(ip, username)


def record_login_failure(ip: str, username: str) -> None:
    client = redis_bus.get_client()
    if client is not None:
        try:
            _record_login_failure_redis(client, ip, username)
            return
        except Exception:
            pass
    _record_login_failure_memory(ip, username)


def reset_login_rate(ip: str, username: str) -> None:
    client = redis_bus.get_client()
    if client is not None:
        try:
            _reset_login_rate_redis(client, ip, username)
            return
        except Exception:
            pass
    _reset_login_rate_memory(ip, username)


# Dummy hash used when username not found — keeps response time constant
# to prevent username enumeration via timing.
_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt()).decode()


_BCRYPT_MAX_BYTES = 72


def _bcrypt_bytes(plain: str) -> bytes:
    """bcrypt (>=4.0) raises ValueError on input over 72 bytes instead of the
    older libraries' silent truncation. Truncating here keeps that long-
    standing behavior so an overlong password 400s/401s normally instead of
    500ing the login or account-creation endpoint."""
    return plain.encode("utf-8")[:_BCRYPT_MAX_BYTES]


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_bcrypt_bytes(plain), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(_bcrypt_bytes(plain), hashed.encode())


def create_token(agent_id: int, role: str) -> str:
    payload = {
        "sub": str(agent_id),
        "role": role,
        "purpose": "session",
        "exp": utcnow() + timedelta(hours=_HOURS),
    }
    return jwt.encode(payload, _SECRET, algorithm="HS256")


_PENDING_2FA_MINUTES = 5


def create_pending_2fa_token(agent_id: int) -> str:
    """Issued right after a correct password but before the TOTP code is
    checked. Deliberately NOT a session token (see purpose check in
    get_current_agent/verify_ws_token below) so it can't be used to call any
    authenticated endpoint — its only valid use is the /login/2fa exchange."""
    payload = {
        "sub": str(agent_id),
        "purpose": "2fa_pending",
        "exp": utcnow() + timedelta(minutes=_PENDING_2FA_MINUTES),
    }
    return jwt.encode(payload, _SECRET, algorithm="HS256")


def decode_pending_2fa_token(token: str) -> int:
    payload = decode_token(token)
    if payload.get("purpose") != "2fa_pending":
        raise HTTPException(status_code=401, detail="Invalid or expired 2FA session, please log in again")
    return int(payload["sub"])


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, _SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


def get_current_agent(creds: HTTPAuthorizationCredentials = Depends(_bearer)) -> Agent:
    if not creds:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = decode_token(creds.credentials)
    # Whitelist, not blacklist: only a "session" purpose grants a session.
    # A pending-2FA token proves only the password step and must not be
    # usable as a substitute session token before the TOTP code is ever
    # checked — and any future non-session purpose (e.g. a password-reset
    # token) is rejected by default too, instead of silently passing through
    # because it merely isn't "2fa_pending". Mirrors reola_license_server/auth.py's
    # get_current_admin, which already uses this stricter form.
    if payload.get("purpose") != "session":
        raise HTTPException(status_code=401, detail="Invalid token")
    agent = Agent.get_or_none(Agent.id == int(payload["sub"]), Agent.is_active == True)
    if not agent:
        raise HTTPException(status_code=401, detail="User not found")
    return agent


def require_admin(agent: Agent = Depends(get_current_agent)) -> Agent:
    if agent.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return agent


def require_admin_2fa(agent: Agent = Depends(require_admin)) -> Agent:
    """Backups can overwrite the live database, so beyond the admin-role
    check they also require the account itself to have 2FA enabled. 2FA
    stays opt-in everywhere else — this is the one place it's enforced."""
    if not agent.totp_enabled:
        raise HTTPException(
            status_code=403,
            detail="Two-factor authentication must be enabled on your account to use backups. Enable it from your Profile page first.",
        )
    return agent


def require_permission(perm: str):
    def _dep(agent: Agent = Depends(get_current_agent)) -> Agent:
        if not has_permission(agent, perm):
            raise HTTPException(status_code=403, detail="You do not have permission to perform this action")
        return agent
    return _dep


def verify_ws_token(token: str) -> Agent | None:
    try:
        payload = decode_token(token)
        # Same whitelist rule as get_current_agent — only "session" purpose
        # authenticates a WS connection.
        if payload.get("purpose") != "session":
            return None
        return Agent.get_or_none(Agent.id == int(payload["sub"]), Agent.is_active == True)
    except Exception:
        return None


# ── Two-factor auth (TOTP) ────────────────────────────────────────────────────

_TOTP_ISSUER = "Reola Support"
_BACKUP_CODE_COUNT = 8


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=_TOTP_ISSUER)


def verify_totp_code(secret: str, code: str) -> bool:
    if not secret or not code:
        return False
    try:
        # valid_window=1 tolerates +/-30s of clock drift between server and
        # the authenticator app.
        return pyotp.TOTP(secret).verify(code.strip(), valid_window=1)
    except Exception:
        return False


def generate_backup_codes(count: int = _BACKUP_CODE_COUNT) -> list[str]:
    """One-time recovery codes, shown once at enrollment, for when the
    admin's authenticator device is unavailable."""
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(count)]


def hash_backup_codes(codes: list[str]) -> str:
    return json.dumps([hash_password(c) for c in codes])


def verify_and_consume_backup_code(agent: Agent, code: str) -> bool:
    """Check `code` against the agent's stored backup codes; on a match,
    remove it (one-time use) and persist immediately."""
    code = (code or "").strip()
    if not code:
        return False
    try:
        hashes = json.loads(agent.totp_backup_codes or "[]")
    except Exception:
        return False
    for h in hashes:
        if verify_password(code, h):
            hashes.remove(h)
            agent.totp_backup_codes = json.dumps(hashes)
            agent.save()
            return True
    return False
