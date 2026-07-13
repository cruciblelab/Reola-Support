from __future__ import annotations
from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse

from server.config import config
from server import seclog


class MaxRequestBodyMiddleware:
    """Pure-ASGI middleware (not BaseHTTPMiddleware, which would itself
    buffer the whole body) enforcing a global cap on request body size. A
    Content-Length precheck alone isn't sufficient — it can be absent
    (chunked transfer-encoding) or lied about — so this drains and counts
    the body itself, the same approach server/routes/files.py already uses
    for uploads. Uploads enforce their own smaller, per-type limit there;
    this is a generous global backstop for every other (JSON/form) endpoint,
    which previously had no body-size cap at all.

    Buffers (bounded to limit+1 bytes) and only delegates to the wrapped app
    once the body is confirmed to fit, rejecting with 413 *before* the app
    starts processing. Raising from inside a wrapped receive() instead — the
    more obvious approach — doesn't work reliably: FastAPI swallows
    arbitrary exceptions raised while parsing the body into its own 400
    "error parsing body" response, before any exception of ours reaches us.
    """

    def __init__(self, app, get_limit_bytes):
        self.app = app
        self.get_limit_bytes = get_limit_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self.get_limit_bytes()
        buffered = []
        total = 0
        too_large = False

        while True:
            message = await receive()
            buffered.append(message)
            if message["type"] != "http.request":
                break
            total += len(message.get("body") or b"")
            if total > limit:
                too_large = True
                break
            if not message.get("more_body"):
                break

        if too_large:
            response = JSONResponse({"detail": "Request body too large"}, status_code=413)
            await response(scope, receive, send)
            return

        index = 0

        async def replay_receive():
            nonlocal index
            if index < len(buffered):
                message = buffered[index]
                index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)


def _max_request_body_bytes() -> int:
    # Stay above the largest configured per-type upload limit (+ multipart
    # overhead) so legitimate uploads — which enforce their own tighter cap
    # in files.py — are never rejected here first.
    per_type_max_mb = max(config.limits.max_file_size_mb, config.limits.max_image_size_mb)
    return (per_type_max_mb + 2) * 1024 * 1024


# Security headers added to every response. The admin panel relies on inline
# scripts/styles (onclick="...", style.cssText, etc.), so a strict CSP that
# drops 'unsafe-inline' would break it without a larger refactor of every
# inline handler. This CSP keeps inline script/style allowed but still closes
# off the attack surface that matters even with an XSS bug present: it stops
# a payload from exfiltrating data or loading a script from an
# attacker-controlled origin (default-src/connect-src 'self'), from injecting
# a <base> tag to hijack relative URLs (base-uri 'self'), from embedding
# plugins (object-src 'none'), and backs up X-Frame-Options against
# clickjacking (frame-ancestors). img-src additionally allows https: so admins
# can point widget/login branding at an externally-hosted logo URL — an <img>
# tag can't execute script, so this doesn't reopen the exfiltration/injection
# risks the other directives close off.
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-XSS-Protection": "1; mode=block",
    # Deny unused powerful browser APIs outright — defense-in-depth that closes
    # capability surface an XSS bug could otherwise reach, even though the CSP
    # above already allows 'unsafe-inline' for the admin panel's handlers.
    "Permissions-Policy": "accelerometer=(), camera=(), geolocation=(), microphone=(), usb=(), payment=()",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob: https:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'self'"
    ),
}


# ── Global per-IP flood throttle ──────────────────────────────────────────────
# A blanket per-IP request cap across EVERY endpoint, on top of the
# per-endpoint limits elsewhere. The per-endpoint limits each guard one abuse
# vector (login brute force, form spam, upload floods, …); this is the catch-
# all backstop for everything they don't name — an unlisted path, a client
# wedged in a retry loop, a buggy integration, or an authenticated admin
# hammering the API. Keyed by real client IP (trusted-proxy aware), enforced
# through the same Redis-aware sliding window as every other limit so the cap
# is correct cluster-wide. It only protects THIS instance and never touches
# the host or any other site alongside it.
#
# Cheap, high-frequency paths are exempt so the throttle counts dynamic work
# only: static assets and the widget script (a single page can pull many, and
# in production nginx usually serves these anyway) and the health/metrics
# probes that infra polls on a tight schedule.
_THROTTLE_EXEMPT_PREFIXES = ("/static/", "/health/", "/metrics/")
_THROTTLE_EXEMPT_EXACT = frozenset({"/widget.js", "/favicon.ico", "/health", "/metrics"})


def _throttle_exempt(path: str) -> bool:
    if path in _THROTTLE_EXEMPT_EXACT:
        return True
    return any(path.startswith(p) for p in _THROTTLE_EXEMPT_PREFIXES)


# ── Blocked path middleware ───────────────────────────────────────────────────
# Hard-block any HTTP request whose path could expose source code, config,
# secrets, or server internals — regardless of how the request is routed.
# This fires before every handler, so even if a misconfigured static mount or
# a future route accidentally exposes one of these files, the response is 404.
_BLOCKED_EXTENSIONS = frozenset({
    # Python source & compiled bytecode
    ".py", ".pyc", ".pyo", ".pyd",
    # Config & secrets
    ".env", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf",
    # Dependency / lock files
    ".txt",          # requirements.txt etc.
    ".lock",         # poetry.lock, package-lock.json
    # Shell & deployment scripts
    ".sh", ".bash",
    # Database files
    ".db", ".sqlite", ".sqlite3",
    # Certificates & keys
    ".pem", ".key", ".crt", ".cer", ".p12", ".pfx",
    # Editor / VCS internals
    ".gitignore", ".gitattributes",
})

_BLOCKED_PATH_SEGMENTS = frozenset({
    # Python package internals
    "__pycache__", "__init__",
    # VCS
    ".git", ".svn", ".hg",
    # Common secret filenames (no extension)
    ".env", ".htpasswd", ".htaccess",
    # Docker / CI internals
    ".dockerignore",
})

# Exact filenames that must never be served, independent of extension
_BLOCKED_FILENAMES = frozenset({
    "requirements.txt", "requirements-dev.txt",
    "config.yml", "config.yaml",
    "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
    ".env", ".env.local", ".env.production",
    "reola-support.sh",
    "migrate_encrypt.py",
    "README.md", "README.rst", "CHANGELOG.md",
    "pyproject.toml", "setup.cfg", "setup.py",
    "Makefile",
})


# Starlette's middleware decorator inserts at the front of the stack, so the
# LAST middleware decorated here ends up OUTERMOST (runs first on a request).
# global_ip_throttle is decorated first so that block_sensitive_paths (cheap,
# no I/O, decorated second/outermost below) gets first look at every request
# and rejects probe/scan traffic (.env, .git, etc.) with a 404 before it can
# burn through this IP's throttle budget — otherwise a scanner could exhaust
# an IP's allowance with junk requests and lock out that IP's real traffic.
#
# These are plain functions (not decorated with @app.middleware("http") here)
# so this module never has to import the FastAPI `app` instance — main.py
# registers them, in this exact order, via app.middleware("http")(...).
async def global_ip_throttle(request: Request, call_next):
    path = request.url.path
    if not _throttle_exempt(path):
        from server import ratelimit
        ip = seclog.client_ip(request)
        if not ratelimit.allow(
            f"global-ip:{ip}",
            config.rate_limits.global_ip_max,
            config.rate_limits.global_ip_window_seconds,
        ):
            return JSONResponse(
                {"detail": "Too many requests — slow down and try again shortly."},
                status_code=429,
                headers={"Retry-After": str(config.rate_limits.global_ip_window_seconds)},
            )
    return await call_next(request)


async def block_sensitive_paths(request: Request, call_next):
    path = request.url.path

    # Normalise: collapse double slashes, decode %2e/%2f traversal attempts
    from urllib.parse import unquote
    decoded = unquote(path).lower()

    # Block if any path segment matches a blocked segment
    segments = [s for s in decoded.split("/") if s]
    for seg in segments:
        if seg in _BLOCKED_PATH_SEGMENTS:
            return JSONResponse({"detail": "Not found"}, status_code=404)

    # Block by exact filename (last segment)
    if segments:
        last = segments[-1]
        if last in {f.lower() for f in _BLOCKED_FILENAMES}:
            return JSONResponse({"detail": "Not found"}, status_code=404)

        # Block by extension
        if "." in last:
            ext = "." + last.rsplit(".", 1)[-1]
            if ext in _BLOCKED_EXTENSIONS:
                # Whitelist: /widget.js, /static/admin/*.js|*.html, and the
                # public portal's /robots.txt (server/routes/portal.py) are
                # legitimate — .txt is blocked in general (requirements.txt
                # etc.) but robots.txt is the one standard exception every
                # crawler expects to find at the root.
                if not (
                    path == "/widget.js"
                    or path == "/robots.txt"
                    or path.startswith("/static/admin/")
                    or path.startswith("/static/locales/")
                ):
                    return JSONResponse({"detail": "Not found"}, status_code=404)

    return await call_next(request)


async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for k, v in _SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


# Only safe, navigable methods are redirected — a POST bounced to a new path
# would silently drop its body, so those fall through to normal handling.
_REDIRECT_METHODS = frozenset({"GET", "HEAD"})


async def apply_redirects(request: Request, call_next):
    """Serve operator-defined 301/302 portal redirects (the optional SEO Tools
    feature — see server/redirects_store.py) before the router runs, so a moved
    or renamed KB/portal URL is forwarded instead of 404ing. redirects_store
    .resolve() short-circuits to None when the feature is switched off, so the
    only cost on the common path is one cached settings read. Registered inside
    security_headers so a redirect response still carries the baseline headers."""
    if request.method in _REDIRECT_METHODS:
        try:
            from server import redirects_store
            match = redirects_store.resolve(request.url.path)
        except Exception:
            match = None
        if match:
            target, status_code = match
            if request.url.query and "?" not in target:
                target = f"{target}?{request.url.query}"
            redirects_store.note_hit(redirects_store.normalize_path(request.url.path))
            return RedirectResponse(url=target, status_code=status_code)
    return await call_next(request)
