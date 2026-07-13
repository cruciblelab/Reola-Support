"""
Observability tests (Faz 4): logging configures cleanly and the /metrics
endpoint behaves correctly whether or not prometheus_client is installed.
"""


def test_logging_setup_runs():
    from server import observability
    observability.setup_logging()  # must not raise


def test_metrics_endpoint():
    from server import observability
    import server.main as m
    from server.database import init_db
    init_db()

    from fastapi.testclient import TestClient
    client = TestClient(m.app)
    client.get("/health")  # generate some traffic

    r = client.get("/metrics")
    if observability.prometheus_available():
        assert r.status_code == 200
        assert "reola_support_http_requests_total" in r.text
        assert "reola_support_ws_connections" in r.text
    else:
        # Gracefully unavailable when the optional dep isn't installed.
        assert r.status_code == 501


def test_sentry_noop_without_dsn(monkeypatch):
    from server import observability
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert observability.setup_sentry() is False
