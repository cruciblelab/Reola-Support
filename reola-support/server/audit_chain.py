"""
Tamper-evidence for the audit log (server/database.py: AuditLog).

Every audit row is chained to the one before it with a SHA-256 link:

    prev_hash  = previous row's entry_hash   (genesis = 64 zeros)
    entry_hash = SHA-256(prev_hash + "|" + canonical(this row))

Because each link folds in the previous hash, editing or deleting any past
row changes every entry_hash from that point on — so verify() can prove the
log hasn't been altered since it was written, and pinpoint where it was.

The hashes are stamped in AuditLog.save() (see database.py) so EVERY creation
path is covered, not just the _audit() helper. Rows written before this
feature existed keep empty hashes and are surfaced as "legacy", never as
tampered.

Note: hashing happens at insert time against the then-latest row. SQLite
serialises writes so the chain is always linear there. On Postgres under
truly concurrent audit writes two rows could briefly share a prev_hash;
that's an availability/ordering edge case, not a way to forge history.
"""
from __future__ import annotations
import hashlib

GENESIS = "0" * 64


def _iso(value) -> str:
    """Stable string form of created_at for hashing, regardless of whether the
    ORM hands back a datetime (fresh insert) or a string (row read back)."""
    if value is None:
        return ""
    iso = getattr(value, "isoformat", None)
    return iso() if callable(iso) else str(value)


def canonical(row) -> str:
    """Order-fixed serialisation of the immutable content of an audit row."""
    return "|".join([
        str(row.agent_name or ""),
        str(row.action or ""),
        str(row.target_type or ""),
        "" if row.target_id is None else str(row.target_id),
        str(row.details or ""),
        _iso(row.created_at),
    ])


def link(prev_hash: str, row) -> str:
    payload = f"{prev_hash}|{canonical(row)}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def latest_hash() -> str:
    """entry_hash of the most recent audit row, or GENESIS if there is none
    (or the latest row is a legacy/unhashed one)."""
    from .database import AuditLog
    last = AuditLog.select().order_by(AuditLog.id.desc()).first()
    if last and last.entry_hash:
        return last.entry_hash
    return GENESIS


def assign_hashes(row) -> None:
    """Populate prev_hash/entry_hash on a not-yet-inserted AuditLog row."""
    prev = latest_hash()
    row.prev_hash = prev
    row.entry_hash = link(prev, row)


def verify() -> dict:
    """Recompute the chain over all audit rows in id order.

    Returns {"ok": bool, "checked": int, "legacy": int, "broken": [ids]}.
    `legacy` counts pre-feature rows with empty hashes (skipped, not faults);
    `broken` lists rows whose stored linkage or content hash doesn't recompute
    — i.e. rows that were edited, deleted around, or inserted out of band.
    """
    from .database import AuditLog
    prev = GENESIS
    checked = 0
    legacy = 0
    broken: list[int] = []
    for row in AuditLog.select().order_by(AuditLog.id):
        if not row.entry_hash:
            legacy += 1
            continue
        checked += 1
        expected = link(row.prev_hash, row)
        if row.prev_hash != prev or row.entry_hash != expected:
            broken.append(row.id)
        # Advance using the stored hash so a single tampered row is pinpointed
        # rather than cascading a "broken" flag onto every row after it.
        prev = row.entry_hash
    return {"ok": not broken, "checked": checked, "legacy": legacy, "broken": broken}
