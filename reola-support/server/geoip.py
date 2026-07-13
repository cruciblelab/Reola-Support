from __future__ import annotations
"""Lightweight, dependency-free IP geolocation resolver.

Uses the ip-api.com free endpoint. Returns empty fields silently when there
is no network access or the IP is private/local. Results are cached in memory.
"""
import json
import urllib.request
from typing import Dict

# Unbounded growth would leak memory over a long-running process — one new
# conversation from a never-before-seen IP adds one entry, and a public chat
# widget can see many thousands of distinct visitor IPs over weeks of uptime.
# FIFO-evict the oldest entry once the cache fills rather than tracking real
# LRU/TTL, since geolocation for a given IP essentially never changes.
_CACHE_MAX_ENTRIES = 10_000
_cache: Dict[str, dict] = {}

_PRIVATE_PREFIXES = ("10.", "192.168.", "127.", "0.", "172.16.", "172.17.",
                     "172.18.", "172.19.", "172.20.", "172.21.", "172.22.",
                     "172.23.", "172.24.", "172.25.", "172.26.", "172.27.",
                     "172.28.", "172.29.", "172.30.", "172.31.", "::1", "fc",
                     "fd", "fe80")


def _is_private(ip: str) -> bool:
    if not ip or ip == "unknown":
        return True
    return ip.startswith(_PRIVATE_PREFIXES)


def lookup(ip: str) -> dict:
    """Return {'country': str, 'city': str}. Empty strings on error or private IP."""
    if _is_private(ip):
        return {"country": "", "city": ""}
    if ip in _cache:
        return _cache[ip]
    result = {"country": "", "city": ""}
    try:
        url = f"http://ip-api.com/json/{ip}?fields=status,country,city"
        req = urllib.request.Request(url, headers={"User-Agent": "reola-support"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("status") == "success":
            result = {
                "country": data.get("country", "") or "",
                "city": data.get("city", "") or "",
            }
    except Exception:
        pass
    if len(_cache) >= _CACHE_MAX_ENTRIES:
        _cache.pop(next(iter(_cache)), None)
    _cache[ip] = result
    return result
