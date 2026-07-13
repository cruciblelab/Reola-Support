"""External Auth Bridge admin surface (BETA): configure verifying visitor
identity against the customer's own auth system, and a "test token" endpoint
that runs a sample token through the real validation path so an admin can
confirm their setup without waiting for a live visitor.

See server/external_auth.py for the actual verification logic — this module
is just the HTTP layer over it, mirroring routes/admin/templates.py's shape.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ... import external_auth
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)

# Secrets are write-only from the admin UI's perspective: GET responses
# never echo them back, only whether each is currently set, so a config
# screenshot/cloud-permission slip doesn't leak the secret itself.
_SECRET_FIELDS = ("hmac_secret", "public_key_pem", "simple_hash_secret", "webhook_headers_json")


def _public_config(cfg: dict) -> dict:
    out = {k: v for k, v in cfg.items() if k not in _SECRET_FIELDS}
    out["secrets_set"] = {f: bool(cfg.get(f)) for f in _SECRET_FIELDS}
    return out


@router.get("/external-auth/config")
def get_external_auth_config(admin: Agent = Depends(require_permission("manage_external_auth"))):
    return _public_config(external_auth.get_config())


@router.put("/external-auth/config")
def update_external_auth_config(req: ExternalAuthConfigUpdate,
                                 admin: Agent = Depends(require_permission("manage_external_auth"))):
    updates = req.model_dump(exclude_unset=True)
    try:
        cfg = external_auth.save_config(updates)
    except external_auth.ExternalAuthError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "external_auth_config_update", "external_auth", None,
           f"mode={cfg.get('mode')} enabled={cfg.get('enabled')}")
    return _public_config(cfg)


@router.post("/external-auth/test")
async def test_external_auth(req: ExternalAuthTestRequest,
                              admin: Agent = Depends(require_permission("manage_external_auth"))):
    """Runs a sample token/identity through the real verification path. This
    is a static, one-shot check against the *current* saved config — not a
    live production guarantee. The admin UI must show a persistent
    disclaimer to that effect alongside this result."""
    payload = {
        "token": req.token, "user_id": req.user_id,
        "name": req.name, "email": req.email, "hash": req.hash,
    }
    try:
        claims = await external_auth.verify(payload)
    except external_auth.ExternalAuthError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "claims": claims}
