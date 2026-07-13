"""Tests for server/agent_routing.py: the shared eligibility filter (active +
online + on-shift + required skills) and selection strategies
(least-loaded) used by both teams.auto_assign and automation_actions.py's
assign_by_skill action.
"""
import pytest

from server import database as db
from server import agent_routing as ar


def _clear_tables():
    db.Conversation.delete().execute()
    db.AgentSkill.delete().execute()
    db.WorkSchedule.delete().execute()
    db.Tag.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


def _agent(username, active=True):
    return db.Agent.create(username=username, password_hash="x", is_active=active)


def _tag(name):
    return db.Tag.create(name=name)


# ── skills ────────────────────────────────────────────────────────────────────

def test_set_agent_skills_roundtrips():
    agent = _agent("skilled1")
    t1, t2 = _tag("billing"), _tag("technical")
    ar.set_agent_skills(agent.id, [t1.id, t2.id])
    assert ar.agent_skill_ids(agent.id) == {t1.id, t2.id}


def test_set_agent_skills_full_overwrite_not_merge():
    agent = _agent("skilled2")
    t1, t2 = _tag("billing"), _tag("technical")
    ar.set_agent_skills(agent.id, [t1.id])
    ar.set_agent_skills(agent.id, [t2.id])
    assert ar.agent_skill_ids(agent.id) == {t2.id}


def test_agent_with_no_skills_returns_empty_set():
    agent = _agent("unskilled")
    assert ar.agent_skill_ids(agent.id) == set()


# ── eligible_agents ───────────────────────────────────────────────────────────

def test_eligible_agents_excludes_offline(monkeypatch):
    a1, a2 = _agent("elig1"), _agent("elig2")
    monkeypatch.setattr(ar.manager, "online_agents", lambda: [a1.id])
    eligible = ar.eligible_agents([a1.id, a2.id])
    assert {a.id for a in eligible} == {a1.id}


def test_eligible_agents_excludes_inactive(monkeypatch):
    a1 = _agent("elig3", active=False)
    a2 = _agent("elig4", active=True)
    monkeypatch.setattr(ar.manager, "online_agents", lambda: [a1.id, a2.id])
    eligible = ar.eligible_agents([a1.id, a2.id])
    assert {a.id for a in eligible} == {a2.id}


def test_eligible_agents_filters_by_required_skills(monkeypatch):
    a1, a2 = _agent("elig5"), _agent("elig6")
    t = _tag("spanish")
    ar.set_agent_skills(a1.id, [t.id])
    monkeypatch.setattr(ar.manager, "online_agents", lambda: [a1.id, a2.id])
    eligible = ar.eligible_agents([a1.id, a2.id], required_skill_ids=[t.id])
    assert {a.id for a in eligible} == {a1.id}


def test_eligible_agents_requires_all_skills_not_any(monkeypatch):
    a1 = _agent("elig7")
    t1, t2 = _tag("spanish"), _tag("vip")
    ar.set_agent_skills(a1.id, [t1.id])  # only has one of the two required
    monkeypatch.setattr(ar.manager, "online_agents", lambda: [a1.id])
    eligible = ar.eligible_agents([a1.id], required_skill_ids=[t1.id, t2.id])
    assert eligible == []


def test_eligible_agents_excludes_off_shift(monkeypatch):
    import json
    from datetime import timedelta
    from server.clock import utcnow
    a1, a2 = _agent("elig8"), _agent("elig9")
    now = utcnow()
    weekdays = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    day = weekdays[now.weekday()]
    ended = (now - timedelta(hours=2)).strftime("%H:%M")
    also_past = (now - timedelta(hours=1)).strftime("%H:%M")
    db.WorkSchedule.create(agent=a1, timezone="UTC",
                            schedule_json=json.dumps({day: {"active": True, "start": ended, "end": also_past}}))
    monkeypatch.setattr(ar.manager, "online_agents", lambda: [a1.id, a2.id])
    eligible = ar.eligible_agents([a1.id, a2.id])
    # a1's shift already ended; a2 has no schedule at all (always eligible).
    assert {a.id for a in eligible} == {a2.id}


def test_eligible_agents_empty_candidate_list_returns_empty():
    assert ar.eligible_agents([]) == []


# ── pick_least_loaded ─────────────────────────────────────────────────────────

def test_pick_least_loaded_prefers_fewest_open_conversations():
    a1, a2 = _agent("load1"), _agent("load2")
    db.Conversation.create(visitor_id="v1", status="open", assigned_to=a1)
    db.Conversation.create(visitor_id="v2", status="open", assigned_to=a1)
    db.Conversation.create(visitor_id="v3", status="open", assigned_to=a2)
    chosen = ar.pick_least_loaded([a1, a2])
    assert chosen.id == a2.id


def test_pick_least_loaded_ignores_closed_conversations():
    a1, a2 = _agent("load3"), _agent("load4")
    db.Conversation.create(visitor_id="v4", status="closed", assigned_to=a1)
    db.Conversation.create(visitor_id="v5", status="closed", assigned_to=a1)
    db.Conversation.create(visitor_id="v6", status="open", assigned_to=a2)
    chosen = ar.pick_least_loaded([a1, a2])
    assert chosen.id == a1.id  # a1 has zero OPEN conversations despite 2 closed ones


def test_pick_least_loaded_ties_break_by_agent_id():
    a1, a2 = _agent("load5"), _agent("load6")
    chosen = ar.pick_least_loaded([a2, a1])  # deliberately passed out of id order
    assert chosen.id == min(a1.id, a2.id)


def test_pick_least_loaded_empty_list_returns_none():
    assert ar.pick_least_loaded([]) is None
