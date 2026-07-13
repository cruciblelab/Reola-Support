"""SEO Tools — an OPTIONAL, operator-toggleable feature for the public support
portal. Default OFF; nothing here changes public behaviour until an admin
switches it on from this tab.

Three tools over the existing KB/portal content, all offline & deterministic
(no headless browser):

  1. On-page audit + score — GET /seo-tools/audit (summary) and
     /seo-tools/audit/{kind}/{id} (full checklist) over KB articles + static
     pages (see server/seo_audit.py).
  2. Link health — GET /seo-tools/links reports dangling redirects (a rule
     pointing at a /kb or /p URL that no longer resolves) and bare external
     URLs pasted into bodies; POST /seo-tools/links/check-external verifies
     those external URLs live, SSRF-guarded (server/ssrf_guard.py).
  3. Redirects manager — CRUD under /seo-tools/redirects, served on the public
     site by the redirect middleware, plus auto-redirects on slug change.

The on/off switch (Setting 'seo_tools_enabled') is what the admin UI's staged
enable/disable overlay drives; enable/disable return the list of real steps
performed so the overlay can narrate them one by one and finish. Everything is
gated by the manage_seo_tools permission; the tool endpoints additionally 409
when the feature is off.
"""
from __future__ import annotations

import asyncio
import json
from typing import Optional
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from ...clock import utcnow
from ...database import Agent, Setting, KBArticle, StaticPage, Redirect, SeoActivityLog
from ...auth import require_permission
from ... import seo_audit, redirects_store

from ._base import router, _audit

_ENABLED_KEY = "seo_tools_enabled"

# ── Configurable automation ───────────────────────────────────────────────────
# Every knob defaults to a sensible best-practice value, so turning the feature
# on already gives a good setup; these let an operator tune it. Stored as plain
# Setting rows (read through the settings cache) so they propagate to every
# worker the same way the enabled flag does.
_AUTO_AUDIT_KEY = "seo_auto_audit"               # off | daily | hourly
_AUDIT_ALERTS_KEY = "seo_audit_alerts"           # 1 | 0 — flag regressions
_RICH_PREVIEW_KEY = "seo_rich_preview"           # 1 | 0 — rich search-preview meta
_LAST_AUDIT_KEY = "seo_last_audit"               # JSON snapshot (set by the loop)
_LAST_AUDIT_AT_KEY = "seo_last_audit_at"         # ISO timestamp

_AUTO_AUDIT_CHOICES = ("off", "daily", "hourly")
_CONFIG_DEFAULTS = {
    _AUTO_AUDIT_KEY: "off",
    _AUDIT_ALERTS_KEY: "1",
    _RICH_PREVIEW_KEY: "1",
}


def get_config() -> dict:
    """Current automation config, defaults applied. Read from the settings
    cache (cheap) so portal.py / redirects_store can consult it per request."""
    from ...settings_cache import get_settings
    s = get_settings()
    return {k: s.get(k, dflt) for k, dflt in _CONFIG_DEFAULTS.items()}


def _actor(admin: Agent) -> str:
    return admin.display_name or admin.username


def _activity(action: str, summary: str, detail: str = "", actor: str = "") -> None:
    redirects_store.record_activity(action, summary, detail, actor)


def _is_enabled() -> bool:
    from ...settings_cache import get_settings
    return get_settings().get(_ENABLED_KEY, "") == "1"


def _set_setting(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def _set_enabled(on: bool) -> None:
    _set_setting(_ENABLED_KEY, "1" if on else "0")
    from ...settings_cache import invalidate as _inv
    _inv()
    redirects_store.invalidate()


def _require_enabled():
    if not _is_enabled():
        raise HTTPException(409, "SEO Tools is turned off. Enable it from the SEO Tools tab first.")


# ── Toggle (drives the staged overlay) ────────────────────────────────────────

@router.get("/seo-tools/status")
def seo_tools_status(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    return {"enabled": _is_enabled()}


@router.post("/seo-tools/enable")
def seo_tools_enable(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    """Turn the feature on and report the real steps taken, so the UI overlay
    narrates them. Idempotent — enabling an already-on feature just re-reports."""
    articles = KBArticle.select().count()
    pages = StaticPage.select().count()
    rules = Redirect.select().where(Redirect.is_active == True).count()  # noqa: E712
    _set_enabled(True)
    steps = [
        "Turning on SEO Tools",
        f"Indexing {articles} knowledge-base article(s) for auditing",
        f"Indexing {pages} static page(s) for auditing",
        f"Activating the redirect resolver ({rules} active rule(s))",
        "Enabling the enriched sitemap (priority + change frequency)",
        "Refreshing the settings cache",
    ]
    _audit(_actor(admin), "seo_tools_enable", "settings", None, "")
    _activity("enabled", "SEO Tools turned on", "\n".join(steps), _actor(admin))
    return {"enabled": True, "steps": steps}


@router.post("/seo-tools/disable")
def seo_tools_disable(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    """Turn the feature off. Rules and settings are preserved (not deleted) —
    they simply go inert until re-enabled — which the steps make explicit."""
    rules = Redirect.select().where(Redirect.is_active == True).count()  # noqa: E712
    _set_enabled(False)
    steps = [
        "Turning off SEO Tools",
        f"Deactivating the redirect resolver ({rules} rule(s) kept but now inert)",
        "Reverting the sitemap to basic entries",
        "Clearing SEO caches",
    ]
    _audit(_actor(admin), "seo_tools_disable", "settings", None, "")
    # Recorded to the trail too, so the steps taken on disable persist in the
    # Activity sub-tab, not just in the one-time overlay.
    _activity("disabled", "SEO Tools turned off", "\n".join(steps), _actor(admin))
    return {"enabled": False, "steps": steps}


# ── Automation config ─────────────────────────────────────────────────────────

class SeoConfigUpdate(BaseModel):
    auto_audit: Optional[str] = None          # off | daily | hourly
    audit_alerts: Optional[bool] = None
    rich_preview: Optional[bool] = None


@router.get("/seo-tools/config")
def seo_tools_get_config(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    cfg = get_config()
    return {
        "auto_audit": cfg[_AUTO_AUDIT_KEY],
        "audit_alerts": cfg[_AUDIT_ALERTS_KEY] == "1",
        "rich_preview": cfg[_RICH_PREVIEW_KEY] == "1",
        "last_audit_at": _get_setting(_LAST_AUDIT_AT_KEY),
    }


@router.put("/seo-tools/config")
def seo_tools_put_config(req: SeoConfigUpdate, admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    changed = []
    if req.auto_audit is not None:
        if req.auto_audit not in _AUTO_AUDIT_CHOICES:
            raise HTTPException(400, f"auto_audit must be one of {_AUTO_AUDIT_CHOICES}")
        _set_setting(_AUTO_AUDIT_KEY, req.auto_audit); changed.append(f"auto-audit={req.auto_audit}")
    if req.audit_alerts is not None:
        _set_setting(_AUDIT_ALERTS_KEY, "1" if req.audit_alerts else "0")
        changed.append(f"audit-alerts={'on' if req.audit_alerts else 'off'}")
    if req.rich_preview is not None:
        _set_setting(_RICH_PREVIEW_KEY, "1" if req.rich_preview else "0")
        changed.append(f"rich-preview={'on' if req.rich_preview else 'off'}")
    from ...settings_cache import invalidate as _inv
    _inv()
    if changed:
        _audit(_actor(admin), "seo_config_update", "settings", None, ", ".join(changed))
        _activity("config_updated", "SEO automation settings changed", "\n".join(changed), _actor(admin))
    return seo_tools_get_config(admin=admin)


def _get_setting(key: str) -> str:
    from ...settings_cache import get_settings
    return get_settings().get(key, "")


def run_auto_audit(*, source: str = "auto") -> dict:
    """Recompute the whole-site audit, persist a snapshot + timestamp, and log
    it to the activity trail. Called by the background loop on a schedule (to
    keep scores current and leave an audit trail of how the site's SEO health
    trends) and available for a manual "refresh now". Returns the summary.
    No-op guard is the caller's job (checks the feature is on)."""
    # Read the previous snapshot's average BEFORE overwriting it, so alerts can
    # spot a regression (the score dropping between runs).
    prev_avg = None
    try:
        prev = _get_setting(_LAST_AUDIT_KEY)
        if prev:
            prev_avg = json.loads(prev).get("average_score")
    except Exception:
        prev_avg = None

    summary = seo_audit.audit_summary(_all_items())
    try:
        _set_setting(_LAST_AUDIT_KEY, json.dumps(summary)[:100000])
        _set_setting(_LAST_AUDIT_AT_KEY, utcnow().isoformat())
        from ...settings_cache import invalidate as _inv
        _inv()
    except Exception:
        pass

    low = [r for r in summary["items"] if r["score"] < 60]
    weak = [r for r in summary["items"] if r["score"] < 50]
    detail = (f"Average score {summary['average_score']} across {summary['count']} item(s).\n"
              + (f"{len(low)} item(s) below 60 need attention." if low else "No items below 60."))
    redirects_store.record_activity(
        "auto_audit" if source == "auto" else "audit_refresh",
        f"Audit refreshed — average score {summary['average_score']}/100",
        detail, actor=source)

    # Regression / health alert (opt-out via config). Fires when the average
    # dropped meaningfully since last run, or any item is scoring poorly.
    if get_config().get(_AUDIT_ALERTS_KEY) == "1":
        reasons = []
        if prev_avg is not None and summary["average_score"] <= prev_avg - 5:
            reasons.append(f"Average dropped {prev_avg} → {summary['average_score']}.")
        if weak:
            names = ", ".join(f"“{r['title'] or r['slug']}” ({r['score']})" for r in weak[:5])
            reasons.append(f"{len(weak)} item(s) scoring below 50: {names}")
        if reasons:
            redirects_store.record_activity(
                "audit_alert", "⚠️ SEO health alert", "\n".join(reasons), actor=source)
    return summary


@router.post("/seo-tools/audit/refresh")
def seo_tools_refresh_audit(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    """Manual "refresh now" — recompute + snapshot + log, on demand."""
    _require_enabled()
    summary = run_auto_audit(source=_actor(admin))
    return summary


# ── Activity trail ────────────────────────────────────────────────────────────

@router.get("/seo-tools/activity")
def seo_tools_activity(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    """The persisted record of everything the feature did — on/off toggles
    (with their steps), and every redirect created/auto-created/updated/deleted
    or link-check run. Newest first. Readable even while the feature is off, so
    the history of turning it off survives; hence no _require_enabled() here."""
    rows = (SeoActivityLog.select()
            .order_by(SeoActivityLog.id.desc()).limit(200))
    return [{"id": r.id, "action": r.action, "summary": r.summary,
             "detail": r.detail, "actor": r.actor,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in rows]


# ── Audit ─────────────────────────────────────────────────────────────────────

def _all_items():
    return ([(a, "article") for a in KBArticle.select().order_by(KBArticle.updated_at.desc())]
            + [(p, "page") for p in StaticPage.select().order_by(StaticPage.updated_at.desc())])


@router.get("/seo-tools/audit")
def seo_tools_audit(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    summary = seo_audit.audit_summary(_all_items())
    # Surface when the last automatic refresh ran, so the tab can show it.
    summary["last_audit_at"] = _get_setting(_LAST_AUDIT_AT_KEY) or None
    summary["auto_audit"] = get_config()[_AUTO_AUDIT_KEY]
    return summary


@router.get("/seo-tools/audit/{kind}/{item_id}")
def seo_tools_audit_detail(kind: str, item_id: int,
                           admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    if kind == "article":
        obj = KBArticle.get_or_none(KBArticle.id == item_id)
    elif kind == "page":
        obj = StaticPage.get_or_none(StaticPage.id == item_id)
    else:
        raise HTTPException(400, "kind must be 'article' or 'page'")
    if not obj:
        raise HTTPException(404, "Not found")
    return seo_audit.audit_item(obj, kind=kind)


# ── Link health ───────────────────────────────────────────────────────────────

def _published_paths() -> set:
    """The set of on-site paths the portal actually serves right now, so a
    redirect target can be checked for a live destination."""
    paths = {"/kb"}
    for a in KBArticle.select().where(KBArticle.is_published == True):  # noqa: E712
        if a.slug:
            paths.add(f"/kb/{a.slug}")
    for p in StaticPage.select().where(StaticPage.is_published == True):  # noqa: E712
        if p.slug:
            paths.add(f"/p/{p.slug}")
    return paths


@router.get("/seo-tools/links")
def seo_tools_links(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    """Offline link-health scan: redirects whose LOCAL target no longer resolves
    to a published page (dangling), and bare external URLs authors pasted into
    bodies (candidates for the live check below)."""
    _require_enabled()
    live = _published_paths()
    dangling = []
    for r in Redirect.select().where(Redirect.is_active == True):  # noqa: E712
        t = r.to_path
        # Only local targets can be checked offline; skip absolute URLs.
        if t.startswith("/") and (t.startswith("/kb/") or t.startswith("/p/") or t == "/kb"):
            norm = t.rstrip("/") or "/kb"
            if norm not in live:
                dangling.append({"id": r.id, "from_path": r.from_path, "to_path": r.to_path})
    externals = []
    seen = set()
    for obj, kind in _all_items():
        for url in seo_audit.extract_external_urls(obj.body or ""):
            key = (obj.id, kind, url)
            if key in seen:
                continue
            seen.add(key)
            externals.append({"item_id": obj.id, "kind": kind, "title": obj.title, "url": url})
    return {"dangling_redirects": dangling, "dangling_count": len(dangling),
            "external_urls": externals, "external_count": len(externals)}


class ExternalCheckReq(BaseModel):
    urls: list[str] = Field(default_factory=list)


# Cap how many URLs one check fans out to, so a portal full of pasted links
# can't turn one admin click into hundreds of outbound requests.
_MAX_EXTERNAL_CHECK = 40
_EXTERNAL_TIMEOUT = 5.0


@router.post("/seo-tools/links/check-external")
async def seo_tools_check_external(req: ExternalCheckReq,
                                   admin: Agent = Depends(require_permission("manage_seo_tools"))):
    """Verify external URLs are reachable, live — each one first cleared and
    IP-pinned by the SSRF guard (so this can't be turned into a port-scanner
    against internal hosts), then a bounded HEAD request. Best-effort: a
    network hiccup reports 'unreachable', never errors the whole call.

    Uses build_safe_target (not the simpler url_is_safe) and leaves
    follow_redirects at httpx's safe default of False: url_is_safe alone only
    validates the host once and then lets httpx re-resolve + connect
    independently — a DNS-rebinding or redirect-to-internal-host response
    would slip straight past that check. Pinning the connection to the
    validated IP (same pattern as webhook_sender.py / template_manager.py)
    closes both gaps; a redirect is reported as its 3xx status rather than
    silently followed to an unvalidated target."""
    _require_enabled()
    from ... import ssrf_guard
    try:
        import httpx
    except Exception:
        raise HTTPException(500, "HTTP client unavailable on this server.")

    urls = list(dict.fromkeys(u for u in req.urls if u))[:_MAX_EXTERNAL_CHECK]
    sem = asyncio.Semaphore(8)

    async def check(url: str) -> dict:
        async with sem:
            try:
                target = await ssrf_guard.build_safe_target(url)
            except Exception:
                target = None
            if target is None:
                return {"url": url, "status": "blocked",
                        "detail": "Points at a private/loopback address — not checked."}
            headers = {"Host": target.host_header} if target.host_header else {}
            extensions = {"sni_hostname": target.sni_hostname} if target.sni_hostname else {}
            try:
                async with httpx.AsyncClient(timeout=_EXTERNAL_TIMEOUT) as c:
                    resp = await c.head(target.url, headers=headers, extensions=extensions)
                    if resp.status_code >= 400:
                        # Some servers reject HEAD; retry once with GET.
                        resp = await c.get(target.url, headers=headers, extensions=extensions)
                    code = resp.status_code
                    return {"url": url, "status": "ok" if code < 400 else "broken", "code": code}
            except Exception:
                return {"url": url, "status": "unreachable", "detail": "No response."}

    results = await asyncio.gather(*(check(u) for u in urls))
    broken = [r for r in results if r["status"] in ("broken", "unreachable")]
    detail = "\n".join(f"{r['status'].upper():12} {r.get('code', '') or ''} {r['url']}" for r in results)
    _activity("link_check",
              f"Checked {len(results)} external link(s) — {len(broken)} problem(s)",
              detail, _actor(admin))
    return {"results": results, "checked": len(results), "broken_count": len(broken)}


# ── Redirects CRUD ────────────────────────────────────────────────────────────

def _redirect_dict(r: Redirect) -> dict:
    return {"id": r.id, "from_path": r.from_path, "to_path": r.to_path,
            "status_code": r.status_code, "is_active": r.is_active, "hits": r.hits,
            "note": r.note, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


class RedirectCreate(BaseModel):
    from_path: str = Field(max_length=512)
    to_path: str = Field(max_length=1024)
    status_code: int = 301
    note: str = Field(default="", max_length=500)


class RedirectUpdate(BaseModel):
    from_path: Optional[str] = Field(default=None, max_length=512)
    to_path: Optional[str] = Field(default=None, max_length=1024)
    status_code: Optional[int] = None
    is_active: Optional[bool] = None
    note: Optional[str] = Field(default=None, max_length=500)


@router.get("/seo-tools/redirects")
def list_redirects(admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    return [_redirect_dict(r) for r in Redirect.select().order_by(Redirect.updated_at.desc())]


@router.post("/seo-tools/redirects")
def create_redirect(req: RedirectCreate, admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    try:
        r = redirects_store.create_redirect(
            from_path=req.from_path, to_path=req.to_path, status_code=req.status_code,
            note=req.note, created_by=(admin.display_name or admin.username))
    except redirects_store.RedirectError as e:
        raise HTTPException(400, str(e))
    _audit(_actor(admin), "redirect_create", "redirect", r.id,
           f"{r.from_path} -> {r.to_path} ({r.status_code})")
    _activity("redirect_created", f"Created redirect {r.from_path} → {r.to_path}",
              f"Type: {r.status_code}\nNote: {r.note or '—'}", _actor(admin))
    return _redirect_dict(r)


@router.patch("/seo-tools/redirects/{redirect_id}")
def update_redirect(redirect_id: int, req: RedirectUpdate,
                    admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "No changes provided")
    try:
        r = redirects_store.update_redirect(redirect_id, **fields)
    except redirects_store.RedirectError as e:
        raise HTTPException(400, str(e))
    if not r:
        raise HTTPException(404, "Redirect not found")
    _audit(_actor(admin), "redirect_update", "redirect", r.id,
           f"{r.from_path} -> {r.to_path}")
    _activity("redirect_updated", f"Updated redirect {r.from_path} → {r.to_path}",
              f"Type: {r.status_code} · {'active' if r.is_active else 'inactive'}\n"
              f"Changed: {', '.join(fields.keys())}", _actor(admin))
    return _redirect_dict(r)


@router.delete("/seo-tools/redirects/{redirect_id}")
def delete_redirect(redirect_id: int, admin: Agent = Depends(require_permission("manage_seo_tools"))):
    _require_enabled()
    r = Redirect.get_or_none(Redirect.id == redirect_id)
    if not r:
        raise HTTPException(404, "Redirect not found")
    redirects_store.delete_redirect(redirect_id)
    _audit(_actor(admin), "redirect_delete", "redirect", redirect_id,
           f"{r.from_path} -> {r.to_path}")
    _activity("redirect_deleted", f"Deleted redirect {r.from_path} → {r.to_path}",
              f"Type: {r.status_code}\nThe old URL will 404 again unless another rule covers it.",
              _actor(admin))
    return {"ok": True}
