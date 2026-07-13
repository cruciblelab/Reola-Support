"""Tests for server/work_schedule.py: per-agent "on shift right now?"
resolution, extracted from routes/chat/rest.py's public availability check
so agent_routing.py's schedule-aware assignment can reuse the exact same
window computation.
"""
from datetime import timedelta

import pytest

from server import database as db
from server import work_schedule as ws
from server.clock import utcnow


def _clear_tables():
    db.WorkSchedule.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


def _agent(username="wsagent"):
    return db.Agent.create(username=username, password_hash="x")


_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def test_agent_with_no_schedule_is_always_on_shift():
    agent = _agent()
    assert ws.agent_on_shift(agent.id) is True


def test_agent_on_shift_within_todays_active_window():
    agent = _agent("ws2")
    now = utcnow()
    day = _WEEKDAYS[now.weekday()]
    start = (now - timedelta(hours=1)).strftime("%H:%M")
    end = (now + timedelta(hours=1)).strftime("%H:%M")
    import json
    db.WorkSchedule.create(agent=agent, timezone="UTC",
                            schedule_json=json.dumps({day: {"active": True, "start": start, "end": end}}))
    assert ws.agent_on_shift(agent.id) is True


def test_agent_off_shift_outside_todays_window():
    agent = _agent("ws3")
    now = utcnow()
    day = _WEEKDAYS[now.weekday()]
    # A window that already ended two hours ago.
    start = (now - timedelta(hours=4)).strftime("%H:%M")
    end = (now - timedelta(hours=2)).strftime("%H:%M")
    import json
    db.WorkSchedule.create(agent=agent, timezone="UTC",
                            schedule_json=json.dumps({day: {"active": True, "start": start, "end": end}}))
    assert ws.agent_on_shift(agent.id) is False


def test_agent_off_shift_when_day_marked_inactive():
    agent = _agent("ws4")
    now = utcnow()
    day = _WEEKDAYS[now.weekday()]
    import json
    db.WorkSchedule.create(agent=agent, timezone="UTC",
                            schedule_json=json.dumps({day: {"active": False, "start": "00:00", "end": "23:59"}}))
    assert ws.agent_on_shift(agent.id) is False


def test_any_agent_on_shift_true_when_one_matches():
    a1 = _agent("ws5a")
    a2 = _agent("ws5b")
    now = utcnow()
    day = _WEEKDAYS[now.weekday()]
    import json
    db.WorkSchedule.create(agent=a1, timezone="UTC",
                            schedule_json=json.dumps({day: {"active": False}}))
    db.WorkSchedule.create(agent=a2, timezone="UTC",
                            schedule_json=json.dumps({day: {"active": True, "start": "00:00", "end": "23:59"}}))
    assert ws.any_agent_on_shift() is True


def test_any_agent_on_shift_false_with_no_schedules_at_all():
    assert ws.any_agent_on_shift() is False
