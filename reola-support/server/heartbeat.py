"""Liveness tracking for background_tasks.py's loops.

Each loop calls record(name) once per iteration (regardless of whether that
iteration actually did work — a loop that's legitimately idle because a
feature is disabled is still alive and cycling, which is exactly the signal
this is for: "is the asyncio task still running", not "did it do anything").
A separate process (server/console.py, server/console_tui.py) has no way to
inspect another process's asyncio tasks directly, so this persists the last-
seen timestamp to the same Setting table everything else already uses,
making it cheaply readable cross-process. Same reasoning as seclog.py's
file-based security log: whatever the operator-facing tools read has to
survive being in a different process than the server.
"""
from __future__ import annotations
from .database import Setting
from .clock import utcnow

_PREFIX = "heartbeat:"


def record(name: str) -> None:
    key = _PREFIX + name
    now = utcnow()
    (Setting.insert(key=key, value="ok", updated_at=now)
     .on_conflict(conflict_target=[Setting.key], update={Setting.value: "ok", Setting.updated_at: now})
     .execute())


def all_heartbeats() -> dict[str, "object"]:
    """{loop_name: last_seen_datetime} for every loop that has ever recorded
    one. A name absent from this dict means the loop has never ticked since
    this table was last cleared — e.g. a fresh install, or a loop added after
    heartbeat tracking existed for the older ones."""
    rows = Setting.select().where(Setting.key.startswith(_PREFIX))
    return {r.key[len(_PREFIX):]: r.updated_at for r in rows}
