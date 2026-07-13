"""
Security event logging.

Failed admin logins are written to a dedicated file in a stable, parseable
format so Fail2ban (or any log monitor) can ban abusive IPs. Message bodies
and other sensitive content are never written here.
"""
from __future__ import annotations
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG_PATH = os.environ.get("REOLA_SUPPORT_SECURITY_LOG", "./data/security.log")

_logger = logging.getLogger("reola_support.security")
_logger.setLevel(logging.INFO)
_logger.propagate = False

if not _logger.handlers:
    try:
        Path(_LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(_LOG_PATH, maxBytes=2_000_000, backupCount=3)
    except Exception:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    _logger.addHandler(handler)


def _clean(value: str) -> str:
    # Keep the log line single-field and injection-safe.
    return "".join(c for c in str(value)[:64] if c.isalnum() or c in "._-@:")


def login_failed(ip: str, username: str) -> None:
    _logger.info("AUTH_FAIL ip=%s user=%s", _clean(ip or "unknown"), _clean(username or "?"))


def login_ok(ip: str, username: str) -> None:
    _logger.info("AUTH_OK ip=%s user=%s", _clean(ip or "unknown"), _clean(username or "?"))


def new_device_login(ip: str, username: str, fingerprint: str) -> None:
    """A successful login from a device fingerprint this account has never
    used before (and it already has at least one known device). Surfaced so a
    log monitor / operator can react to a possible credential-theft login."""
    _logger.info(
        "NEW_DEVICE ip=%s user=%s fp=%s",
        _clean(ip or "unknown"), _clean(username or "?"), _clean(fingerprint),
    )


_TRUSTED_PROXIES: frozenset[str] = frozenset(
    os.environ.get("TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(",")
)


def client_ip(request) -> str:
    """Real client IP.

    X-Forwarded-For is honoured only when the direct TCP peer is a
    trusted proxy (localhost / nginx on the same host by default).
    This prevents an attacker from spoofing their IP — and bypassing
    rate-limits or IP bans — by sending a crafted XFF header directly.

    To extend trust to additional proxy IPs set the environment variable:
        TRUSTED_PROXY_IPS=127.0.0.1,::1,10.0.0.1
    """
    direct_peer = request.client.host if request.client else None

    if direct_peer in _TRUSTED_PROXIES:
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            # Take the *first* (leftmost) address — the original client IP
            # as appended by the outermost trusted proxy.
            return xff.split(",")[0].strip() or direct_peer or "unknown"

    return direct_peer or "unknown"
