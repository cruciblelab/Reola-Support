"""
The global per-IP flood throttle (server/main.py global_ip_throttle
middleware) is the blanket DDoS/abuse backstop: a per-IP cap across every
endpoint, on top of the per-endpoint limits. It must trip for a single IP
that floods *any* path, must exempt cheap static/health/metrics paths, and
must read its caps live from config so an operator can tune them.
"""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    import server.main as m
    return TestClient(m.app)


@pytest.fixture(autouse=True)
def _reset():
    from server import ratelimit
    from server.config import config
    ratelimit._store.clear()
    saved = (config.rate_limits.global_ip_max, config.rate_limits.global_ip_window_seconds)
    yield
    config.rate_limits.global_ip_max, config.rate_limits.global_ip_window_seconds = saved
    ratelimit._store.clear()


def test_flood_on_unrouted_path_is_throttled(client):
    from server.config import config
    config.rate_limits.global_ip_max = 5
    config.rate_limits.global_ip_window_seconds = 60

    # The middleware runs before routing, so even a 404 path is counted —
    # a flood can't dodge the cap by hitting paths that don't exist.
    seen_429 = False
    for _ in range(5):
        assert client.get("/no-such-path-xyz").status_code == 404
    for _ in range(5):
        if client.get("/no-such-path-xyz").status_code == 429:
            seen_429 = True
            break
    assert seen_429, "global throttle never tripped after exceeding the cap"


def test_429_carries_retry_after(client):
    from server.config import config
    config.rate_limits.global_ip_max = 2
    config.rate_limits.global_ip_window_seconds = 30

    for _ in range(2):
        client.get("/no-such-path-xyz")
    r = client.get("/no-such-path-xyz")
    assert r.status_code == 429
    assert r.headers.get("Retry-After") == "30"


def test_static_and_health_are_exempt(client):
    from server.config import config
    config.rate_limits.global_ip_max = 1
    config.rate_limits.global_ip_window_seconds = 60

    # Burn the dynamic budget first so we know the IP is already over the cap.
    client.get("/no-such-path-xyz")
    assert client.get("/no-such-path-xyz").status_code == 429

    # Exempt paths must keep working regardless — many hits, never a 429.
    for _ in range(20):
        assert client.get("/health").status_code != 429
        assert client.get("/widget.js").status_code != 429


def test_blocked_sensitive_path_does_not_consume_throttle_budget(client):
    # block_sensitive_paths must run first: a probe for a blocked filename
    # is rejected cheaply (404) without ever touching this IP's throttle
    # bucket, so a scanner can't use junk requests to lock out real traffic.
    from server.config import config
    config.rate_limits.global_ip_max = 3
    config.rate_limits.global_ip_window_seconds = 60

    for _ in range(50):
        assert client.get("/.env").status_code == 404

    # The dynamic budget must still be fully available afterwards.
    for _ in range(3):
        assert client.get("/no-such-path-xyz").status_code == 404
    assert client.get("/no-such-path-xyz").status_code == 429


def test_health_prefix_does_not_exempt_unrelated_paths(client):
    # "/health" must be matched exactly (or as a "/health/..." prefix), not
    # as a bare string prefix — otherwise "/healthxyz" would also dodge the
    # throttle even though it isn't a real health-check path.
    from server.config import config
    config.rate_limits.global_ip_max = 1
    config.rate_limits.global_ip_window_seconds = 60

    client.get("/healthxyz")
    assert client.get("/healthxyz").status_code == 429
