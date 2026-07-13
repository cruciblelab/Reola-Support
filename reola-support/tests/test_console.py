"""
Tests for the terminal operations console (server/console.py): data
snapshots, renderers, and the audited mutating operations.
"""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    from server import database as db
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.BlacklistedIP.delete().execute()
    db.KnownDevice.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()


def _seed_conversation(status="open", name="Grace Hopper"):
    from server import database as db
    c = db.Conversation.create(
        visitor_id="v4_" + "b" * 32, visitor_name=name,
        visitor_email="grace@navy.mil", status=status, ip_address="198.51.100.7",
    )
    db.Message.create(conversation=c.id, sender_type="visitor", content="is anyone there?")
    db.Message.create(conversation=c.id, sender_type="agent", content="yes — hello!")
    return c


def test_snapshot_counts():
    from server import console, database as db
    db.Agent.create(username="on", password_hash="x", is_online=True)
    db.Agent.create(username="off", password_hash="x", is_online=False)
    _seed_conversation(status="open")
    _seed_conversation(status="closed")
    s = console.snapshot()
    assert s["agents_online"] == 1
    assert s["open"] == 1
    assert s["closed"] == 1


def test_recent_conversations_excludes_closed():
    from server import console
    _seed_conversation(status="open", name="Open One")
    _seed_conversation(status="closed", name="Closed One")
    names = [c.visitor_name for c in console.recent_conversations()]
    assert "Open One" in names
    assert "Closed One" not in names


def test_op_view_decrypts_visitor_and_messages():
    from server import console
    c = _seed_conversation()
    out = console.op_view(c.id)
    # EncryptedCharField/EncryptedTextField decrypt transparently on read.
    assert "Grace Hopper" in out
    assert "is anyone there?" in out
    assert "yes — hello!" in out


def test_op_view_unknown_id():
    from server import console
    assert "no conversation" in console.op_view(999999)


def test_op_ban_creates_blacklist_and_audit():
    from server import console, database as db
    msg = console.op_ban("203.0.113.99", "abuse")
    assert "blacklisted" in msg
    assert db.BlacklistedIP.select().where(db.BlacklistedIP.ip == "203.0.113.99").count() == 1
    assert db.AuditLog.select().where(
        (db.AuditLog.action == "ban_ip") & (db.AuditLog.agent_name == "console")
    ).count() == 1


def test_op_ban_is_idempotent():
    from server import console, database as db
    console.op_ban("203.0.113.99")
    msg = console.op_ban("203.0.113.99")
    assert "already" in msg
    assert db.BlacklistedIP.select().where(db.BlacklistedIP.ip == "203.0.113.99").count() == 1


def test_op_unban_removes_and_audits():
    from server import console, database as db
    console.op_ban("203.0.113.99")
    msg = console.op_unban("203.0.113.99")
    assert "removed" in msg
    assert db.BlacklistedIP.select().where(db.BlacklistedIP.ip == "203.0.113.99").count() == 0
    assert db.AuditLog.select().where(db.AuditLog.action == "unban_ip").count() == 1


def test_op_unban_unknown_ip():
    from server import console
    assert "not blacklisted" in console.op_unban("10.10.10.10")


def test_op_close_sets_status_and_audits():
    from server import console, database as db
    c = _seed_conversation(status="open")
    msg = console.op_close(c.id)
    assert "closed conversation" in msg
    refreshed = db.Conversation.get(db.Conversation.id == c.id)
    assert refreshed.status == "closed"
    assert refreshed.closed_at is not None
    assert db.AuditLog.select().where(db.AuditLog.action == "close_conversation").count() == 1


def test_op_close_already_closed():
    from server import console
    c = _seed_conversation(status="closed")
    assert "already closed" in console.op_close(c.id)


def test_op_close_unknown_id():
    from server import console
    assert "no conversation" in console.op_close(424242)


def test_render_dashboard_runs_without_error():
    from server import console
    _seed_conversation()
    out = console.render_dashboard()
    assert "Operator Console" in out
    assert "Active conversations" in out


def test_main_status_oneshot_exits_zero(capsys):
    from server import console
    _seed_conversation()
    rc = console.main(["status"])
    assert rc == 0
    assert "Operator Console" in capsys.readouterr().out


def test_main_unknown_command_returns_2(capsys):
    from server import console
    rc = console.main(["frobnicate"])
    assert rc == 2


def test_sparkline_scales_and_handles_empty():
    from server import console
    assert console._sparkline([]) == ""
    assert console._sparkline([0, 0, 0]) == console._SPARK[0] * 3
    line = console._sparkline([0, 5, 10])
    assert line[0] == console._SPARK[0]
    assert line[-1] == console._SPARK[-1]


def test_message_volume_buckets_recent_messages():
    from server import console, database as db
    c = _seed_conversation()
    # Two messages already seeded "now" → land in the last (newest) bucket.
    vol = console.message_volume(24)
    assert len(vol) == 24
    assert vol[-1] >= 2
    assert sum(vol) >= 2


def test_render_graph_runs():
    from server import console
    _seed_conversation()
    out = console.render_graph(24)
    assert "Messages / hour" in out
    assert "total" in out


def test_render_audit_verify_reports_intact():
    from server import console, database as db
    db.AuditLog.delete().execute()
    db.AuditLog.create(agent_name="x", action="a")
    db.AuditLog.create(agent_name="x", action="b")
    out = console.render_audit_verify()
    assert "intact" in out
    assert "2 entries" in out


def test_render_audit_verify_reports_tamper():
    from server import console, database as db
    db.AuditLog.delete().execute()
    db.AuditLog.create(agent_name="x", action="a")
    row = db.AuditLog.create(agent_name="x", action="b")
    db.database.execute_sql("UPDATE audit_logs SET details=? WHERE id=?", ("evil", row.id))
    out = console.render_audit_verify()
    assert "TAMPERED" in out
    assert f"#{row.id}" in out


def test_header_shows_support_talk_brand():
    from server import console
    out = console.render_header()
    assert "Reola Support" in out
    assert "reola.dev" in out


def test_rotate_key_requires_keys_non_tty(monkeypatch, capsys):
    from server import console
    monkeypatch.delenv("DATA_ENCRYPTION_KEY_OLD", raising=False)
    monkeypatch.delenv("DATA_ENCRYPTION_KEY_NEW", raising=False)
    monkeypatch.setattr(console.sys.stdin, "isatty", lambda: False)
    rc = console.run_rotate_key()
    assert rc == 2
    assert "DATA_ENCRYPTION_KEY_OLD" in capsys.readouterr().out


# ── list_blacklist / brute_force_summary / heartbeats (Central Monitoring) ────

def test_list_blacklist_returns_rows_newest_first():
    from server import console, database as db
    console.op_ban("203.0.113.1", "spam")
    console.op_ban("203.0.113.2", "abuse")
    rows = console.list_blacklist()
    assert [r.ip for r in rows] == ["203.0.113.2", "203.0.113.1"]


def test_render_blacklist_empty_and_populated():
    from server import console
    assert "empty" in console.render_blacklist([])
    console.op_ban("203.0.113.5", "abuse")
    out = console.render_blacklist(console.list_blacklist())
    assert "203.0.113.5" in out
    assert "abuse" in out


def _write_security_log(monkeypatch, tmp_path, lines):
    from server import console
    log_path = tmp_path / "security.log"
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(console.seclog, "_LOG_PATH", str(log_path))
    return log_path


def test_brute_force_summary_counts_recent_auth_fails(monkeypatch, tmp_path):
    from server import console
    now = console.utcnow()
    recent = now.strftime("%Y-%m-%d %H:%M:%S")
    _write_security_log(monkeypatch, tmp_path, [
        f"{recent} AUTH_FAIL ip=203.0.113.9 user=alice",
        f"{recent} AUTH_FAIL ip=203.0.113.9 user=alice",
        f"{recent} AUTH_FAIL ip=203.0.113.9 user=alice",
        f"{recent} AUTH_FAIL ip=203.0.113.9 user=alice",
        f"{recent} AUTH_FAIL ip=203.0.113.9 user=alice",
        f"{recent} AUTH_FAIL ip=198.51.100.1 user=bob",
        f"{recent} AUTH_OK ip=198.51.100.1 user=bob",
    ])
    rows = console.brute_force_summary(minutes=15)
    by_ip = {r["ip"]: r for r in rows}
    assert by_ip["203.0.113.9"]["count"] == 5
    assert by_ip["203.0.113.9"]["over_threshold"] is True
    assert by_ip["198.51.100.1"]["count"] == 1
    assert by_ip["198.51.100.1"]["over_threshold"] is False


def test_brute_force_summary_ignores_stale_entries(monkeypatch, tmp_path):
    from server import console
    from datetime import timedelta
    old = (console.utcnow() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    _write_security_log(monkeypatch, tmp_path, [
        f"{old} AUTH_FAIL ip=203.0.113.9 user=alice",
    ])
    assert console.brute_force_summary(minutes=15) == []


def test_brute_force_summary_missing_log_file(monkeypatch, tmp_path):
    from server import console
    monkeypatch.setattr(console.seclog, "_LOG_PATH", str(tmp_path / "does-not-exist.log"))
    assert console.brute_force_summary() == []


def test_render_bruteforce_empty_and_populated():
    from server import console
    assert "no failed logins" in console.render_bruteforce([])
    rows = [{"ip": "1.2.3.4", "count": 9, "user": "bob", "over_threshold": True}]
    out = console.render_bruteforce(rows)
    assert "1.2.3.4" in out
    assert "OVER THRESHOLD" in out


def test_render_heartbeats_empty_and_populated(monkeypatch):
    from server import console, heartbeat, database as db
    db.Setting.delete().where(db.Setting.key.startswith("heartbeat:")).execute()
    assert "no heartbeats" in console.render_heartbeats()
    heartbeat.record("cleanup")
    out = console.render_heartbeats()
    assert "cleanup" in out


def test_menu_and_oneshot_dispatch_new_commands(capsys):
    from server import console
    console.op_ban("203.0.113.10")
    assert console.main(["blacklist"]) == 0
    assert "203.0.113.10" in capsys.readouterr().out
    assert console.main(["bruteforce"]) == 0
    capsys.readouterr()
    assert console.main(["heartbeats"]) == 0
    capsys.readouterr()


# ── sla_breaches / channels_status / live_visitors / locked_accounts / lockdown ─

def test_sla_breaches_reports_breached_wildcard_policy():
    from server import console, database as db
    db.SLAPolicy.delete().execute()
    db.SLAPolicy.create(name="Default", department=None, priority=None, first_response_minutes=-5)
    c = _seed_conversation(status="open")
    rows = console.sla_breaches()
    assert any(r["conversation"].id == c.id and r["status"]["overall"] == "breached" for r in rows)
    db.SLAPolicy.delete().execute()


def test_sla_breaches_empty_without_policy():
    from server import console, database as db
    db.SLAPolicy.delete().execute()
    _seed_conversation(status="open")
    assert console.sla_breaches() == []


def test_render_sla_empty_and_populated():
    from server import console, database as db
    assert "no SLA breaches" in console.render_sla([])
    db.SLAPolicy.delete().execute()
    db.SLAPolicy.create(name="Default", first_response_minutes=-5)
    c = _seed_conversation(status="open")
    out = console.render_sla(console.sla_breaches())
    assert str(c.id) in out
    db.SLAPolicy.delete().execute()


def test_channels_status_lists_registered_adapters():
    from server import console
    rows = console.channels_status()
    keys = {r["key"] for r in rows}
    assert "telegram" in keys
    assert "discord" in keys
    for r in rows:
        assert "enabled" in r and "last_activity" in r and "loop_last_tick" in r


def test_channels_status_reflects_recent_conversation_activity():
    from server import console, database as db
    db.Conversation.delete().where(db.Conversation.channel == "telegram").execute()
    db.Conversation.create(
        visitor_id="v4_" + "d" * 32, visitor_name="TG User",
        channel="telegram", status="open",
    )
    rows = console.channels_status()
    tg = next(r for r in rows if r["key"] == "telegram")
    assert tg["last_activity"] is not None


def test_render_channels_marks_enabled_state():
    from server import console
    out = console.render_channels(console.channels_status())
    assert "telegram" in out


def test_live_visitors_unavailable_without_redis():
    from server import console
    data = console.live_visitors()
    assert data["available"] is False
    assert data["count"] == 0
    assert "needs Redis" in console.render_visitors(data)


def test_locked_accounts_unavailable_without_redis():
    from server import console
    data = console.locked_accounts()
    assert data["available"] is False
    assert data["rows"] == []
    assert "not configured" in console.render_locked(data)


def test_op_lockdown_on_then_off_roundtrip():
    from server import console, admin_lockdown, database as db
    try:
        msg_on = console.op_lockdown(True, "incident #1")
        assert "LOCKED" in msg_on
        assert admin_lockdown.is_locked() is True
        assert db.AuditLog.select().where(db.AuditLog.action == "admin_lockdown_on").count() == 1

        msg_again = console.op_lockdown(True)
        assert "already locked" in msg_again

        msg_off = console.op_lockdown(False)
        assert "unlocked" in msg_off
        assert admin_lockdown.is_locked() is False
        assert db.AuditLog.select().where(db.AuditLog.action == "admin_lockdown_off").count() == 1
    finally:
        admin_lockdown.set_lockdown(False)
        db.Setting.delete().where(db.Setting.key.startswith("admin_lockdown")).execute()


def test_op_lockdown_off_when_not_locked():
    from server import console, admin_lockdown, database as db
    admin_lockdown.set_lockdown(False)
    assert "not locked" in console.op_lockdown(False)
    db.Setting.delete().where(db.Setting.key.startswith("admin_lockdown")).execute()


def test_render_lockdown_status_reflects_state():
    from server import console, admin_lockdown, database as db
    try:
        assert "not locked" in console.render_lockdown_status()
        admin_lockdown.set_lockdown(True, reason="drill", by="console")
        out = console.render_lockdown_status()
        assert "LOCKED" in out
        assert "drill" in out
    finally:
        admin_lockdown.set_lockdown(False)
        db.Setting.delete().where(db.Setting.key.startswith("admin_lockdown")).execute()


def test_key_rotation_timestamp_roundtrip():
    from server import console, database as db
    db.Setting.delete().where(db.Setting.key == "key_rotation_last_at").execute()
    assert console.key_rotation_last_at() is None
    console.set_key_rotation_timestamp()
    ts = console.key_rotation_last_at()
    assert ts is not None
    db.Setting.delete().where(db.Setting.key == "key_rotation_last_at").execute()
