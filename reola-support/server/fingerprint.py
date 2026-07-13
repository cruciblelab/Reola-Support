"""
Device / session fingerprinting for admin & agent logins.

Every successful login is fingerprinted from the client IP and User-Agent.
The first time an account authenticates from a fingerprint it has never used
before — and the account already has at least one known device — a security
event and an audit entry are raised, so an operator can spot a stolen-
credential login from an unfamiliar device/network.

No new reversible PII is stored: the fingerprint itself is a one-way SHA-256
hash. The raw ip/user_agent kept on the KnownDevice row are only the most
recent values, purely so a flagged login can show *where* it came from.
"""
from __future__ import annotations
import hashlib
import ipaddress

from .clock import utcnow
from .database import KnownDevice, AuditLog, Agent
from . import seclog


def _ip_prefix(ip: str) -> str:
    """Reduce an IP to its network prefix (/24 for IPv4, /48 for IPv6).

    A normal dynamic-IP reassignment within the same ISP block then keeps the
    same fingerprint instead of looking like a brand-new device on every
    login, while a genuinely different network still produces a new one."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return "unknown"
    bits = 24 if addr.version == 4 else 48
    net = ipaddress.ip_network(f"{addr}/{bits}", strict=False)
    return str(net.network_address)


def compute(ip: str, user_agent: str) -> str:
    """Stable, non-reversible fingerprint for an (IP, User-Agent) pair."""
    raw = f"{_ip_prefix(ip)}|{(user_agent or '').strip()[:512]}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def record_login(agent: Agent, ip: str, user_agent: str) -> dict:
    """Record a successful login's device fingerprint.

    Returns {"new_device": bool, "fingerprint": str}. `new_device` is True
    only when this is a fingerprint the account has never used AND the account
    already had at least one other known device — a first-ever login has
    nothing to compare against and is never flagged. Best-effort: any failure
    is swallowed so fingerprinting can never block a legitimate login."""
    fp = compute(ip, user_agent)
    now = utcnow()
    existing = KnownDevice.get_or_none(
        (KnownDevice.agent == agent.id) & (KnownDevice.fingerprint == fp)
    )
    if existing:
        existing.last_seen = now
        existing.login_count = (existing.login_count or 0) + 1
        existing.ip_address = (ip or "")[:64]
        existing.user_agent = (user_agent or "")[:512]
        existing.save()
        return {"new_device": False, "fingerprint": fp}

    had_devices_before = (
        KnownDevice.select().where(KnownDevice.agent == agent.id).count() > 0
    )
    KnownDevice.create(
        agent=agent.id, fingerprint=fp,
        ip_address=(ip or "")[:64], user_agent=(user_agent or "")[:512],
        first_seen=now, last_seen=now, login_count=1,
    )
    if had_devices_before:
        seclog.new_device_login(ip, agent.username, fp)
        try:
            AuditLog.create(
                agent_name="System", action="new_device_login",
                target_type="agent", target_id=agent.id,
                details=f"New device fingerprint {fp[:12]}… from {ip or 'unknown'}",
            )
        except Exception:
            pass
    return {"new_device": had_devices_before, "fingerprint": fp}


def record_login_safe(agent: Agent, ip: str, user_agent: str) -> dict:
    """record_login() wrapped so it never raises into the login path."""
    try:
        return record_login(agent, ip, user_agent)
    except Exception:
        return {"new_device": False, "fingerprint": ""}
