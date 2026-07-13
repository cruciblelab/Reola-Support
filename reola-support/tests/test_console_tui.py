"""Tests for the pure data-formatting layer of server/console_tui.py (the
Central Monitoring, Control and Management curses panel).

These exercise the section_*() functions directly — they return plain
(text, style) tuples and touch no curses APIs, so they're fully testable
without a real TTY. The curses drawing/input loop itself needs a real
terminal and is verified manually (see server/console_tui.py's docstring).
"""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.BlacklistedIP.delete().execute()
    db.KnownDevice.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()
    db.Setting.delete().where(db.Setting.key.startswith("heartbeat:")).execute()


def test_disables_ansi_color_in_reused_console_renderers():
    # console_tui imports console and flips its global color switch off at
    # import time, since curses applies its own per-line attributes instead
    # of interpreting embedded ANSI escape codes.
    from server import console_tui, console
    assert console._COLOR is False
    assert console_tui  # imported without error


def test_section_overview_lists_open_conversations():
    from server import console_tui, database as db
    db.Conversation.create(
        visitor_id="v4_" + "a" * 32, visitor_name="Ada Lovelace",
        status="open", ip_address="198.51.100.1",
    )
    lines = console_tui.section_overview()
    joined = "\n".join(t for t, _ in lines)
    assert "Agents online" in joined
    assert "Ada Lovelace" in joined


def test_section_security_empty_and_populated(monkeypatch, tmp_path):
    from server import console_tui, console
    log_path = tmp_path / "security.log"
    monkeypatch.setattr(console.seclog, "_LOG_PATH", str(log_path))
    assert "no security events" in console_tui.section_security()[0][0]
    log_path.write_text("2020-01-01 00:00:00 AUTH_FAIL ip=1.2.3.4 user=x\n", encoding="utf-8")
    lines = console_tui.section_security()
    assert any("AUTH_FAIL" in t for t, _ in lines)
    assert any(style == "bad" for _, style in lines)


def test_section_blacklist_reflects_bans():
    from server import console_tui, console
    console.op_ban("203.0.113.50", "spam")
    lines = console_tui.section_blacklist()
    joined = "\n".join(t for t, _ in lines)
    assert "203.0.113.50" in joined
    assert "spam" in joined


def test_section_bruteforce_flags_over_threshold(monkeypatch, tmp_path):
    from server import console_tui, console
    log_path = tmp_path / "security.log"
    now = console.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    log_path.write_text(
        "\n".join(f"{now} AUTH_FAIL ip=9.9.9.9 user=x" for _ in range(6)) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(console.seclog, "_LOG_PATH", str(log_path))
    lines = console_tui.section_bruteforce()
    assert any("OVER THRESHOLD" in t for t, _ in lines)
    assert any(style == "bad" for _, style in lines)


def test_section_devices_empty_state():
    from server import console_tui
    lines = console_tui.section_devices()
    assert lines[0][0].startswith("(no login devices")


def test_section_audit_reports_intact_chain():
    from server import console_tui, database as db
    db.AuditLog.create(agent_name="x", action="a")
    lines = console_tui.section_audit()
    assert any("intact" in t for t, _ in lines)


def test_section_management_reports_heartbeats():
    from server import console_tui, heartbeat
    heartbeat.record("cleanup")
    lines = console_tui.section_management()
    joined = "\n".join(t for t, _ in lines)
    assert "Background loops" in joined
    assert "cleanup" in joined


def test_section_performance_reports_unavailable_when_unreachable(monkeypatch):
    from server import console_tui
    monkeypatch.setattr(console_tui, "_fetch_metrics_text", lambda timeout=1.5: None)
    lines = console_tui.section_performance()
    assert any("unavailable" in t for t, _ in lines)
    assert lines[0][1] == "bad"


def test_metric_lines_filters_by_exact_name():
    from server import console_tui
    text = (
        "reola_support_ws_connections{kind=\"agent\"} 2.0\n"
        "reola_support_ws_connections_created{kind=\"agent\"} 2.0\n"
    )
    matched = console_tui._metric_lines(text, "reola_support_ws_connections")
    assert matched == ['reola_support_ws_connections{kind="agent"} 2.0']


def test_sections_registry_covers_all_nine_keys():
    from server import console_tui
    keys = [key for key, _, _ in console_tui._SECTIONS]
    assert keys == [str(i) for i in range(1, 10)]


def test_section_channels_reflects_registered_adapters():
    from server import console_tui
    lines = console_tui.section_channels()
    joined = "\n".join(t for t, _ in lines)
    assert "telegram" in joined
    assert "discord" in joined


def test_section_management_includes_lockdown_and_key_rotation():
    from server import console_tui
    lines = console_tui.section_management()
    joined = "\n".join(t for t, _ in lines)
    assert "Lockdown:" in joined
    assert "not locked" in joined
    assert "Encryption key last rotated" in joined


# ── _authenticate() — the control-panel password gate ──────────────────────────

def test_authenticate_rejects_non_tty(monkeypatch):
    from server import console_tui
    monkeypatch.setattr(console_tui.sys.stdin, "isatty", lambda: False)
    assert console_tui._authenticate() is False


def test_authenticate_first_run_sets_password(monkeypatch):
    from server import console_tui, console_password, database as db
    db.Setting.delete().where(db.Setting.key == "console_control_password_hash").execute()
    monkeypatch.setattr(console_tui.sys.stdin, "isatty", lambda: True)
    answers = iter(["new-secret-pw", "new-secret-pw"])
    monkeypatch.setattr(console_tui.getpass, "getpass", lambda prompt="": next(answers))
    assert console_tui._authenticate() is True
    assert console_password.check_password("new-secret-pw") is True
    db.Setting.delete().where(db.Setting.key == "console_control_password_hash").execute()


def test_authenticate_first_run_mismatched_confirmation_fails(monkeypatch):
    from server import console_tui, console_password, database as db
    db.Setting.delete().where(db.Setting.key == "console_control_password_hash").execute()
    monkeypatch.setattr(console_tui.sys.stdin, "isatty", lambda: True)
    answers = iter(["one-pw", "different-pw"])
    monkeypatch.setattr(console_tui.getpass, "getpass", lambda prompt="": next(answers))
    assert console_tui._authenticate() is False
    assert console_password.is_set() is False


def test_authenticate_existing_password_correct(monkeypatch):
    from server import console_tui, console_password, database as db
    console_password.set_password("hunter2")
    monkeypatch.setattr(console_tui.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(console_tui.getpass, "getpass", lambda prompt="": "hunter2")
    assert console_tui._authenticate() is True
    db.Setting.delete().where(db.Setting.key == "console_control_password_hash").execute()


def test_authenticate_existing_password_wrong_exhausts_attempts(monkeypatch):
    from server import console_tui, console_password, database as db
    console_password.set_password("hunter2")
    monkeypatch.setattr(console_tui.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(console_tui.getpass, "getpass", lambda prompt="": "wrong-guess")
    assert console_tui._authenticate() is False
    db.Setting.delete().where(db.Setting.key == "console_control_password_hash").execute()
