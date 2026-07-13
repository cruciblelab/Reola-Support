"""Emergency full lockdown of the web admin panel.

An operator-triggered kill switch, distinct from the existing per-agent
login lockout (auth.py): that reacts to bad logins, this is a deliberate
"nobody gets into /api/admin/* — not even to log in — until someone with
server/terminal access lifts it" lever, meant to be thrown from the
terminal control panel the moment a compromise is suspected, while the
incident is investigated from there instead.

Backed by the Setting table (same store console.py/heartbeat.py already
use) so the flag is visible to both the running server process and the
separate console process instantly, no cache/TTL involved — a lockdown
must take effect on the very next request.
"""
from __future__ import annotations
from .database import Setting
from .clock import utcnow

_ON_KEY = "admin_lockdown"
_AT_KEY = "admin_lockdown_at"
_REASON_KEY = "admin_lockdown_reason"
_BY_KEY = "admin_lockdown_by"


def is_locked() -> bool:
    row = Setting.get_or_none(Setting.key == _ON_KEY)
    return bool(row and row.value == "1")


def set_lockdown(on: bool, reason: str = "", by: str = "console") -> None:
    now = utcnow()
    if on:
        pairs = {
            _ON_KEY: "1",
            _AT_KEY: now.isoformat(),
            _REASON_KEY: (reason or "")[:256],
            _BY_KEY: (by or "console")[:64],
        }
    else:
        pairs = {_ON_KEY: ""}
    for key, value in pairs.items():
        (Setting.insert(key=key, value=value, updated_at=now)
         .on_conflict(conflict_target=[Setting.key], update={Setting.value: value, Setting.updated_at: now})
         .execute())


def status() -> dict:
    row = Setting.get_or_none(Setting.key == _ON_KEY)
    locked = bool(row and row.value == "1")
    if not locked:
        return {"locked": False}
    at = Setting.get_or_none(Setting.key == _AT_KEY)
    reason = Setting.get_or_none(Setting.key == _REASON_KEY)
    by = Setting.get_or_none(Setting.key == _BY_KEY)
    return {
        "locked": True,
        "since": at.value if at else None,
        "reason": reason.value if reason else "",
        "by": by.value if by else "",
    }
