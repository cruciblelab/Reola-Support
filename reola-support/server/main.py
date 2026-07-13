from __future__ import annotations
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from .clock import utcnow

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse

from server.config import config
from server.database import database, Agent, Setting, CookieDefinition, CookieCategory, KBArticle, init_db
from server.auth import hash_password
from server import seclog, redis_bus
from server.ws_manager import manager
from server import ws_backplane
from server.routes.chat import router as chat_router
from server.routes.admin import router as admin_router
from server.routes.files import router as files_router
from server.routes.forms import router as forms_router
from server.routes.kb import router as kb_router
from server.routes.portal import router as portal_router
from server.routes.public_api import router as public_api_router
from server.routes.email_public import router as email_public_router
from server import observability
from server.background_tasks import (
    _cleanup_loop, _sla_check_loop, _email_poll_loop, _seo_auto_audit_loop,
    _automation_time_check_loop, _ws_presence_heartbeat_loop, _discord_gateway_loop,
    _retention_purge_loop, _email_broadcast_worker_loop,
)
from server.middleware import (
    MaxRequestBodyMiddleware,
    _max_request_body_bytes,
    _SECURITY_HEADERS,
    global_ip_throttle,
    block_sensitive_paths,
    security_headers,
    apply_redirects,
)

# Configure logging before anything else emits a log line.
observability.setup_logging()

_static = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    _require_secret_key()
    observability.setup_sentry()
    init_db()
    _seed_admin()
    # Cross-process WebSocket delivery — no-op unless REDIS_URL is set, in
    # which case sockets on other worker processes/containers also receive
    # every send/broadcast. Started before serving so the first message can
    # already fan out; must never block startup, hence the broad except.
    try:
        await ws_backplane.start(manager)
    except Exception as e:
        observability.logger.error("WS backplane start error: %s", e)
    task = asyncio.create_task(_cleanup_loop())
    sla_task = asyncio.create_task(_sla_check_loop())
    email_task = asyncio.create_task(_email_poll_loop())
    email_broadcast_task = asyncio.create_task(_email_broadcast_worker_loop())
    automation_time_task = asyncio.create_task(_automation_time_check_loop())
    seo_audit_task = asyncio.create_task(_seo_auto_audit_loop())
    presence_task = asyncio.create_task(_ws_presence_heartbeat_loop())
    discord_task = asyncio.create_task(_discord_gateway_loop())
    retention_task = asyncio.create_task(_retention_purge_loop())
    yield
    try:
        await ws_backplane.stop()
    except Exception:
        pass
    task.cancel()
    sla_task.cancel()
    email_task.cancel()
    email_broadcast_task.cancel()
    automation_time_task.cancel()
    seo_audit_task.cancel()
    presence_task.cancel()
    discord_task.cancel()
    retention_task.cancel()
    # Wait for the cancellation to actually land before the process exits —
    # without this, a loop mid-await (e.g. blocked on a webhook HTTP call)
    # can get torn down mid-flight, and asyncio logs a "Task was destroyed
    # but it is pending" warning since the loop never observed the
    # CancelledError. gather(..., return_exceptions=True) absorbs the expected
    # CancelledError from each task without re-raising it here.
    await asyncio.gather(
        task, sla_task, email_task, email_broadcast_task, automation_time_task,
        seo_audit_task, presence_task, discord_task, retention_task, return_exceptions=True
    )
    # Close all live WebSockets cleanly so clients get a proper "going away"
    # frame and reconnect, instead of seeing an abrupt drop on deploy/restart.
    try:
        await manager.close_all()
    except Exception:
        pass


def _require_secret_key():
    """Refuse to start with an empty/default secret_key.

    auth.py signs every agent/admin JWT with config.server.secret_key
    (HS256). If that value is "", every token in this deployment is signed
    with an empty key — which anyone reading this open-source code (or just
    trying the obvious thing) can replicate to forge a valid admin token
    without ever knowing a password. This is the JWT equivalent of the
    ADMIN_PASSWORD check just above: fail loudly at startup rather than
    silently running with no real authentication.
    """
    if not config.server.secret_key:
        import sys
        observability.logger.critical("FATAL: SECRET_KEY is not set. Set it in .env and restart.")
        raise RuntimeError("SECRET_KEY must be set before starting the server.")


def _seed_admin():
    if not Agent.get_or_none(Agent.username == config.admin.default_username):
        pwd = config.admin.default_password
        if not pwd:
            import sys
            observability.logger.critical("FATAL: ADMIN_PASSWORD is not set. Set it in .env and restart.")
            raise RuntimeError("ADMIN_PASSWORD must be set before starting the server.")
        Agent.create(
            username=config.admin.default_username,
            password_hash=hash_password(pwd),
            display_name="Administrator",
            role="admin",
        )
        observability.logger.info("Admin account created: %s", config.admin.default_username)


import os as _os

# Swagger UI and ReDoc are disabled by default in production.
# Set REOLA_SUPPORT_ENABLE_DOCS=1 to re-enable (e.g. local dev only).
_ENABLE_DOCS = _os.environ.get("REOLA_SUPPORT_ENABLE_DOCS", "0") == "1"

app = FastAPI(
    title="Reola Support",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs" if _ENABLE_DOCS else None,
    redoc_url="/api/redoc" if _ENABLE_DOCS else None,
    openapi_url="/api/openapi.json" if _ENABLE_DOCS else None,
)


app.add_middleware(MaxRequestBodyMiddleware, get_limit_bytes=_max_request_body_bytes)

# This app authenticates with a Bearer JWT (see auth.py) — never cookies —
# so allow_credentials=True is not actually required for normal operation.
# It's only safe to enable when cors_origins is an explicit allow-list,
# because allow_credentials=True + origins=["*"] makes browsers/Starlette
# echo back ANY requesting Origin, effectively disabling the same-origin
# protection this middleware exists to provide.
_cors_wildcard = "*" in config.server.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.server.cors_origins,
    allow_credentials=not _cors_wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)
if _cors_wildcard:
    observability.logger.warning(
        'server.cors_origins is "*" — set it to your actual widget/admin '
        'domain(s) in config.yml before going to production.'
    )

# Compress JSON/HTML/JS responses — cuts bandwidth on conversation lists,
# locale files and the admin bundle by roughly 60-70%.
app.add_middleware(GZipMiddleware, minimum_size=600)

# Prometheus HTTP request metrics (no-op if prometheus_client isn't installed).
# Registered last so it wraps the others and times the full request.
app.middleware("http")(observability.metrics_middleware)


# Starlette's middleware decorator inserts at the front of the stack, so the
# LAST middleware registered here ends up OUTERMOST (runs first on a request).
# global_ip_throttle is registered first so that block_sensitive_paths (cheap,
# no I/O, registered second/outermost below) gets first look at every request
# and rejects probe/scan traffic (.env, .git, etc.) with a 404 before it can
# burn through this IP's throttle budget — otherwise a scanner could exhaust
# an IP's allowance with junk requests and lock out that IP's real traffic.
# (Definitions live in server/middleware.py; this order must not change.)
# apply_redirects is registered first → INNERMOST: a matched 301/302 (optional
# SEO Tools feature; a no-op when the feature is off) short-circuits before the
# router yet still bubbles back out through throttle/sensitive-path/headers, so
# a redirect is throttled and header-decorated like any other response.
app.middleware("http")(apply_redirects)
app.middleware("http")(global_ip_throttle)
app.middleware("http")(block_sensitive_paths)
app.middleware("http")(security_headers)

app.include_router(chat_router)
app.include_router(admin_router)
app.include_router(files_router)
app.include_router(forms_router)
app.include_router(kb_router)
app.include_router(portal_router)
app.include_router(public_api_router)
app.include_router(email_public_router)

# Safe static mount — only serves files inside the /static directory.
# The block_sensitive_paths middleware above still fires for every static
# response, so .py / .env / .yml files accidentally placed under /static
# are blocked before StaticFiles can serve them.
app.mount("/static", StaticFiles(directory=str(_static)), name="static")


@app.get("/widget.js")
def serve_widget():
    return FileResponse(str(_static / "widget.js"), media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


_ADMIN_DIR = (_static / "admin").resolve()

# Admin panel assets revalidate on every load (cheap etag check) so an updated
# index.html / app.*.js never gets silently served from a stale browser cache —
# a stale cached file would leave handlers undefined and make buttons do nothing.
_NO_CACHE = {"Cache-Control": "no-cache"}


@app.get("/admin/manifest.json", include_in_schema=False)
def admin_manifest():
    """PWA manifest for the admin panel only — deliberately separate from
    portal_manifest() (routes/portal.py), which is scoped to the public /kb
    portal. scope/start_url are pinned to /admin so installing this app can
    never be mistaken for (or substitute) the customer-facing portal, and
    installing it grants no access beyond what the existing login already
    requires — a PWA is just an installed shortcut to this same origin, not
    a new auth surface.

    Must be registered before the /admin/{path:path} catch-all below so this
    exact path isn't swallowed by it (Starlette matches routes in
    registration order)."""
    from server.settings_cache import get_settings
    overrides = get_settings()
    site_name = overrides.get("site_name") or config.site.name or "Reola Support"
    icons = []
    apple_icon = overrides.get("seo_apple_touch_icon_url", "")
    favicon = overrides.get("seo_favicon_url", "")
    if apple_icon:
        icons.append({"src": apple_icon, "sizes": "180x180", "type": "image/png"})
    if favicon:
        icons.append({"src": favicon, "sizes": "any", "type": "image/png"})
    # Bundled defaults so the app is installable out of the box even before
    # an admin uploads custom branding.
    icons.append({"src": "/admin/icon-192.png", "sizes": "192x192", "type": "image/png"})
    icons.append({"src": "/admin/icon-512.png", "sizes": "512x512", "type": "image/png"})
    manifest = {
        "name": f"{site_name} Admin",
        "short_name": "Admin",
        "start_url": "/admin",
        "scope": "/admin/",
        "display": "standalone",
        "background_color": "#1e293b",
        "theme_color": overrides.get("seo_theme_color") or "#1e293b",
        "icons": icons,
    }
    return JSONResponse(content=manifest, media_type="application/manifest+json")


@app.get("/admin", include_in_schema=False)
@app.get("/admin/{path:path}", include_in_schema=False)
def serve_admin(path: str = ""):
    from server import admin_lockdown
    if admin_lockdown.is_locked():
        # Replaces the SPA shell outright rather than letting it load and
        # have every one of its API calls fail individually — an operator
        # who triggered this from the terminal panel should see one
        # unambiguous message here, not a broken app guessing at 503s.
        return HTMLResponse(
            "<!doctype html><meta charset=utf-8>"
            "<title>Panel Locked</title>"
            "<body style=\"font:16px system-ui;background:#111;color:#eee;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0\">"
            "<div>Admin panel is locked by an operator.<br>Contact your administrator.</div>"
            "</body>",
            status_code=503,
        )
    if path:
        # Reject traversal attempts — log and return 400 so probes are visible
        # in server logs rather than silently swallowed.
        if ".." in path or path.startswith("/"):
            observability.logger.warning("path traversal probe blocked: /admin/%s", path)
            raise HTTPException(status_code=400, detail="Invalid path")
        candidate = (_ADMIN_DIR / path).resolve()
        # Must be strictly inside admin dir (trailing sep prevents prefix collision)
        if str(candidate).startswith(str(_ADMIN_DIR) + os.sep) and candidate.is_file():
            return FileResponse(str(candidate), headers=_NO_CACHE)
    return FileResponse(str(_static / "admin" / "index.html"), headers=_NO_CACHE)


def _allowed_lang(lang: str) -> bool:
    """Thin wrapper over language_manager.is_allowed_lang() — see there for
    why a marketplace-installed language pack's key is also allowed, not
    just the two built-in locale files."""
    from server import language_manager
    return language_manager.is_allowed_lang(lang)


@app.get("/api/locale/{lang}")
def get_locale(lang: str):
    lang = lang.lower()
    if not _allowed_lang(lang):
        lang = "en"

    # English is always the base: any key a marketplace pack doesn't define
    # (or a partial 3rd-party translation entirely skips) falls back to it
    # rather than showing a blank string. This is what lets a language pack
    # be genuinely partial and still safe to apply.
    with open(_static / "locales" / "en.json", encoding="utf-8") as f:
        merged = json.load(f)

    # A built-in translation (if this IS a built-in code) fills in over
    # English, so overriding "tr" with a pack falls back to the *built-in*
    # Turkish for any key the pack leaves out, not raw English.
    builtin_file = _static / "locales" / f"{lang}.json"
    if builtin_file.exists():
        with open(builtin_file, encoding="utf-8") as f:
            merged.update(json.load(f))

    from server import language_manager
    pack_strings = language_manager.merged_strings_for(lang)
    if pack_strings:
        merged.update(pack_strings)

    return JSONResponse(merged)


@app.get("/")
def root():
    resp = {
        "name": "Reola Support",
        "version": "1.0.0",
        "site": config.site.name,
        "admin_panel": "/admin",
        "widget": "/widget.js",
    }
    if _ENABLE_DOCS:
        resp["docs"] = "/api/docs"
    return resp


@app.get("/health", include_in_schema=False)
def health():
    """Lightweight liveness/readiness probe for monitoring and uptime tools.
    Returns 200 when the database — and Redis, if configured — are reachable,
    503 otherwise."""
    db_ok = True
    try:
        database.execute_sql("SELECT 1")
    except Exception:
        db_ok = False

    redis_configured = bool((config.server.redis_url or "").strip())
    redis_ok = True
    if redis_configured:
        client = redis_bus.get_client()
        try:
            redis_ok = bool(client and client.ping())
        except Exception:
            redis_ok = False

    healthy = db_ok and redis_ok
    payload = {
        "status": "ok" if healthy else "degraded",
        "database": "ok" if db_ok else "error",
        "redis": "not_configured" if not redis_configured else ("ok" if redis_ok else "error"),
        "agents_online": manager.agent_count(),
    }
    return JSONResponse(payload, status_code=200 if healthy else 503)


@app.get("/metrics", include_in_schema=False)
def metrics():
    """Prometheus metrics. Returns 501 if prometheus_client isn't installed.
    NOTE: expose this only to your monitoring network (e.g. restrict in nginx),
    not the public internet."""
    from fastapi.responses import Response
    body, ctype = observability.metrics_response()
    if body is None:
        return Response("prometheus_client not installed", status_code=501)
    return Response(body, media_type=ctype)


@app.get("/api/config")
def public_config():
    from server.settings_cache import get_settings
    overrides = get_settings()
    try:
        bubbles = json.loads(overrides.get("proactive_bubbles", "[]"))
        if not isinstance(bubbles, list):
            bubbles = []
    except Exception:
        bubbles = []
    try:
        widget_width = int(overrides.get("widget_width", "360") or 360)
    except Exception:
        widget_width = 360
    try:
        widget_radius = int(overrides.get("widget_radius", "16") or 16)
    except Exception:
        widget_radius = 16
    widget_size_mode = overrides.get("widget_size_mode", "mini") or "mini"
    if widget_size_mode not in ("mini", "medium", "full", "manual"):
        widget_size_mode = "mini"
    try:
        bubble_dismiss_days = int(overrides.get("bubble_dismiss_days", "0") or 0)
    except Exception:
        bubble_dismiss_days = 0
    try:
        home_articles_count = int(overrides.get("home_articles_count", "5") or 5)
    except Exception:
        home_articles_count = 5
    try:
        widget_texts = json.loads(overrides.get("widget_texts", "{}"))
        if not isinstance(widget_texts, dict):
            widget_texts = {}
    except Exception:
        widget_texts = {}

    active_lang = overrides.get("language", config.site.language) or "en"
    # Legacy key migration
    if active_lang == "en" and overrides.get("widget_lang") == "tr":
        active_lang = "tr"
    if not _allowed_lang(active_lang):
        active_lang = "en"

    # A marketplace language pack's widget-facing strings (t()'s key
    # vocabulary — aria_chat, tab_home, home_greeting_title, etc., distinct
    # from the admin-panel locale.json key vocabulary) layer in UNDER the
    # site's own manual widget_texts override: an admin who's hand-edited a
    # specific string keeps that edit even after applying/updating a pack.
    from server import language_manager
    pack_strings = language_manager.merged_strings_for(active_lang) or {}
    if pack_strings:
        widget_texts = {**pack_strings, **widget_texts}

    # Cookie consent: bilingual text, multiple links, categories + cookies
    cookie_text = overrides.get("cookie_notice_text_" + active_lang, "") or overrides.get("cookie_notice_text", "")
    try:
        cookie_links = json.loads(overrides.get("cookie_links_json", "[]"))
        if not isinstance(cookie_links, list):
            cookie_links = []
    except Exception:
        cookie_links = []
    cookie_links = [{"label": str(l.get("label", "")), "url": str(l.get("url", ""))}
                    for l in cookie_links if isinstance(l, dict) and l.get("url")]
    if not cookie_links and overrides.get("cookie_policy_url"):
        cookie_links = [{"label": overrides.get("cookie_policy_label", ""), "url": overrides.get("cookie_policy_url", "")}]
    cookie_categories = [
        {"key": c.key, "name": c.name, "description": c.description, "is_required": c.is_required}
        for c in CookieCategory.select().order_by(CookieCategory.order, CookieCategory.id)
    ]
    cookie_defs = list(CookieDefinition.select().order_by(CookieDefinition.order, CookieDefinition.created_at))
    # Fingerprint of every field visitors see in the consent UI. Any admin edit
    # (rename, re-categorize, mandatory flip, add/remove) changes this value, so
    # the widget can tell stored consent is for a stale configuration and re-ask.
    fingerprint_src = "|".join(
        [f"cat:{c.key}:{c.name}:{c.description}:{c.is_required}" for c in
         CookieCategory.select().order_by(CookieCategory.order, CookieCategory.id)] +
        [f"ck:{c.id}:{c.name}:{c.description}:{c.is_mandatory}:{getattr(c, 'category_key', '')}:"
         f"{getattr(c, 'provider', '')}:{getattr(c, 'duration', '')}" for c in cookie_defs]
    )
    cookie_config_version = hashlib.sha1(fingerprint_src.encode("utf-8")).hexdigest()[:16]

    from server import proactive
    proactive_triggers = [
        {
            "id": tr["id"],
            "url_pattern": tr["url_pattern"],
            "time_on_page_seconds": tr["time_on_page_seconds"],
            "message_text": tr["message_text"],
            "sender_name": tr["sender_name"],
        }
        for tr in proactive.enabled_triggers()
    ]

    from server.database import InstalledTemplate
    installed_template = InstalledTemplate.select().first()
    template_key = installed_template.template_key if installed_template else ""
    template_widget_css = installed_template.widget_css if installed_template else ""
    template_admin_css = installed_template.admin_css if installed_template else ""
    template_widget_js = installed_template.widget_js if installed_template else ""
    template_admin_js = installed_template.admin_js if installed_template else ""

    from server import announcements as announcements_cache
    announcements_list = announcements_cache.live_announcements()

    return {
        "site_name": overrides.get("site_name", config.site.name),
        "widget_color": overrides.get("widget_color", config.chat.widget_color),
        "welcome_message": overrides.get("welcome_message", config.chat.welcome_message),
        "offline_message": overrides.get("offline_message", config.chat.offline_message),
        "response_time_text": config.chat.response_time_text,
        "notification_sound": overrides.get("notification_sound", "true" if config.chat.notification_sound else "false") != "false",
        "logo_url": config.site.logo_url,
        "proactive_delay_seconds": int(overrides.get("proactive_delay_seconds", "0")),
        "widget_width": widget_width,
        "proactive_bubbles": bubbles,
        "widget_position": overrides.get("widget_position", "right"),
        "language": active_lang,
        "widget_icon": overrides.get("widget_icon", ""),
        "widget_radius": widget_radius,
        "widget_size_mode": widget_size_mode,
        "widget_texts": widget_texts,
        "bubble_dismiss_days": bubble_dismiss_days,
        "cookie_notice_enabled": overrides.get("cookie_notice_enabled", "true") != "false",
        "cookie_consent_mode": overrides.get("cookie_consent_mode", "notice"),
        "cookie_notice_text": cookie_text,
        "cookie_policy_url": overrides.get("cookie_policy_url", ""),
        "cookie_policy_label": overrides.get("cookie_policy_label", ""),
        "cookie_links": cookie_links,
        "cookie_accept_label": overrides.get("cookie_accept_label", ""),
        "cookie_reject_label": overrides.get("cookie_reject_label", ""),
        "cookie_customize_label": overrides.get("cookie_customize_label", ""),
        "cookie_save_label": overrides.get("cookie_save_label", ""),
        "cookie_banner_position": overrides.get("cookie_banner_position", "bottom"),
        "cookie_categories": cookie_categories,
        "cookie_config_version": cookie_config_version,
        "cookies": [
            {"name": c.name, "description": c.description, "is_mandatory": c.is_mandatory,
             "category_key": getattr(c, "category_key", "necessary"),
             "provider": getattr(c, "provider", ""), "duration": getattr(c, "duration", "")}
            for c in cookie_defs
        ],
        "require_info_form": overrides.get("require_info_form", "true") != "false",
        "kb_enabled": KBArticle.select().where(KBArticle.is_published == True).count() > 0,
        "widget_logo_url": overrides.get("widget_logo_url", ""),
        "brand_name": overrides.get("brand_name", ""),
        "brand_logo_url": overrides.get("brand_logo_url", ""),
        "proactive_triggers": proactive_triggers,
        "home_tab_enabled": overrides.get("home_tab_enabled", "true") != "false",
        "home_articles_count": home_articles_count,
        "kb_feedback_enabled": overrides.get("kb_feedback_enabled", "true") != "false",
        "kb_feedback_position": overrides.get("kb_feedback_position", "bottom"),
        "template_key": template_key,
        "template_widget_css": template_widget_css,
        "template_admin_css": template_admin_css,
        "template_widget_js": template_widget_js,
        "template_admin_js": template_admin_js,
        "home_show_notifications": overrides.get("home_show_notifications", "true") != "false",
        "home_show_news": overrides.get("home_show_news", "true") != "false",
        "home_show_articles": overrides.get("home_show_articles", "true") != "false",
        "announcements": announcements_list,
    }


@app.post("/api/cookie-consent")
async def log_cookie_consent(request: Request):
    """Public endpoint: record a visitor's cookie consent choices for compliance.

    Rate-limited per IP: max 20 consents in a rolling 24-hour window.
    Limit is enforced via the DB itself so it survives restarts and works
    correctly across multiple worker processes. The long window (24 h) forgives
    legitimate bursts (e.g. policy re-consent) while blocking day-long floods.
    """
    from server.database import CookieConsentLog
    # Behind nginx, request.client.host is the proxy (127.0.0.1) for EVERY
    # visitor — using it directly would collapse this per-IP limit into a
    # single global bucket, so after 20 consents site-wide nobody could record
    # consent for 24h. client_ip() resolves the real client via X-Forwarded-For
    # (only when the direct peer is a trusted proxy), keeping the limit per-IP.
    ip = seclog.client_ip(request)

    # Persistent rate limit: count recent rows for this IP in the DB
    window_start = utcnow() - timedelta(hours=24)
    recent_count = (
        CookieConsentLog
        .select()
        .where(
            CookieConsentLog.ip_address == ip,
            CookieConsentLog.created_at >= window_start,
        )
        .count()
    )
    if recent_count >= 20:
        raise HTTPException(429, "Too many requests — try again later")

    try:
        body = await request.json()
    except Exception:
        body = {}
    visitor_id = str(body.get("visitor_id", ""))[:64]
    if not visitor_id:
        raise HTTPException(400, "visitor_id required")
    choices = body.get("choices", {})
    if not isinstance(choices, dict):
        choices = {}
    accepted = ",".join(sorted(k for k, v in choices.items() if v))[:512]
    ua = request.headers.get("user-agent", "")[:512]
    CookieConsentLog.create(
        visitor_id=visitor_id,
        choices_json=json.dumps(choices, ensure_ascii=False),
        accepted_categories=accepted, ip_address=ip, user_agent=ua,
    )
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "server.main:app",
        host=config.server.host,
        port=config.server.port,
        reload=False,
    )
