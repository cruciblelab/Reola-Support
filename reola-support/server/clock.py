"""
Single source of "now" for the app.

datetime.utcnow() is deprecated (and scheduled for removal), but its naive
(tzinfo=None) return value is what the rest of the code and the DB expect:
columns store naive datetimes, and naive-vs-aware comparisons raise TypeError.
So utcnow() here returns an explicit-UTC *naive* datetime — a true drop-in for
the old call, without the deprecation warning and without changing semantics.
"""
from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
