from __future__ import annotations
import os
import re
import uuid
import mimetypes
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Query, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from ..config import config
from ..auth import get_current_agent, decode_token, _bearer
from ..database import Message, Conversation
from ..ws_manager import manager
from .. import ratelimit
from .. import seclog
from ..settings_cache import get_settings
from datetime import datetime
from ..clock import utcnow

router = APIRouter(prefix="/api/files")

# Headers added to every served upload. nosniff stops browsers from
# ignoring our declared content-type and rendering an upload (e.g. a
# mislabeled .txt/.svg) as HTML/script in the response context.
# Content-Disposition base — filename appended per-request in serve_file()
# to force download instead of inline rendering, preventing SVG/HTML XSS.
_SERVE_HEADERS = {"X-Content-Type-Options": "nosniff"}

# Absolute path so it never depends on CWD
UPLOAD_DIR = (Path(__file__).parent.parent.parent / "uploads").resolve()
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

_IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp"}
# All allowed extensions (union of image + file lists from config is checked at
# upload time; at serve time we re-derive from config to stay in sync)
_SAFE_FILENAME_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."
)

# visitor_id is generated client-side as "v4_" + 32 lowercase hex chars
# (see static/widget.js). Validating against that exact shape here is cheap
# defense-in-depth: it caps the path-param length and rejects obvious junk
# before it ever reaches a DB lookup. NOTE: this is NOT about SQL injection —
# Peewee parameterises the query — it's just early rejection of malformed /
# oversized input on a public, unauthenticated endpoint.
_VISITOR_ID_RE = re.compile(r"^v4_[0-9a-f]{32}$")

# Magic byte signatures for image types.
# Each entry is a tuple of valid leading byte sequences for that extension.
_MAGIC_BYTES: dict[str, tuple[bytes, ...]] = {
    "jpg":  (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png":  (b"\x89PNG\r\n\x1a\n",),
    "gif":  (b"GIF87a", b"GIF89a"),
    "webp": (b"RIFF",),  # extra check: bytes[8:12] == b"WEBP" done below
}


def _check_image_magic(ext: str, data: bytes) -> bool:
    """Return True if `data` starts with a recognised magic sequence for `ext`."""
    sigs = _MAGIC_BYTES.get(ext)
    if not sigs:
        return True  # non-image extension, skip magic check
    for sig in sigs:
        if data.startswith(sig):
            if ext == "webp" and len(data) >= 12 and data[8:12] != b"WEBP":
                return False
            return True
    return False


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _size_limit(ext: str) -> int:
    if ext in _IMAGE_EXTS:
        return config.limits.max_image_size_mb * 1024 * 1024
    return config.limits.max_file_size_mb * 1024 * 1024


async def _read_limited(file, limit: int, mb_label: int) -> bytes:
    """Read an UploadFile in chunks, aborting the moment the configured size
    limit is exceeded.

    `await file.read()` with no argument reads the ENTIRE body into memory
    before any size check can run — the previous code did exactly that, then
    checked len(content) > size_limit afterwards. That check is too late: a
    caller could send an arbitrarily large body (no Content-Length needed —
    chunked transfer-encoding works fine) and the server would fully buffer
    it before rejecting, which is a straightforward memory/disk exhaustion
    DoS. Reading in bounded chunks and bailing out as soon as the running
    total crosses the limit means we never hold more than ~1 chunk over the
    allowed size in memory.
    """
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024  # 1MB
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(400, f"File size cannot exceed {mb_label}MB")
        chunks.append(chunk)
    return b"".join(chunks)


def _precheck_content_length(request: Request, limit: int, mb_label: int) -> None:
    """Cheap early rejection when the client sends an honest Content-Length
    that already exceeds the limit, so we don't even start reading the body.
    This is a courtesy, not the real guard — _read_limited() is what
    actually enforces the cap, since Content-Length can be absent (chunked
    transfer-encoding) or lied about."""
    cl = request.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > limit:
                raise HTTPException(400, f"File size cannot exceed {mb_label}MB")
        except ValueError:
            pass


def _safe_serve_path(filename: str) -> Path:
    """Resolve filename to an absolute path that must be inside UPLOAD_DIR.
    Raises HTTPException 400 on obviously bad input, 403 on traversal attempt."""
    # Reject any filename that contains separators or non-safe chars upfront
    # (uploaded files are always uuid4.ext so this also rejects legacy junk)
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, "Invalid filename")
    if not all(c in _SAFE_FILENAME_CHARS for c in filename):
        raise HTTPException(400, "Invalid filename")
    resolved = (UPLOAD_DIR / filename).resolve()
    # Must be strictly inside UPLOAD_DIR (trailing sep prevents prefix collision)
    if not str(resolved).startswith(str(UPLOAD_DIR) + os.sep):
        raise HTTPException(403, "Access denied")
    return resolved


@router.post("/upload/visitor/{visitor_id}")
async def visitor_upload(visitor_id: str, request: Request, file: UploadFile = File(...)):
    # Cheap format guard before any DB work — reject anything that isn't the
    # exact visitor_id shape the widget produces (caps length, blocks junk).
    if not _VISITOR_ID_RE.match(visitor_id):
        raise HTTPException(400, "Invalid visitor id")

    # Public, unauthenticated endpoint — cap uploads per IP so it can't be
    # used to fill the disk or hammer storage. 20 uploads / 10 min is well
    # above any real chat usage pattern.
    client_ip = seclog.client_ip(request)
    if not ratelimit.allow(
        f"upload:{client_ip}",
        max_count=config.rate_limits.upload_max,
        window_seconds=config.rate_limits.upload_window_seconds,
    ):
        raise HTTPException(429, "Too many uploads — please slow down.")

    # Reject uploads from visitors with no active conversation — prevents
    # anonymous file storage abuse by random callers who know (or guess) a
    # visitor_id but have no real chat session open.
    conv = Conversation.get_or_none(
        Conversation.visitor_id == visitor_id,
        Conversation.status != "closed"
    )
    if not conv:
        raise HTTPException(403, "No active conversation for this visitor")

    # Optional admin-configured gate: only meaningful when both
    # require_chat_email_verification and restrict_uploads_until_verified are
    # on. Chat itself is never blocked on verification (see routes/chat.py) —
    # this is the one place an admin can opt into restricting something.
    settings = get_settings()
    if (settings.get("require_chat_email_verification") == "true"
            and settings.get("restrict_uploads_until_verified") == "true"
            and not conv.visitor_email_verified):
        raise HTTPException(403, "Please confirm your e-mail address before sending files.")

    ext = _ext(file.filename or "")
    if ext not in config.limits.allowed_file_types:
        raise HTTPException(400, f"File type not allowed: {ext}")

    size_limit = _size_limit(ext)
    mb = size_limit // (1024 * 1024)
    _precheck_content_length(request, size_limit, mb)
    content = await _read_limited(file, size_limit, mb)

    # Magic byte check — prevents renaming malware.exe → malware.jpg
    if ext in _IMAGE_EXTS and not _check_image_magic(ext, content):
        raise HTTPException(400, "File content does not match its extension")

    safe_name = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / safe_name
    dest.write_bytes(content)

    url = f"/api/files/serve/{safe_name}"

    if conv:
        msg = Message.create(
            conversation=conv,
            sender_type="visitor",
            sender_id=visitor_id,
            sender_name=conv.visitor_name,
            content="",
            file_url=url,
            file_name=file.filename,
            file_size=len(content),
        )
        Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()
        payload = {
            "type": "message",
            "conversation_id": conv.id,
            "message": {
                "id": msg.id,
                "sender_type": "visitor",
                "sender_name": conv.visitor_name,
                "content": "",
                "file_url": url,
                "file_name": file.filename,
                "created_at": msg.created_at.isoformat(),
            }
        }
        await manager.broadcast_to_watchers(conv.id, payload)
        await manager.broadcast_to_agents(payload)

    return {"url": url, "filename": file.filename, "size": len(content)}


@router.post("/upload/agent/{conversation_id}")
async def agent_upload(
    conversation_id: int,
    request: Request,
    file: UploadFile = File(...),
    agent=Depends(get_current_agent)
):
    ext = _ext(file.filename or "")
    if ext not in config.limits.allowed_file_types:
        raise HTTPException(400, f"File type not allowed: {ext}")

    size_limit = _size_limit(ext)
    mb = size_limit // (1024 * 1024)
    _precheck_content_length(request, size_limit, mb)
    content = await _read_limited(file, size_limit, mb)

    # Magic byte check — prevents renaming malware.exe → malware.jpg
    if ext in _IMAGE_EXTS and not _check_image_magic(ext, content):
        raise HTTPException(400, "File content does not match its extension")

    safe_name = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / safe_name
    dest.write_bytes(content)

    url = f"/api/files/serve/{safe_name}"

    conv = Conversation.get_or_none(Conversation.id == conversation_id)
    if conv:
        msg = Message.create(
            conversation=conv,
            sender_type="agent",
            sender_id=str(agent.id),
            sender_name=agent.display_name or agent.username,
            content="",
            file_url=url,
            file_name=file.filename,
            file_size=len(content),
        )
        Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()
        payload = {
            "type": "message",
            "conversation_id": conv.id,
            "message": {
                "id": msg.id,
                "sender_type": "agent",
                "sender_name": agent.display_name or agent.username,
                "content": "",
                "file_url": url,
                "file_name": file.filename,
                "created_at": msg.created_at.isoformat(),
            }
        }
        await manager.send_to_visitor(conv.visitor_id, payload)
        await manager.broadcast_to_watchers(conv.id, payload)

    return {"url": url, "filename": file.filename, "size": len(content)}


def _authorize_file_access(filename: str, vid: str | None, token: str | None, creds: HTTPAuthorizationCredentials | None) -> None:
    """A served file always belongs to exactly one conversation (via the
    Message row that recorded the upload). Only two parties may fetch it:
      - a logged-in agent (any agent token is enough; agents can already
        see every conversation's messages in the admin panel), or
      - the visitor who owns the conversation the file was attached to,
        identified by visitor_id passed via ?vid=...

    Agent auth is accepted either as a normal Authorization header (API
    clients) or as a ?token= query param, since plain <img>/<a> navigation
    from the admin panel can't attach custom headers.

    Files with no matching Message row (orphaned/never attached, e.g. an
    upload that failed to attach to a conversation) are only served to
    authenticated agents, since there's no visitor to check against.
    """
    agent_jwt = creds.credentials if creds else token
    if agent_jwt:
        try:
            decode_token(agent_jwt)
            return  # any valid agent/admin session can view any attachment
        except HTTPException:
            pass  # fall through to visitor check

    url = f"/api/files/serve/{filename}"
    msg = Message.get_or_none(Message.file_url == url)
    if msg is None:
        raise HTTPException(403, "Access denied")
    conv = Conversation.get_or_none(Conversation.id == msg.conversation_id)
    if conv is None or not vid or vid != conv.visitor_id:
        raise HTTPException(403, "Access denied")


@router.get("/serve/{filename}")
def serve_file(
    filename: str,
    vid: str | None = Query(default=None, description="Visitor ID, required for non-agent access"),
    token: str | None = Query(default=None, description="Agent JWT, for plain browser navigation/img tags"),
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    path = _safe_serve_path(filename)
    ext = _ext(filename)
    allowed = set(config.limits.allowed_file_types) | _IMAGE_EXTS
    if ext not in allowed:
        raise HTTPException(403, "Access denied")
    if not path.is_file():
        raise HTTPException(404, "File not found")
    _authorize_file_access(filename, vid, token, creds)
    mime, _ = mimetypes.guess_type(str(path))
    return FileResponse(
        str(path),
        media_type=mime or "application/octet-stream",
        filename=filename,
        headers={
            **_SERVE_HEADERS,
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )



