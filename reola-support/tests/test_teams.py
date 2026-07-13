"""Tests for server/teams.py: roster cache + invalidation, round-robin
auto-assignment (wraparound, online-only eligibility, missing-cursor
fallback), and the no-eligible-member case.
"""
import pytest

from server import database as db
from server import teams


def _clear_tables():
    db.Conversation.delete().execute()
    db.AgentSkill.delete().execute()
    db.Tag.delete().execute()
    db.TeamMember.delete().execute()
    db.Team.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    teams.invalidate()
    yield
    _clear_tables()
    teams.invalidate()


def _agent(username, active=True):
    return db.Agent.create(username=username, password_hash="x", is_active=active)


# ── roster cache ──────────────────────────────────────────────────────────────

def test_roster_returns_members_in_insertion_order():
    team = db.Team.create(name="Support")
    a1, a2, a3 = _agent("t1"), _agent("t2"), _agent("t3")
    db.TeamMember.create(team=team, agent=a3)
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    assert teams.roster(team.id) == [a3.id, a1.id, a2.id]


def test_roster_excludes_disabled_teams():
    team = db.Team.create(name="Disabled Team", is_enabled=False)
    a1 = _agent("t4")
    db.TeamMember.create(team=team, agent=a1)
    assert teams.roster(team.id) == []


def test_roster_unknown_team_returns_empty():
    assert teams.roster(999999) == []


def test_invalidate_picks_up_newly_added_member():
    team = db.Team.create(name="Sales")
    a1 = _agent("t5")
    db.TeamMember.create(team=team, agent=a1)
    assert teams.roster(team.id) == [a1.id]  # warms the cache

    a2 = _agent("t6")
    db.TeamMember.create(team=team, agent=a2)
    assert teams.roster(team.id) == [a1.id]  # stale cache, pre-invalidate

    teams.invalidate()
    assert teams.roster(team.id) == [a1.id, a2.id]


# ── auto_assign ───────────────────────────────────────────────────────────────

def test_auto_assign_no_members_returns_none():
    team = db.Team.create(name="Empty")
    assert teams.auto_assign(team.id) is None


def test_auto_assign_unknown_team_returns_none():
    assert teams.auto_assign(999999) is None


def test_auto_assign_picks_first_online_member_when_no_cursor(monkeypatch):
    team = db.Team.create(name="RR1")
    a1, a2 = _agent("rr1a"), _agent("rr1b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])

    chosen = teams.auto_assign(team.id)
    assert chosen.id == a1.id
    assert db.Team.get(db.Team.id == team.id).last_assigned_agent_id == a1.id


def test_auto_assign_advances_cursor_round_robin(monkeypatch):
    team = db.Team.create(name="RR2")
    a1, a2, a3 = _agent("rr2a"), _agent("rr2b"), _agent("rr2c")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    db.TeamMember.create(team=team, agent=a3)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id, a3.id])

    first = teams.auto_assign(team.id)
    second = teams.auto_assign(team.id)
    third = teams.auto_assign(team.id)
    assert [first.id, second.id, third.id] == [a1.id, a2.id, a3.id]


def test_auto_assign_wraps_around_after_last_member(monkeypatch):
    team = db.Team.create(name="RR3")
    a1, a2 = _agent("rr3a"), _agent("rr3b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])

    teams.auto_assign(team.id)  # -> a1
    teams.auto_assign(team.id)  # -> a2
    wrapped = teams.auto_assign(team.id)  # should wrap back to a1
    assert wrapped.id == a1.id


def test_auto_assign_skips_offline_members(monkeypatch):
    team = db.Team.create(name="RR4")
    a1, a2 = _agent("rr4a"), _agent("rr4b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a2.id])  # a1 offline

    chosen = teams.auto_assign(team.id)
    assert chosen.id == a2.id


def test_auto_assign_skips_inactive_members(monkeypatch):
    team = db.Team.create(name="RR5")
    a1 = _agent("rr5a", active=False)
    a2 = _agent("rr5b", active=True)
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])

    chosen = teams.auto_assign(team.id)
    assert chosen.id == a2.id


def test_auto_assign_returns_none_when_nobody_online(monkeypatch):
    team = db.Team.create(name="RR6")
    a1 = _agent("rr6a")
    db.TeamMember.create(team=team, agent=a1)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [])
    assert teams.auto_assign(team.id) is None


def test_auto_assign_falls_back_to_start_when_cursor_left_the_roster(monkeypatch):
    team = db.Team.create(name="RR7")
    a1, a2 = _agent("rr7a"), _agent("rr7b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])

    # Simulate a stale cursor pointing at an agent no longer on the roster.
    stale = _agent("rr7_removed")
    team.last_assigned_agent = stale
    team.save()

    chosen = teams.auto_assign(team.id)
    assert chosen.id == a1.id


# ── auto_assign: advanced routing (strategy + required_skill_ids) ─────────────

def test_auto_assign_least_loaded_prefers_fewer_open_conversations(monkeypatch):
    team = db.Team.create(name="LL1")
    a1, a2 = _agent("ll1a"), _agent("ll1b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    db.Conversation.create(visitor_id="llv1", status="open", assigned_to=a1)
    db.Conversation.create(visitor_id="llv2", status="open", assigned_to=a1)

    chosen = teams.auto_assign(team.id, strategy="least_loaded")
    assert chosen.id == a2.id


def test_auto_assign_least_loaded_ignores_round_robin_cursor(monkeypatch):
    team = db.Team.create(name="LL2")
    a1, a2 = _agent("ll2a"), _agent("ll2b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    team.last_assigned_agent = a1  # would push round-robin to a2 next
    team.save()
    db.Conversation.create(visitor_id="llv3", status="open", assigned_to=a2)

    # a2 is more loaded than a1 despite the round-robin cursor pointing past a1.
    chosen = teams.auto_assign(team.id, strategy="least_loaded")
    assert chosen.id == a1.id


def test_auto_assign_required_skill_ids_filters_roster(monkeypatch):
    team = db.Team.create(name="SK1")
    a1, a2 = _agent("sk1a"), _agent("sk1b")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    tag = db.Tag.create(name="german")
    from server import agent_routing
    agent_routing.set_agent_skills(a2.id, [tag.id])

    chosen = teams.auto_assign(team.id, required_skill_ids=[tag.id])
    assert chosen.id == a2.id


def test_auto_assign_required_skill_ids_returns_none_if_nobody_qualifies(monkeypatch):
    team = db.Team.create(name="SK2")
    a1 = _agent("sk2a")
    db.TeamMember.create(team=team, agent=a1)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id])
    tag = db.Tag.create(name="french")

    assert teams.auto_assign(team.id, required_skill_ids=[tag.id]) is None
