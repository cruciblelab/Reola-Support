"""Admin-only backup/restore endpoints.

Deliberately gated with require_admin_2fa rather than the granular permission
system (require_permission) — see backup.py's module docstring for why this
feature carries more blast radius than anything else in the admin panel (it
can overwrite the live database) and must stay admin-only even as new
custom permissions are added elsewhere. require_admin_2fa additionally
requires the admin's own account to have TOTP enabled, since this is the one
feature in the app where a stolen session token alone shouldn't be enough.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import StreamingResponse, FileResponse

from ...database import Agent
from ...auth import require_admin_2fa
from ...clock import utcnow
from ... import backup as backup_mod
from ._base import router, _audit

# Generous but bounded — a misbehaving client can't force unlimited memory
# use, while legitimate backups (DB + every uploaded attachment) comfortably
# fit underneath it.
_MAX_RESTORE_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2GB


def _parse_components(components: str) -> list[str]:
    return [c.strip() for c in components.split(",") if c.strip()]


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(400, "Backup file is too large")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/backup/create")
def create_backup_endpoint(
    components: str = Form(...),
    password: str = Form(...),
    admin: Agent = Depends(require_admin_2fa),
):
    comps = _parse_components(components)
    try:
        data = backup_mod.create_backup(comps, password)
    except backup_mod.BackupError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "backup_create", "backup", None, ", ".join(comps))
    filename = f"reola-support-backup-{utcnow().strftime('%Y%m%d_%H%M%S')}.zip"
    return StreamingResponse(
        iter([data]),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/backup/restore")
async def restore_backup_endpoint(
    components: str = Form(...),
    password: str = Form(...),
    file: UploadFile = File(...),
    admin: Agent = Depends(require_admin_2fa),
):
    comps = _parse_components(components)
    data = await _read_limited(file, _MAX_RESTORE_UPLOAD_BYTES)
    try:
        result = backup_mod.restore_backup(data, comps, password)
    except backup_mod.BackupError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "backup_restore", "backup", None, ", ".join(result["applied"]))
    return result


@router.get("/backup/snapshots")
def list_snapshots_endpoint(admin: Agent = Depends(require_admin_2fa)):
    return backup_mod.list_snapshots()


@router.get("/backup/snapshots/{filename}")
def download_snapshot_endpoint(filename: str, admin: Agent = Depends(require_admin_2fa)):
    try:
        path = backup_mod.safe_snapshot_path(filename)
    except backup_mod.BackupError as e:
        raise HTTPException(400, str(e))
    if not path.is_file():
        raise HTTPException(404, "Snapshot not found")
    return FileResponse(path, media_type="application/zip", filename=filename)
