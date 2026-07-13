"""SSRF guard for the 3rd-party widget-template importer.

`template_manager.import_third_party()` lets an admin point at an arbitrary
URL to fetch CSS from. "Admin-configured" isn't "trusted to reach internal
infrastructure" — the same class of risk as the existing webhook SSRF guard
in webhook_sender.py, just for a different feature. Kept as its own small
module (rather than importing reola_license_server.ssrf) because reola_license_server and
reola-support are separate deployable services that don't share a Python path.
Set TEMPLATE_IMPORT_ALLOW_INTERNAL=1 to override for deployments that
legitimately fetch from an internal endpoint.

`build_safe_target()` mirrors reola_license_server/ssrf.py's IP-pinning pattern:
`url_is_safe()` alone resolves the host once to validate it, but the actual
fetch performs its own independent resolution — a host that flips its DNS
answer between those two lookups (DNS rebinding) could pass the check and
still be dialed at a private address. Pinning the connection to the exact
address that was validated closes that TOCTOU window.
"""
from __future__ import annotations
import os
import asyncio
import socket
import ipaddress
from dataclasses import dataclass
from urllib.parse import urlparse

_ALLOW_INTERNAL = os.environ.get("TEMPLATE_IMPORT_ALLOW_INTERNAL", "").lower() in ("1", "true", "yes")


def _ip_blocked(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True  # unparseable → treat as unsafe
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


async def _resolve_public(url: str):
    """Shared core for url_is_safe / build_safe_target: parse `url`, resolve
    its host ONCE off the event loop, and return (parsed, port, [ips]) only if
    it's a plain http(s) URL whose every resolved address is public. Returns
    None for anything unparseable, non-http(s), or resolving to a
    private/loopback/link-local/reserved IP. Does not consult the
    allow-internal override — callers handle that."""
    try:
        p = urlparse(url)
    except Exception:
        return None
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    port = p.port or (443 if p.scheme == "https" else 80)
    try:
        # Check EVERY resolved address so a host that returns one public and
        # one private IP is still rejected.
        infos = await asyncio.to_thread(
            socket.getaddrinfo, p.hostname, port, 0, socket.SOCK_STREAM
        )
    except Exception:
        return None
    ips = [info[4][0] for info in infos]
    if not ips:
        return None
    for ip in ips:
        if _ip_blocked(ip):
            return None
    return p, port, ips


async def url_is_safe(url: str) -> bool:
    """True if `url` is a plain http(s) URL whose every resolved address is
    public. False for anything unparseable, non-http(s), or resolving to a
    private/loopback/link-local/reserved IP."""
    if _ALLOW_INTERNAL:
        return True
    resolved = await _resolve_public(url)
    return resolved is not None


@dataclass(frozen=True)
class SafeTarget:
    """How to reach a validated URL without a DNS-rebinding race.

    `url` is what to hand the HTTP client. When the host was resolved and
    validated here, `url` is *pinned to the literal IP that passed the
    public-address check*, so the client connects to that exact IP rather
    than re-resolving the name (a second resolution could return an internal
    address the first one didn't). `host_header` and `sni_hostname` carry the
    original hostname so the Host header and TLS certificate validation still
    work against the real name despite dialing an IP literal.

    When the operator has opted into TEMPLATE_IMPORT_ALLOW_INTERNAL, no
    pinning happens: `url` is the original URL and the host fields are None.
    """
    url: str
    host_header: str | None
    sni_hostname: str | None


async def build_safe_target(url: str) -> "SafeTarget | None":
    """Validate `url` and return a SafeTarget pinned to a freshly-resolved
    public IP, or None if the URL is unsafe. The single resolution done here
    is the one the caller actually connects to, so DNS can't be rebound to an
    internal address between the safety check and the request."""
    if _ALLOW_INTERNAL:
        return SafeTarget(url=url, host_header=None, sni_hostname=None)
    resolved = await _resolve_public(url)
    if resolved is None:
        return None
    p, port, ips = resolved
    # Pin to the first validated address; all of them passed _ip_blocked above.
    ip = ips[0]
    ip_netloc = f"[{ip}]" if ":" in ip else ip
    pinned_url = p._replace(netloc=f"{ip_netloc}:{port}").geturl()
    # Host header is the original authority (host[:port], no userinfo, default
    # ports omitted) — without it the client would derive Host from the IP.
    host_header = p.hostname + (f":{p.port}" if p.port else "")
    sni_hostname = p.hostname if p.scheme == "https" else None
    return SafeTarget(url=pinned_url, host_header=host_header, sni_hostname=sni_hostname)
