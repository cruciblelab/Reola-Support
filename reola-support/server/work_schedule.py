"""Reusable "is this agent on shift right now?" logic over WorkSchedule.

Extracted from routes/chat/rest.py's public /api/schedule/status check (the
only place that read WorkSchedule.schedule_json before this module existed)
so agent_routing.py's schedule-aware assignment can reuse the exact same
per-agent window computation instead of duplicating it.
"""
from __future__ import annotations
import json
from zoneinfo import ZoneInfo

from .database import WorkSchedule
from .clock import utcnow

_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _in_window(sched: WorkSchedule) -> bool:
    now_utc = utcnow().replace(tzinfo=ZoneInfo("UTC"))
    try:
        local_now = now_utc.astimezone(ZoneInfo(sched.timezone or "UTC"))
    except Exception:
        local_now = now_utc
    try:
        data = json.loads(sched.schedule_json or "{}")
    except Exception:
        return False
    day_data = data.get(_WEEKDAYS[local_now.weekday()], {})
    if not (day_data.get("active") and day_data.get("start") and day_data.get("end")):
        return False
    current_time = local_now.strftime("%H:%M")
    return day_data["start"] <= current_time <= day_data["end"]


def agent_on_shift(agent_id: int) -> bool:
    """True if agent_id has no configured schedule at all (schedules are
    opt-in — an agent who never set one up must not be penalized by routing
    that filters on shift status) OR the current time, converted into that
    schedule's own timezone, falls inside today's active window."""
    sched = WorkSchedule.get_or_none(WorkSchedule.agent_id == agent_id)
    if not sched:
        return True
    return _in_window(sched)


def any_agent_on_shift() -> bool:
    """Whether any configured schedule's window is active right now. False
    when no schedules exist at all, same as when none is currently active —
    callers distinguish "nobody scheduled" from "nobody online" themselves
    (see routes/chat/rest.py:schedule_status's fallback)."""
    return any(_in_window(s) for s in WorkSchedule.select())
