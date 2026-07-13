"""
Cache for the Department table.

Departments are looked up constantly — once per conversation in every
summary/full serialization, once per agent-authored message for sender
metadata, once per SLA match — but the table is tiny and only changes through
the handful of CRUD endpoints in routes/admin/departments_manage.py, which
call invalidate() after every write. See ref_cache.py for the underlying
TTL + Redis-version-stamp mechanics.
"""
from __future__ import annotations
from typing import Dict, Optional

from .ref_cache import RefCache


def _fetch() -> Dict[int, "Department"]:
    from .database import Department
    return {d.id: d for d in Department.select()}


_cache: RefCache = RefCache("departments", _fetch)


def get_all() -> Dict[int, "Department"]:
    """{id: Department} for every department, cached."""
    return _cache.get()


def get(dept_id) -> Optional["Department"]:
    if not dept_id:
        return None
    return get_all().get(dept_id)


def invalidate() -> None:
    _cache.invalidate()
