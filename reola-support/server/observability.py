"""
Observability: structured logging, Prometheus metrics, and Sentry error
tracking. Everything here is OPTIONAL and degrades gracefully:

  • Logging is always on (stdout). LOG_LEVEL controls verbosity; LOG_JSON=1
    switches to one-JSON-object-per-line for log shippers.
  • Prometheus is active only if `prometheus_client` is installed. If it isn't,
    the /metrics endpoint returns 501 and the middleware is a no-op — the app
    runs unchanged.
  • Sentry is active only if SENTRY_DSN is set (and `sentry_sdk` installed).

This keeps a tiny single-VPS install dependency-light while letting a larger
deployment turn on real telemetry with env vars alone.
"""
from __future__ import annotations
import os
import sys
import json
import time
import logging

logger = logging.getLogger("reola_support")


# ── Structured logging ────────────────────────────────────────────────────────
class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging() -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    use_json = os.environ.get("LOG_JSON", "").lower() in ("1", "true", "yes")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        _JsonFormatter() if use_json
        else logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    try:
        root.setLevel(level)
    except ValueError:
        root.setLevel(logging.INFO)


# ── Prometheus metrics (optional) ─────────────────────────────────────────────
try:
    from prometheus_client import (
        Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST,
    )
    _PROM = True
except Exception:
    _PROM = False

if _PROM:
    HTTP_REQUESTS = Counter(
        "reola_support_http_requests_total", "HTTP requests",
        ["method", "path", "status"],
    )
    HTTP_LATENCY = Histogram(
        "reola_support_http_request_seconds", "HTTP request latency (s)",
        ["method", "path"],
    )
    WS_MESSAGES = Counter(
        "reola_support_ws_messages_total", "WebSocket frames handled",
        ["direction"],
    )
    WS_CONNECTIONS = Gauge(
        "reola_support_ws_connections", "Active WebSocket connections", ["kind"],
    )


def prometheus_available() -> bool:
    return _PROM


def record_ws_message(direction: str) -> None:
    """direction: 'inbound' (received from a client) or 'outbound'."""
    if _PROM:
        try:
            WS_MESSAGES.labels(direction).inc()
        except Exception:
            pass


def _route_template(request) -> str:
    # Use the matched route's path TEMPLATE (e.g. /api/admin/conversations/{id})
    # rather than the concrete path, so per-ID URLs don't explode label
    # cardinality. Unmatched requests (404s) bucket under "unmatched".
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


async def metrics_middleware(request, call_next):
    if not _PROM:
        return await call_next(request)
    start = time.perf_counter()
    response = await call_next(request)
    try:
        path = _route_template(request)
        HTTP_LATENCY.labels(request.method, path).observe(time.perf_counter() - start)
        HTTP_REQUESTS.labels(request.method, path, str(response.status_code)).inc()
    except Exception:
        pass
    return response


def metrics_response():
    """(body, content_type) for /metrics, refreshing live connection gauges
    first. Returns (None, None) when Prometheus isn't available."""
    if not _PROM:
        return None, None
    try:
        from .ws_manager import manager
        s = manager.stats()
        WS_CONNECTIONS.labels("visitor").set(s.get("visitor_sockets", 0))
        WS_CONNECTIONS.labels("agent").set(s.get("agents", 0))
    except Exception:
        pass
    return generate_latest(), CONTENT_TYPE_LATEST


# ── Sentry error tracking (optional) ──────────────────────────────────────────
def setup_sentry() -> bool:
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
        sentry_sdk.init(
            dsn=dsn,
            traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0") or 0),
            environment=os.environ.get("SENTRY_ENV", "production"),
        )
        logger.info("Sentry error tracking enabled.")
        return True
    except Exception as e:
        logger.warning("Sentry requested (SENTRY_DSN set) but init failed: %s", e)
        return False
