"""Public API key admin CRUD.

The raw secret is generated and returned exactly once, on creation; every
other response (list/update) only ever exposes key_prefix, never key_hash or
the secret itself. See server/api_keys.py for the generation/hashing logic
shared with the public API's auth dependency (routes/public_api.py).
"""
from __future__ import annotations
import json
from fastapi import Depends, HTTPException

from ...database import Agent, ApiKey
from ...auth import require_permission
from ... import api_keys as api_keys_lib
from ._base import router, _audit, _was_set
from ._schemas import *  # noqa: F401,F403  (request models)

_VALID_SCOPES = {"read", "write"}


def _key_dict(k: ApiKey) -> dict:
    try:
        scopes = json.loads(k.scopes or "[]")
    except Exception:
        scopes = []
    return {
        "id": k.id,
        "name": k.name,
        "key_prefix": k.key_prefix,
        "scopes": scopes,
        "is_enabled": k.is_enabled,
        "created_at": k.created_at.isoformat(),
        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
    }


def _clean_scopes(scopes) -> list:
    cleaned = sorted({s for s in (scopes or []) if s in _VALID_SCOPES})
    if not cleaned:
        raise HTTPException(400, "At least one valid scope (read, write) is required")
    return cleaned


@router.get("/api-keys")
def list_api_keys(admin: Agent = Depends(require_permission("manage_api_keys"))):
    return [_key_dict(k) for k in ApiKey.select().order_by(ApiKey.created_at.desc())]


@router.post("/api-keys")
def create_api_key(req: ApiKeyCreate, admin: Agent = Depends(require_permission("manage_api_keys"))):
    scopes = _clean_scopes(req.scopes)
    full_secret, prefix, key_hash = api_keys_lib.generate_key()
    k = ApiKey.create(
        name=req.name, key_prefix=prefix, key_hash=key_hash,
        scopes=json.dumps(scopes), created_by=admin,
    )
    _audit(admin.display_name or admin.username, "api_key_create", "api_key", k.id, req.name)
    # The only response that will ever contain the raw secret.
    return {**_key_dict(k), "secret": full_secret}


@router.patch("/api-keys/{key_id}")
def update_api_key(key_id: int, req: ApiKeyUpdate, admin: Agent = Depends(require_permission("manage_api_keys"))):
    k = ApiKey.get_or_none(ApiKey.id == key_id)
    if not k:
        raise HTTPException(404, "API key not found")
    updates = {}
    if req.name is not None:
        updates["name"] = req.name
    if _was_set(req, "scopes"):
        updates["scopes"] = json.dumps(_clean_scopes(req.scopes))
    if req.is_enabled is not None:
        updates["is_enabled"] = req.is_enabled
    if updates:
        ApiKey.update(**updates).where(ApiKey.id == key_id).execute()
    return {"ok": True}


@router.delete("/api-keys/{key_id}")
def delete_api_key(key_id: int, admin: Agent = Depends(require_permission("manage_api_keys"))):
    k = ApiKey.get_or_none(ApiKey.id == key_id)
    if not k:
        raise HTTPException(404, "API key not found")
    ApiKey.delete().where(ApiKey.id == key_id).execute()
    _audit(admin.display_name or admin.username, "api_key_delete", "api_key", key_id, k.name)
    return {"ok": True}
