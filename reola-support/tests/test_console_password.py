"""Tests for server/console_password.py — the bcrypt password gate for the
terminal control panel (server/console_tui.py)."""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    db.Setting.delete().where(db.Setting.key == "console_control_password_hash").execute()


def test_not_set_by_default():
    from server import console_password
    assert console_password.is_set() is False
    assert console_password.check_password("anything") is False


def test_set_password_then_check_roundtrip():
    from server import console_password
    console_password.set_password("correct-horse-battery-staple")
    assert console_password.is_set() is True
    assert console_password.check_password("correct-horse-battery-staple") is True
    assert console_password.check_password("wrong") is False


def test_set_password_overwrites_previous():
    from server import console_password
    console_password.set_password("first-password")
    console_password.set_password("second-password")
    assert console_password.check_password("first-password") is False
    assert console_password.check_password("second-password") is True


def test_password_is_stored_hashed_not_plaintext():
    from server import console_password, database as db
    console_password.set_password("do-not-store-me-raw")
    row = db.Setting.get(db.Setting.key == "console_control_password_hash")
    assert "do-not-store-me-raw" not in row.value
