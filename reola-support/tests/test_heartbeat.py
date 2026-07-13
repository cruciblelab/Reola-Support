"""Tests for server/heartbeat.py — cross-process liveness tracking for
background loops, backed by the Setting table."""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    db.Setting.delete().where(db.Setting.key.startswith("heartbeat:")).execute()


def test_record_creates_a_setting_row():
    from server import heartbeat, database as db
    heartbeat.record("cleanup")
    row = db.Setting.get(db.Setting.key == "heartbeat:cleanup")
    assert row.value == "ok"
    assert row.updated_at is not None


def test_record_upserts_on_repeated_calls():
    from server import heartbeat, database as db
    heartbeat.record("cleanup")
    first = db.Setting.get(db.Setting.key == "heartbeat:cleanup").updated_at
    heartbeat.record("cleanup")
    second = db.Setting.get(db.Setting.key == "heartbeat:cleanup").updated_at
    assert second >= first
    assert db.Setting.select().where(db.Setting.key == "heartbeat:cleanup").count() == 1


def test_all_heartbeats_returns_name_to_timestamp_dict():
    from server import heartbeat
    heartbeat.record("cleanup")
    heartbeat.record("email_poll")
    beats = heartbeat.all_heartbeats()
    assert set(beats) == {"cleanup", "email_poll"}
    for ts in beats.values():
        assert ts is not None


def test_all_heartbeats_empty_when_nothing_recorded():
    from server import heartbeat
    assert heartbeat.all_heartbeats() == {}


def test_all_heartbeats_does_not_leak_unrelated_settings():
    from server import heartbeat, database as db
    db.Setting.insert(key="unrelated_setting", value="x").execute()
    heartbeat.record("cleanup")
    beats = heartbeat.all_heartbeats()
    assert beats == {"cleanup": beats["cleanup"]}
    db.Setting.delete().where(db.Setting.key == "unrelated_setting").execute()
