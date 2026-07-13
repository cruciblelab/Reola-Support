"""
Tests for audit-log tamper-evidence (server/audit_chain.py): the SHA-256
hash chain stamped onto every AuditLog row, and verify()'s ability to detect
edits, deletions, and reordering while leaving legacy rows alone.
"""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    db.AuditLog.delete().execute()  # start each test from a clean genesis
    yield
    from server import database as db
    db.AuditLog.delete().execute()


def _add(action, details=""):
    from server import database as db
    return db.AuditLog.create(agent_name="tester", action=action, details=details)


def test_new_rows_get_chained_hashes():
    from server import database as db, audit_chain
    a = _add("one")
    b = _add("two")
    assert a.prev_hash == audit_chain.GENESIS
    assert a.entry_hash and len(a.entry_hash) == 64
    # Second row chains onto the first.
    assert b.prev_hash == a.entry_hash
    assert b.entry_hash != a.entry_hash


def test_verify_clean_chain():
    from server import audit_chain
    _add("one"); _add("two"); _add("three")
    r = audit_chain.verify()
    assert r == {"ok": True, "checked": 3, "legacy": 0, "broken": []}


def test_verify_detects_edited_row():
    from server import database as db, audit_chain
    _add("one"); target = _add("two"); _add("three")
    # Tamper with the stored content directly, bypassing save().
    db.database.execute_sql("UPDATE audit_logs SET details=? WHERE id=?", ("hacked", target.id))
    r = audit_chain.verify()
    assert r["ok"] is False
    assert target.id in r["broken"]


def test_verify_detects_deleted_row():
    from server import database as db, audit_chain
    head = _add("one"); mid = _add("two"); _add("three")
    db.database.execute_sql("DELETE FROM audit_logs WHERE id=?", (head.id,))
    r = audit_chain.verify()
    assert r["ok"] is False
    # The row after the deleted one no longer links back to GENESIS.
    assert mid.id in r["broken"]


def test_legacy_rows_counted_not_flagged():
    from server import database as db, audit_chain
    from server.clock import utcnow
    # A pre-feature row: empty hashes, inserted raw.
    db.database.execute_sql(
        "INSERT INTO audit_logs (agent_name, action, target_type, target_id, details, created_at, prev_hash, entry_hash) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("old", "legacy", "", None, "before hashing", utcnow().isoformat(), "", ""),
    )
    _add("new_one"); _add("new_two")
    r = audit_chain.verify()
    assert r["ok"] is True
    assert r["legacy"] == 1
    assert r["checked"] == 2


def test_save_does_not_rewrite_hash_on_update():
    from server import database as db
    row = _add("one")
    original = row.entry_hash
    row.details = "amended"
    row.save()  # update, not insert — must keep the original chain link
    refetched = db.AuditLog.get(db.AuditLog.id == row.id)
    assert refetched.entry_hash == original
