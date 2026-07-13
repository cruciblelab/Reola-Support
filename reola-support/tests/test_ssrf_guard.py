"""Tests for the SSRF guard on 3rd-party template import URLs (ssrf_guard.py).
Mirrors reola_license_server/tests/test_ssrf.py's coverage of the equivalent guard
there, including build_safe_target's DNS-rebinding-closing IP pinning.
"""
import asyncio
import ipaddress

from server import ssrf_guard


def _run(coro):
    return asyncio.run(coro)


def test_blocks_loopback():
    assert _run(ssrf_guard.url_is_safe("http://127.0.0.1/x")) is False
    assert _run(ssrf_guard.url_is_safe("http://localhost/x")) is False


def test_blocks_cloud_metadata_address():
    assert _run(ssrf_guard.url_is_safe("http://169.254.169.254/latest/meta-data/")) is False


def test_blocks_private_ranges():
    assert _run(ssrf_guard.url_is_safe("http://10.0.0.5/x")) is False
    assert _run(ssrf_guard.url_is_safe("http://192.168.1.1/x")) is False
    assert _run(ssrf_guard.url_is_safe("http://172.16.0.1/x")) is False


def test_blocks_unspecified_address():
    assert _run(ssrf_guard.url_is_safe("http://0.0.0.0/x")) is False


def test_blocks_non_http_scheme():
    assert _run(ssrf_guard.url_is_safe("ftp://example.com/x")) is False
    assert _run(ssrf_guard.url_is_safe("file:///etc/passwd")) is False


def test_blocks_empty_or_unparseable():
    assert _run(ssrf_guard.url_is_safe("")) is False
    assert _run(ssrf_guard.url_is_safe("not a url")) is False


def test_blocks_hostless_url():
    assert _run(ssrf_guard.url_is_safe("http:///path")) is False


def test_allows_public_https_host():
    assert _run(ssrf_guard.url_is_safe("https://example.com/x")) is True


def test_allows_public_ip_literal():
    assert _run(ssrf_guard.url_is_safe("http://93.184.216.34/x")) is True


def test_allow_internal_override(monkeypatch):
    # _ALLOW_INTERNAL is read from the env once at import time, so the override
    # is exercised here the same way other tests in this module exercise it:
    # patching the module-level flag directly rather than the env var.
    monkeypatch.setattr(ssrf_guard, "_ALLOW_INTERNAL", True)
    assert _run(ssrf_guard.url_is_safe("http://127.0.0.1/x")) is True
    monkeypatch.setattr(ssrf_guard, "_ALLOW_INTERNAL", False)
    assert _run(ssrf_guard.url_is_safe("http://127.0.0.1/x")) is False


# ── build_safe_target: IP pinning that closes the DNS-rebinding TOCTOU ──────

def test_build_safe_target_rejects_unsafe_url():
    assert _run(ssrf_guard.build_safe_target("http://127.0.0.1/x")) is None
    assert _run(ssrf_guard.build_safe_target("http://169.254.169.254/latest/")) is None
    assert _run(ssrf_guard.build_safe_target("ftp://example.com/x")) is None
    assert _run(ssrf_guard.build_safe_target("not a url")) is None


def test_build_safe_target_pins_to_resolved_ip(monkeypatch):
    """The returned URL must dial a literal IP -- not the hostname -- so the
    actual fetch can't re-resolve to a different (internal) address after the
    check ran (the DNS-rebinding TOCTOU the simple url_is_safe() doesn't
    close)."""
    async def _fake_getaddrinfo(host, port, *a, **k):
        return [(2, 1, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(ssrf_guard.asyncio, "to_thread",
                         lambda fn, *a, **k: _fake_getaddrinfo(*a, **k))
    t = _run(ssrf_guard.build_safe_target("https://theme.example.com:8443/x.css?v=1"))
    assert t is not None
    assert t.url == "https://93.184.216.34:8443/x.css?v=1"
    assert "theme.example.com" not in t.url
    assert t.host_header == "theme.example.com:8443"
    assert t.sni_hostname == "theme.example.com"


def test_build_safe_target_rejects_when_one_resolved_ip_is_internal(monkeypatch):
    """A host resolving to one public AND one private address is rejected --
    a rebinding host can't sneak an internal IP past the check by also
    returning a public one."""
    async def _fake_getaddrinfo(host, port, *a, **k):
        return [
            (2, 1, 6, "", ("93.184.216.34", port)),
            (2, 1, 6, "", ("10.0.0.5", port)),
        ]

    monkeypatch.setattr(ssrf_guard.asyncio, "to_thread",
                         lambda fn, *a, **k: _fake_getaddrinfo(*a, **k))
    assert _run(ssrf_guard.build_safe_target("https://rebind.example.com/x")) is None


def test_build_safe_target_http_has_no_sni(monkeypatch):
    async def _fake_getaddrinfo(host, port, *a, **k):
        return [(2, 1, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(ssrf_guard.asyncio, "to_thread",
                         lambda fn, *a, **k: _fake_getaddrinfo(*a, **k))
    t = _run(ssrf_guard.build_safe_target("http://theme.example.com/x.css"))
    assert t is not None
    assert t.url == "http://93.184.216.34:80/x.css"
    assert t.host_header == "theme.example.com"
    assert t.sni_hostname is None


def test_build_safe_target_ipv6_pin_is_bracketed(monkeypatch):
    async def _fake_getaddrinfo(host, port, *a, **k):
        return [(10, 1, 6, "", ("2606:4700::1234", port, 0, 0))]

    monkeypatch.setattr(ssrf_guard.asyncio, "to_thread",
                         lambda fn, *a, **k: _fake_getaddrinfo(*a, **k))
    t = _run(ssrf_guard.build_safe_target("https://v6.example.com/x.css"))
    assert t is not None
    assert t.url == "https://[2606:4700::1234]:443/x.css"
    assert ipaddress.ip_address("2606:4700::1234")


def test_build_safe_target_allow_internal_skips_pinning(monkeypatch):
    monkeypatch.setattr(ssrf_guard, "_ALLOW_INTERNAL", True)
    t = _run(ssrf_guard.build_safe_target("http://127.0.0.1/x"))
    assert t is not None
    assert t.url == "http://127.0.0.1/x"
    assert t.host_header is None
    assert t.sni_hostname is None
