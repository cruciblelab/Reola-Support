"""API key generation, hashing and authentication for the public REST API.

Lives as its own top-level module (not inside routes/admin/ or routes/
public_api.py) for the same reason server/sla.py does: both the admin-side
key-management routes and the public API's auth dependency need this logic,
and having one import from the other's routes package would invert the
normal app -> routes layering.

Keys are high-entropy random tokens (secrets.token_urlsafe), not human-chosen
passwords, so they're hashed with SHA-256 rather than bcrypt: bcrypt is built
for low-entropy secrets and is deliberately slow, which would make every
public-API request pay an unnecessary cost, and its 72-byte input limit is
the wrong fit here anyway. A unique index on key_hash gives O(log n) lookup
with no separate per-row salt needed, since the input is already unguessable.
"""
from __future__ import annotations
import hashlib
import json
import secrets
from typing import Optional

from .database import ApiKey
from .clock import utcnow

_PREFIX = "stk_"
_SECRET_BYTES = 32


def _hash(raw_secret: str) -> str:
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


def generate_key() -> tuple[str, str, str]:
    """Returns (full_secret, display_prefix, key_hash).

    full_secret is shown to the admin exactly once at creation time and is
    never stored — only its hash is persisted. display_prefix is a short,
    non-secret slice of it stored alongside the hash so the admin can later
    tell keys apart in a list without ever seeing the secret again.
    """
    full_secret = _PREFIX + secrets.token_urlsafe(_SECRET_BYTES)
    display_prefix = full_secret[:12]
    return full_secret, display_prefix, _hash(full_secret)


def authenticate(raw_key: str) -> Optional[ApiKey]:
    """Look up an enabled ApiKey by its raw secret, or None if invalid/disabled.

    Updates last_used_at on success — best-effort activity tracking, not a
    security control, so no need to fail the request if this write races.
    """
    if not raw_key:
        return None
    key = ApiKey.get_or_none(ApiKey.key_hash == _hash(raw_key))
    if key is None or not key.is_enabled:
        return None
    ApiKey.update(last_used_at=utcnow()).where(ApiKey.id == key.id).execute()
    return key


def has_scope(key: ApiKey, scope: str) -> bool:
    try:
        scopes = json.loads(key.scopes or "[]")
    except Exception:
        scopes = []
    return scope in scopes
