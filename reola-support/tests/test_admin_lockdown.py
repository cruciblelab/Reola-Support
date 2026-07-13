"""Tests for server/admin_lockdown.py and its enforcement across the whole
/api/admin/* router plus the /admin static SPA entry point."""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    from server import admin_lockdown
    admin_lockdown.set_lockdown(False)
    db.Setting.delete().where(db.Setting.key.startswith("admin_lockdown")).execute()


def test_not_locked_by_default():
    from server import admin_lockdown
    assert admin_lockdown.is_locked() is False
    assert admin_lockdown.status() == {"locked": False}


def test_set_lockdown_on_persists_reason_and_actor():
    from server import admin_lockdown
    admin_lockdown.set_lockdown(True, reason="suspected breach", by="console")
    assert admin_lockdown.is_locked() is True
    s = admin_lockdown.status()
    assert s["locked"] is True
    assert s["reason"] == "suspected breach"
    assert s["by"] == "console"
    assert s["since"] is not None


def test_set_lockdown_off_clears_flag():
    from server import admin_lockdown
    admin_lockdown.set_lockdown(True, reason="x")
    admin_lockdown.set_lockdown(False)
    assert admin_lockdown.is_locked() is False
    assert admin_lockdown.status() == {"locked": False}


def test_lockdown_blocks_every_api_admin_request_including_login():
    from fastapi.testclient import TestClient
    from server import admin_lockdown
    import server.main as m

    admin_lockdown.set_lockdown(True, reason="test lockdown")
    client = TestClient(m.app)
    r = client.post("/api/admin/login", json={"username": "x", "password": "y"})
    assert r.status_code == 503
    assert "locked" in r.json()["detail"].lower()

    r2 = client.get("/api/admin/me")
    assert r2.status_code == 503


def test_unlocking_restores_normal_admin_behavior():
    from fastapi.testclient import TestClient
    from server import admin_lockdown
    import server.main as m

    admin_lockdown.set_lockdown(True)
    admin_lockdown.set_lockdown(False)
    client = TestClient(m.app)
    r = client.post("/api/admin/login", json={"username": "nobody", "password": "wrong"})
    # Not locked anymore — falls through to normal auth handling (401/429ish),
    # never the lockdown's 503.
    assert r.status_code != 503


def test_lockdown_replaces_admin_spa_shell():
    from fastapi.testclient import TestClient
    from server import admin_lockdown
    import server.main as m

    admin_lockdown.set_lockdown(True, reason="test")
    client = TestClient(m.app)
    r = client.get("/admin")
    assert r.status_code == 503
    assert "locked" in r.text.lower()
