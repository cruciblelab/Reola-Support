"""Backup / restore for Reola Support.

Produces and consumes a single .zip archive with up to three independently
selectable components:

  - "database": a consistent snapshot of the live database. SQLite uses the
    sqlite3 backup API (not a plain file copy) so a concurrent WAL writer
    can never produce a half-written snapshot. Postgres/MySQL use pg_dump /
    mysqldump if the client binary is available on the host.
  - "uploads": everything in the uploads/ directory (chat file attachments).
  - "config": config.yml only.

Secrets (.env: SECRET_KEY, DATA_ENCRYPTION_KEY, ADMIN_PASSWORD) are never
included in any component — only config.yml, which the installer never
writes secrets into.

Message/Conversation PII columns are encrypted at rest with a key that lives
in .env, not in the database file. Since the database component is a raw
file-level snapshot (not a row-by-row ORM export), the ciphertext in the
backup stays ciphertext — restoring it onto a server with a *different*
DATA_ENCRYPTION_KEY than the one that made the backup will leave every
encrypted field permanently undecryptable. Carrying over .env is the
operator's responsibility; this module deliberately never touches it.

On top of that, the whole archive is wrapped in its own password-based
encryption layer (see _encrypt_archive/_decrypt_archive below) — a key
derived from a password the admin chooses at backup time, NOT
DATA_ENCRYPTION_KEY or any other server secret. The point is that the
resulting .zip file is unreadable by anyone — including someone who steals
the file off disk or out of object storage — without that password, which
is never stored anywhere on the server.
"""
from __future__ import annotations
import base64
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from .config import config
from .clock import utcnow
from .auth import validate_password_strength

REPO_ROOT = Path(__file__).parent.parent.resolve()
UPLOAD_DIR = (REPO_ROOT / "uploads").resolve()
CONFIG_PATH = Path(os.environ.get("REOLA_SUPPORT_CONFIG", str(REPO_ROOT / "config.yml"))).resolve()
SNAPSHOT_DIR = (REPO_ROOT / "data" / "pre_restore_snapshots").resolve()

VALID_COMPONENTS = {"database", "uploads", "config"}
_SAFE_SNAPSHOT_RE = re.compile(r"^[A-Za-z0-9_.-]+\.zip$")
# Each pre-restore snapshot is a full database+uploads dump, so without a
# cap, repeated restores would grow data/pre_restore_snapshots/ unbounded.
_MAX_SNAPSHOTS = 10

_ENC_MAGIC = b"STBK1"
_ENC_SALT_LEN = 16
_ENC_PBKDF2_ITERATIONS = 390_000


class BackupError(Exception):
    pass


# ── Password-based archive encryption ──────────────────────────────────────

def _derive_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=_ENC_PBKDF2_ITERATIONS)
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


def _encrypt_archive(data: bytes, password: str) -> bytes:
    salt = os.urandom(_ENC_SALT_LEN)
    token = Fernet(_derive_key(password, salt)).encrypt(data)
    return _ENC_MAGIC + salt + token


def _decrypt_archive(blob: bytes, password: str) -> bytes:
    prefix_len = len(_ENC_MAGIC) + _ENC_SALT_LEN
    if len(blob) < prefix_len or blob[:len(_ENC_MAGIC)] != _ENC_MAGIC:
        raise BackupError("Not a valid Reola Support backup file")
    salt = blob[len(_ENC_MAGIC):prefix_len]
    token = blob[prefix_len:]
    try:
        return Fernet(_derive_key(password, salt)).decrypt(token)
    except InvalidToken:
        raise BackupError("Incorrect backup password, or the file is corrupted")


# ── Database snapshot ──────────────────────────────────────────────────────

def _dump_sqlite() -> tuple[str, bytes]:
    src_path = Path(config.database.path).resolve()
    if not src_path.exists():
        raise BackupError("Database file not found")
    fd, tmp_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(str(src_path))
        dst = sqlite3.connect(tmp_path)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        return "database.db", Path(tmp_path).read_bytes()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _run_dump(cmd: list[str], env_extra: dict | None = None) -> bytes:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    try:
        result = subprocess.run(cmd, capture_output=True, env=env, timeout=300)
    except FileNotFoundError:
        raise BackupError(f"{cmd[0]} is not installed on this server — cannot back up a {config.database.type} database.")
    if result.returncode != 0:
        raise BackupError(f"{cmd[0]} failed: {result.stderr.decode(errors='replace')[:500]}")
    return result.stdout


def _dump_database() -> tuple[str, bytes]:
    db_type = config.database.type.lower()
    if db_type == "sqlite":
        return _dump_sqlite()
    db_cfg = config.database
    if db_type in ("postgres", "postgresql"):
        data = _run_dump(
            ["pg_dump", "-h", db_cfg.host, "-p", str(db_cfg.port),
             "-U", db_cfg.username, "-d", db_cfg.name, "--no-owner", "--no-privileges"],
            env_extra={"PGPASSWORD": db_cfg.password},
        )
        return "database.sql", data
    if db_type == "mysql":
        data = _run_dump(
            ["mysqldump", "-h", db_cfg.host, "-P", str(db_cfg.port),
             "-u", db_cfg.username, db_cfg.name],
            env_extra={"MYSQL_PWD": db_cfg.password},
        )
        return "database.sql", data
    raise BackupError(f"Unsupported database type: {db_type}")


def _restore_external_db(db_type: str, sql_bytes: bytes) -> None:
    db_cfg = config.database
    fd, tmp_path = tempfile.mkstemp(suffix=".sql")
    os.close(fd)
    try:
        Path(tmp_path).write_bytes(sql_bytes)
        if db_type in ("postgres", "postgresql"):
            cmd = ["psql", "-h", db_cfg.host, "-p", str(db_cfg.port),
                   "-U", db_cfg.username, "-d", db_cfg.name, "-f", tmp_path]
            env_extra = {"PGPASSWORD": db_cfg.password}
        elif db_type == "mysql":
            cmd = ["mysql", "-h", db_cfg.host, "-P", str(db_cfg.port),
                   "-u", db_cfg.username, db_cfg.name]
            env_extra = {"MYSQL_PWD": db_cfg.password}
        else:
            raise BackupError(f"Unsupported database type: {db_type}")
        env = os.environ.copy()
        env.update(env_extra)
        try:
            if db_type == "mysql":
                with open(tmp_path, "rb") as f:
                    result = subprocess.run(cmd, stdin=f, capture_output=True, env=env, timeout=600)
            else:
                result = subprocess.run(cmd, capture_output=True, env=env, timeout=600)
        except FileNotFoundError:
            raise BackupError(f"Required database client for {db_type} is not installed on this server.")
        if result.returncode != 0:
            raise BackupError(f"Database restore failed: {result.stderr.decode(errors='replace')[:500]}")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


# ── Create ──────────────────────────────────────────────────────────────────

def _build_zip(components: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        db_type = None
        if "database" in components:
            name, data = _dump_database()
            zf.writestr(f"database/{name}", data)
            db_type = config.database.type.lower()
        if "uploads" in components and UPLOAD_DIR.exists():
            for f in UPLOAD_DIR.rglob("*"):
                if f.is_file():
                    zf.write(f, f"uploads/{f.relative_to(UPLOAD_DIR)}")
        if "config" in components and CONFIG_PATH.exists():
            zf.write(CONFIG_PATH, "config/config.yml")
        manifest = {
            "version": 1,
            "app": "reola-support",
            "created_at": utcnow().isoformat(),
            "components": components,
            "db_type": db_type,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return buf.getvalue()


def create_backup(components: list[str], password: str) -> bytes:
    components = [c for c in components if c in VALID_COMPONENTS]
    if not components:
        raise BackupError("No valid components selected")
    pw_err = validate_password_strength(password)
    if pw_err:
        raise BackupError(pw_err)
    return _encrypt_archive(_build_zip(components), password)


# ── Restore ───────────────────────────────────────────────────────────────

def _read_manifest(zf: zipfile.ZipFile) -> dict:
    if "manifest.json" not in zf.namelist():
        raise BackupError("Not a valid backup file (missing manifest.json)")
    try:
        manifest = json.loads(zf.read("manifest.json"))
    except Exception:
        raise BackupError("Corrupt manifest.json")
    # "supporttawk" is the pre-rebrand manifest tag — accepted so backups
    # taken before the Reola Support rename still restore correctly.
    if manifest.get("app") not in ("reola-support", "supporttawk"):
        raise BackupError("This file was not produced by Reola Support's backup feature")
    return manifest


def _check_no_path_traversal(zf: zipfile.ZipFile) -> None:
    for name in zf.namelist():
        if name.startswith("/") or name.startswith("\\") or ".." in Path(name).parts:
            raise BackupError(f"Unsafe path in backup archive: {name}")


def _extract_member(zf: zipfile.ZipFile, member: str, dest_dir: Path) -> None:
    """Extract one member into dest_dir, refusing to write outside it."""
    rel = member.split("/", 1)[1] if "/" in member else member
    target = (dest_dir / rel).resolve()
    dest_root = dest_dir.resolve()
    if target != dest_root and not str(target).startswith(str(dest_root) + os.sep):
        raise BackupError(f"Unsafe path in backup archive: {member}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with zf.open(member) as src, open(target, "wb") as dst:
        shutil.copyfileobj(src, dst)


def restore_backup(zip_bytes: bytes, components: list[str], password: str) -> dict:
    components = [c for c in components if c in VALID_COMPONENTS]
    if not components:
        raise BackupError("No valid components selected")

    decrypted = _decrypt_archive(zip_bytes, password)

    try:
        zf = zipfile.ZipFile(io.BytesIO(decrypted))
    except zipfile.BadZipFile:
        raise BackupError("Not a valid zip file")

    manifest = _read_manifest(zf)
    _check_no_path_traversal(zf)
    available = set(manifest.get("components", []))
    missing = [c for c in components if c not in available]
    if missing:
        raise BackupError(f"This backup file does not contain: {', '.join(missing)}")

    # Pre-restore safety snapshot of whatever is about to be overwritten,
    # taken BEFORE any destructive write — if the restore turns out to be a
    # mistake, this is what undoes it. Encrypted with the same password just
    # used to unlock the upload above (there's no separate snapshot password
    # — nothing server-side ever stores either one). Best-effort: a fresh
    # install with nothing to snapshot yet must not block the restore.
    snapshot_name = None
    try:
        snapshot_bytes = create_backup(components, password)
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        snapshot_name = f"pre_restore_{utcnow().strftime('%Y%m%d_%H%M%S')}.zip"
        (SNAPSHOT_DIR / snapshot_name).write_bytes(snapshot_bytes)
        _prune_old_snapshots()
    except BackupError:
        snapshot_name = None

    applied = []
    restart_required = False

    if "uploads" in components:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        for member in zf.namelist():
            if member.startswith("uploads/") and not member.endswith("/"):
                _extract_member(zf, member, UPLOAD_DIR)
        applied.append("uploads")

    if "config" in components and "config/config.yml" in zf.namelist():
        fd, tmp_path = tempfile.mkstemp(dir=str(CONFIG_PATH.parent))
        os.close(fd)
        Path(tmp_path).write_bytes(zf.read("config/config.yml"))
        os.replace(tmp_path, str(CONFIG_PATH))
        applied.append("config")
        restart_required = True

    if "database" in components:
        db_type = manifest.get("db_type") or config.database.type.lower()
        if db_type == "sqlite":
            member = "database/database.db"
            if member not in zf.namelist():
                raise BackupError("Backup archive has no database/database.db entry")
            data = zf.read(member)
            fd, tmp_path = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            Path(tmp_path).write_bytes(data)
            try:
                test = sqlite3.connect(tmp_path)
                test.execute("PRAGMA integrity_check").fetchone()
                test.close()
            except Exception as e:
                os.unlink(tmp_path)
                raise BackupError(f"Backup database file failed validation: {e}")
            dest_path = Path(config.database.path).resolve()
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            # os.replace is an atomic rename: the currently-running process's
            # already-open connections keep pointing at the old (unlinked)
            # file until restart, so this can't corrupt a live WAL-mode
            # connection — the new file only takes effect after a restart,
            # which is why this always sets restart_required.
            os.replace(tmp_path, str(dest_path))
        else:
            member = "database/database.sql"
            if member not in zf.namelist():
                raise BackupError("Backup archive has no database/database.sql entry")
            _restore_external_db(db_type, zf.read(member))
        applied.append("database")
        restart_required = True

    return {
        "ok": True,
        "applied": applied,
        "restart_required": restart_required,
        "safety_snapshot": snapshot_name,
    }


# ── Safety snapshots ────────────────────────────────────────────────────────

def _prune_old_snapshots() -> None:
    snapshots = sorted(SNAPSHOT_DIR.glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in snapshots[_MAX_SNAPSHOTS:]:
        try:
            f.unlink()
        except OSError:
            pass


def list_snapshots() -> list[dict]:
    if not SNAPSHOT_DIR.exists():
        return []
    out = []
    for f in sorted(SNAPSHOT_DIR.glob("*.zip"), reverse=True):
        st = f.stat()
        out.append({
            "filename": f.name,
            "size": st.st_size,
            "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
        })
    return out


def safe_snapshot_path(filename: str) -> Path:
    if not filename or not _SAFE_SNAPSHOT_RE.match(filename):
        raise BackupError("Invalid filename")
    resolved = (SNAPSHOT_DIR / filename).resolve()
    if not str(resolved).startswith(str(SNAPSHOT_DIR.resolve()) + os.sep):
        raise BackupError("Invalid filename")
    return resolved
