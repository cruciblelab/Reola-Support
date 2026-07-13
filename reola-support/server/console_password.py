"""Password gate for the terminal control panel (server/console_tui.py).

The panel can ban IPs, close conversations, and — since admin_lockdown.py —
lock the entire web admin panel, so it deserves its own credential rather
than trusting "has a shell on this box" as sufficient by itself. This is
deliberately a soft, defense-in-depth boundary, not a hard one: anyone with
shell access to the server can already read this hash (or the SQLite file
it lives in) directly. What it *does* buy is the same thing a sudo password
buys on a box you already have a shell on — it stops a casual/accidental
invocation, and it's one more thing an attacker has to actively defeat
rather than getting for free the moment they land a shell.

Reuses the exact bcrypt hashing auth.py already uses for agent passwords —
this isn't a second password scheme, just a second Setting-table row.
"""
from __future__ import annotations
from .database import Setting
from .auth import hash_password, verify_password

_HASH_KEY = "console_control_password_hash"


def is_set() -> bool:
    row = Setting.get_or_none(Setting.key == _HASH_KEY)
    return bool(row and row.value)


def set_password(plain: str) -> None:
    value = hash_password(plain)
    (Setting.insert(key=_HASH_KEY, value=value)
     .on_conflict(conflict_target=[Setting.key], update={Setting.value: value})
     .execute())


def check_password(plain: str) -> bool:
    row = Setting.get_or_none(Setting.key == _HASH_KEY)
    if not row or not row.value:
        return False
    return verify_password(plain, row.value)
