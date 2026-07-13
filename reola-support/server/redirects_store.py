"""301/302 redirect store + resolver for the public support portal — part of
the optional SEO Tools feature.

The whole feature is gated behind the 'seo_tools_enabled' setting: enabled()
reads it (from the settings cache, so it's a hot-path-cheap check) and both the
resolver and the redirect middleware treat a disabled feature as "no redirects
exist at all". So turning SEO Tools off instantly makes every rule inert
without deleting anything — flip it back on and the same rules resume.

CRUD helpers normalize + validate rules (rejecting self-loops and bad status
codes) and keep an in-process cache of active rules for the resolver, which the
redirect middleware calls on every request. record_slug_change keeps a renamed
article's old /kb/<slug> URL alive automatically. This service can run
multi-worker, so the cache is coherence-bounded the same way settings_cache is:
each mutation calls invalidate(), and a short TTL bounds staleness on workers
that didn't perform the write.
"""
from __future__ import annotations

import threading
import time
from urllib.parse import urlparse

from .database import Redirect, SeoActivityLog
from .clock import utcnow


# Cap the activity trail so it can't grow without bound; the tab only ever shows
# the recent tail anyway.
_ACTIVITY_MAX = 500


def record_activity(action: str, summary: str, detail: str = "", actor: str = "") -> None:
    """Append one entry to the SEO Tools activity trail (see SeoActivityLog).
    Best-effort — a logging hiccup must never fail the action it describes."""
    try:
        SeoActivityLog.create(action=action, summary=summary[:300], detail=detail or "",
                              actor=actor or "", created_at=utcnow())
        # Prune oldest rows past the cap, occasionally (cheap COUNT first).
        if SeoActivityLog.select().count() > _ACTIVITY_MAX:
            keep_ids = [r.id for r in SeoActivityLog.select(SeoActivityLog.id)
                        .order_by(SeoActivityLog.id.desc()).limit(_ACTIVITY_MAX)]
            if keep_ids:
                SeoActivityLog.delete().where(SeoActivityLog.id.not_in(keep_ids)).execute()
    except Exception:
        pass


class RedirectError(ValueError):
    """A rule the operator can't be allowed to save (bad path, self-loop, …).
    ValueError subclass so the route layer maps it to a 400."""


_TTL = 30.0
_lock = threading.Lock()
_cache: dict | None = None
_expires_at = 0.0


def enabled() -> bool:
    """Is the SEO Tools feature switched on? Read from the settings cache so
    this is cheap enough to call in the request middleware on every request."""
    try:
        from .settings_cache import get_settings
        return get_settings().get("seo_tools_enabled", "") == "1"
    except Exception:
        return False


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def _load() -> dict:
    global _cache, _expires_at
    now = time.monotonic()
    with _lock:
        if _cache is not None and now < _expires_at:
            return _cache
    data = {
        r.from_path: (r.to_path, r.status_code)
        for r in Redirect.select().where(Redirect.is_active == True)  # noqa: E712
    }
    with _lock:
        _cache = data
        _expires_at = time.monotonic() + _TTL
    return data


def normalize_path(raw: str) -> str:
    """Canonicalize an inbound path for storage/lookup: strip any pasted
    scheme/host, drop query+fragment, force a single leading slash, remove a
    trailing slash (except root). So '/kb/old/', '/kb/old' and 'kb/old' all key
    the same rule."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        raw = urlparse(raw).path or "/"
    raw = raw.split("#", 1)[0].split("?", 1)[0]
    if not raw.startswith("/"):
        raw = "/" + raw
    if len(raw) > 1:
        raw = raw.rstrip("/") or "/"
    return raw


def _normalize_target(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith(("http://", "https://")):
        return raw
    return normalize_path(raw)


def _validate(from_path, to_path, status_code):
    from_path = normalize_path(from_path)
    to_path = _normalize_target(to_path)
    if not from_path or from_path == "/":
        raise RedirectError("Enter the old path to redirect from (e.g. /kb/old-article).")
    if not to_path:
        raise RedirectError("Enter where the redirect should send visitors.")
    if from_path == to_path or (to_path.startswith("/") and normalize_path(to_path) == from_path):
        raise RedirectError("A redirect can't point a path at itself.")
    if status_code not in (301, 302):
        raise RedirectError("Status code must be 301 (permanent) or 302 (temporary).")
    return from_path, to_path, status_code


def create_redirect(*, from_path, to_path, status_code=301, note="", created_by=""):
    from_path, to_path, status_code = _validate(from_path, to_path, status_code)
    if Redirect.get_or_none(Redirect.from_path == from_path):
        raise RedirectError(f"A redirect from {from_path} already exists — edit that one instead.")
    r = Redirect.create(from_path=from_path, to_path=to_path, status_code=status_code,
                        note=(note or "").strip(), created_by=created_by,
                        created_at=utcnow(), updated_at=utcnow())
    invalidate()
    return r


def update_redirect(redirect_id, **fields):
    r = Redirect.get_or_none(Redirect.id == redirect_id)
    if not r:
        return None
    new_from = fields.get("from_path", r.from_path)
    new_to = fields.get("to_path", r.to_path)
    new_code = fields.get("status_code", r.status_code)
    if any(k in fields for k in ("from_path", "to_path", "status_code")):
        new_from, new_to, new_code = _validate(new_from, new_to, new_code)
        clash = Redirect.get_or_none(Redirect.from_path == new_from)
        if clash and clash.id != r.id:
            raise RedirectError(f"A redirect from {new_from} already exists.")
    updates = {"updated_at": utcnow(), "from_path": new_from, "to_path": new_to, "status_code": new_code}
    if "is_active" in fields:
        updates["is_active"] = bool(fields["is_active"])
    if "note" in fields:
        updates["note"] = (fields["note"] or "").strip()
    Redirect.update(**updates).where(Redirect.id == r.id).execute()
    invalidate()
    return Redirect.get(Redirect.id == r.id)


def delete_redirect(redirect_id):
    r = Redirect.get_or_none(Redirect.id == redirect_id)
    if not r:
        return False
    Redirect.delete().where(Redirect.id == redirect_id).execute()
    invalidate()
    return True


def record_slug_change(old_slug, new_slug, *, prefix="/kb", created_by=""):
    """Keep a renamed published article's old URL alive with a 301 from
    <prefix>/<old> to <prefix>/<new>. Best-effort, idempotent, never raises —
    a redirect hiccup must not fail the save that triggered it. Repeated renames
    fast-forward the chain instead of stacking hops."""
    try:
        old_path = normalize_path(f"{prefix}/{old_slug}")
        new_path = normalize_path(f"{prefix}/{new_slug}")
        if not old_slug or not new_slug or old_path == new_path:
            return None
        Redirect.update(to_path=new_path, updated_at=utcnow()).where(
            Redirect.to_path == old_path).execute()
        existing = Redirect.get_or_none(Redirect.from_path == old_path)
        if existing:
            Redirect.update(to_path=new_path, is_active=True, updated_at=utcnow()).where(
                Redirect.id == existing.id).execute()
            invalidate()
            record_activity("redirect_auto", f"Auto-updated redirect {old_path} → {new_path}",
                            f"Slug changed: {old_slug} → {new_slug}\nExisting rule repointed to the new URL.",
                            actor=created_by or "system")
            return Redirect.get(Redirect.id == existing.id)
        r = Redirect.create(from_path=old_path, to_path=new_path, status_code=301,
                            note=f"Auto-created when slug changed: {old_slug} → {new_slug}",
                            created_by=created_by, created_at=utcnow(), updated_at=utcnow())
        invalidate()
        record_activity("redirect_auto", f"Auto-created redirect {old_path} → {new_path}",
                        f"Slug changed: {old_slug} → {new_slug}\nA 301 was created so the old URL keeps working.",
                        actor=created_by or "system")
        return r
    except Exception:
        return None


def resolve(path: str):
    """Hot-path lookup for the middleware. Returns (target, status_code) for an
    active rule, else None. Returns None entirely when the feature is off, so a
    disabled feature adds only one settings-cache read per request."""
    if not enabled():
        return None
    key = normalize_path(path)
    if not key:
        return None
    return _load().get(key)


def note_hit(from_path: str) -> None:
    try:
        Redirect.update(hits=Redirect.hits + 1).where(Redirect.from_path == from_path).execute()
    except Exception:
        pass
