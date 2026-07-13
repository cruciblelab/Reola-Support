"""
Field-level encryption for sensitive data at rest.

Chat messages, visitor names/emails and internal notes are encrypted in the
database with AES (via Fernet). The key is derived from DATA_ENCRYPTION_KEY
(or SECRET_KEY as a fallback) so that anyone who only copies the SQLite file
cannot read conversation contents.

Values are stored with an "enc:v1:" prefix. Reads transparently decrypt
prefixed values and pass through any legacy plaintext unchanged, so the
feature can be enabled on an existing database and migrated gradually.
"""
from __future__ import annotations
import base64
import hashlib
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

_PREFIX = "enc:v1:"


def derive_fernet(raw: str) -> Fernet:
    """Derive a stable Fernet from an arbitrary-length secret string."""
    digest = hashlib.sha256((raw or "").encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _primary_raw() -> str:
    # Prefer a dedicated data key; fall back to the JWT secret key.
    raw = os.environ.get("DATA_ENCRYPTION_KEY") or os.environ.get("SECRET_KEY") or ""
    if not raw:
        # Last resort: read from config (covers non-env deployments).
        try:
            from .config import config
            raw = config.server.secret_key or ""
        except Exception:
            raw = ""
    return raw


def _old_raws() -> list[str]:
    """Previous data keys kept alive for decryption during/after a key
    rotation. Set DATA_ENCRYPTION_KEYS_OLD to a comma-separated list of the
    superseded secrets so values not yet re-encrypted still read correctly."""
    blob = os.environ.get("DATA_ENCRYPTION_KEYS_OLD", "")
    return [p.strip() for p in blob.split(",") if p.strip()]


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    """The current (primary) key — always used for encryption."""
    return derive_fernet(_primary_raw())


@lru_cache(maxsize=1)
def _decrypt_ring() -> tuple[Fernet, ...]:
    """Primary key first, then any retired keys, all tried in turn on read."""
    return tuple(derive_fernet(r) for r in [_primary_raw(), *_old_raws()])


def encrypt(value: str) -> str:
    """Encrypt a string. Empty/None values are returned untouched so that
    default="" columns and equality checks stay clean."""
    if value is None or value == "":
        return value
    if isinstance(value, str) and value.startswith(_PREFIX):
        return value  # already encrypted, never double-encrypt
    token = _fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt(value: str) -> str:
    """Decrypt a value produced by encrypt(). Legacy plaintext (no prefix)
    is returned as-is for backward compatibility. Each key in the ring
    (current, then retired) is tried so data encrypted under a previous key
    still reads correctly mid-rotation."""
    if value is None or value == "":
        return value
    if not isinstance(value, str) or not value.startswith(_PREFIX):
        return value  # legacy plaintext
    token = value[len(_PREFIX):].encode("ascii")
    for fernet in _decrypt_ring():
        try:
            return fernet.decrypt(token).decode("utf-8")
        except InvalidToken:
            continue
    # No key in the ring could decrypt it — return the raw stored value
    # rather than crashing the whole request. This most often means
    # DATA_ENCRYPTION_KEYS_OLD is missing/wrong mid-rotation, or SECRET_KEY
    # changed while DATA_ENCRYPTION_KEY was never set (see _primary_raw's
    # fallback) — log loudly so that shows up as "decryption failing" in the
    # logs instead of silently masquerading as "invalid token"/"no data" at
    # whatever feature happens to read this field next.
    try:
        from .observability import logger
        logger.error(
            "crypto.decrypt: no key in the ring could decrypt a value (%d bytes) — "
            "check DATA_ENCRYPTION_KEY/DATA_ENCRYPTION_KEYS_OLD; returning raw ciphertext",
            len(token),
        )
    except Exception:
        pass
    return value


def is_encrypted(value: str) -> bool:
    return isinstance(value, str) and value.startswith(_PREFIX)
