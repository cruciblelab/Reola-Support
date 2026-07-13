"""
Tests for device/session fingerprinting (server/fingerprint.py) and its
new-device detection on login.
"""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    from server import database as db
    db.KnownDevice.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()


def _agent(username="fp_agent"):
    from server import database as db
    return db.Agent.create(username=username, password_hash="x", role="admin")


def test_compute_is_stable_and_hex():
    from server import fingerprint
    a = fingerprint.compute("203.0.113.5", "Mozilla/5.0 (X)")
    b = fingerprint.compute("203.0.113.5", "Mozilla/5.0 (X)")
    assert a == b
    assert len(a) == 32 and all(c in "0123456789abcdef" for c in a)


def test_compute_same_for_same_ipv4_24_block():
    """A different host in the same /24 keeps the fingerprint stable, so a
    normal dynamic-IP reassignment doesn't masquerade as a new device."""
    from server import fingerprint
    ua = "Mozilla/5.0"
    assert fingerprint.compute("203.0.113.5", ua) == fingerprint.compute("203.0.113.200", ua)


def test_compute_differs_across_networks_and_user_agents():
    from server import fingerprint
    base = fingerprint.compute("203.0.113.5", "Mozilla/5.0")
    assert base != fingerprint.compute("8.8.8.8", "Mozilla/5.0")        # other network
    assert base != fingerprint.compute("203.0.113.5", "curl/8.0")        # other UA


def test_compute_handles_garbage_ip():
    from server import fingerprint
    # Must not raise on an unparseable IP — falls back to an "unknown" prefix.
    assert len(fingerprint.compute("not-an-ip", "UA")) == 32


def test_first_ever_login_is_not_flagged_as_new_device():
    from server import fingerprint, database as db
    agent = _agent()
    res = fingerprint.record_login(agent, "203.0.113.5", "UA-1")
    assert res["new_device"] is False  # nothing to compare against yet
    assert db.KnownDevice.select().where(db.KnownDevice.agent == agent.id).count() == 1
    # No audit entry for a first-ever login.
    assert db.AuditLog.select().where(db.AuditLog.action == "new_device_login").count() == 0


def test_repeat_login_same_device_updates_count_not_flag():
    from server import fingerprint, database as db
    agent = _agent()
    fingerprint.record_login(agent, "203.0.113.5", "UA-1")
    res = fingerprint.record_login(agent, "203.0.113.5", "UA-1")
    assert res["new_device"] is False
    dev = db.KnownDevice.get(db.KnownDevice.agent == agent.id)
    assert dev.login_count == 2
    assert db.KnownDevice.select().where(db.KnownDevice.agent == agent.id).count() == 1


def test_second_distinct_device_is_flagged_and_audited():
    from server import fingerprint, database as db
    agent = _agent()
    fingerprint.record_login(agent, "203.0.113.5", "UA-1")          # first device
    res = fingerprint.record_login(agent, "8.8.8.8", "UA-2")         # new device
    assert res["new_device"] is True
    assert db.KnownDevice.select().where(db.KnownDevice.agent == agent.id).count() == 2
    audits = db.AuditLog.select().where(db.AuditLog.action == "new_device_login")
    assert audits.count() == 1
    assert audits.first().target_id == agent.id


def test_record_login_safe_never_raises(monkeypatch):
    from server import fingerprint
    agent = _agent()
    monkeypatch.setattr(fingerprint, "record_login",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    # Must swallow and return a safe default rather than propagating.
    assert fingerprint.record_login_safe(agent, "1.2.3.4", "UA") == {
        "new_device": False, "fingerprint": ""}
