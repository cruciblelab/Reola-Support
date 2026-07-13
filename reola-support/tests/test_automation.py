"""Tests for the AutomationRule engine: the pure condition evaluator
(server/automation_engine.py) over every leaf type and AND/OR composition,
and the side-effecting action executor (server/automation_actions.py) over
every action type — including the highest-risk regression: a matched
auto_reply action must never fire when a BotRule (or AI auto-reply) already
replied in the same request (reply_already_sent=True).
"""
import asyncio
from datetime import datetime

import pytest

from server import database as db
from server import automation_engine as engine
from server import automation_actions as actions
from server import teams


def _clear_tables():
    db.ConversationTag.delete().execute()
    db.Conversation.delete().execute()
    db.AutomationRule.delete().execute()
    db.WebhookConfig.delete().execute()
    db.Tag.delete().execute()
    db.TeamMember.delete().execute()
    db.Team.delete().execute()
    db.Department.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    engine.invalidate()
    teams.invalidate()
    yield
    _clear_tables()
    engine.invalidate()
    teams.invalidate()


def _ctx(**over):
    base = {
        "now": datetime(2026, 6, 24, 10, 0, 0),  # a Wednesday
        "department_id": None,
        "priority": "normal",
        "channel": "website",
        "is_new_conversation": False,
        "message_text": "",
    }
    base.update(over)
    return base


# ── leaf conditions (via test_conditions, the pure evaluator) ───────────────

def test_message_contains_matches_substring_case_insensitively():
    cond = {"type": "message_contains", "value": "Refund"}
    assert engine.test_conditions(cond, _ctx(message_text="I need a REFUND please")) is True
    assert engine.test_conditions(cond, _ctx(message_text="hello")) is False


def test_message_contains_blank_value_never_matches():
    cond = {"type": "message_contains", "value": ""}
    assert engine.test_conditions(cond, _ctx(message_text="anything")) is False


def test_department_equals():
    cond = {"type": "department_equals", "value": 3}
    assert engine.test_conditions(cond, _ctx(department_id=3)) is True
    assert engine.test_conditions(cond, _ctx(department_id=4)) is False
    assert engine.test_conditions(cond, _ctx(department_id=None)) is False


def test_priority_equals():
    cond = {"type": "priority_equals", "value": "high"}
    assert engine.test_conditions(cond, _ctx(priority="high")) is True
    assert engine.test_conditions(cond, _ctx(priority="low")) is False


def test_channel_equals():
    cond = {"type": "channel_equals", "value": "telegram"}
    assert engine.test_conditions(cond, _ctx(channel="telegram")) is True
    assert engine.test_conditions(cond, _ctx(channel="website")) is False


def test_is_new_conversation():
    cond = {"type": "is_new_conversation", "value": True}
    assert engine.test_conditions(cond, _ctx(is_new_conversation=True)) is True
    assert engine.test_conditions(cond, _ctx(is_new_conversation=False)) is False

    cond_false = {"type": "is_new_conversation", "value": False}
    assert engine.test_conditions(cond_false, _ctx(is_new_conversation=False)) is True


def test_time_of_day_between_simple_window():
    cond = {"type": "time_of_day_between", "start": "09:00", "end": "17:00"}
    assert engine.test_conditions(cond, _ctx(now=datetime(2026, 6, 24, 12, 0))) is True
    assert engine.test_conditions(cond, _ctx(now=datetime(2026, 6, 24, 20, 0))) is False


def test_time_of_day_between_wraps_past_midnight():
    cond = {"type": "time_of_day_between", "start": "22:00", "end": "06:00"}
    assert engine.test_conditions(cond, _ctx(now=datetime(2026, 6, 24, 23, 30))) is True
    assert engine.test_conditions(cond, _ctx(now=datetime(2026, 6, 24, 2, 0))) is True
    assert engine.test_conditions(cond, _ctx(now=datetime(2026, 6, 24, 12, 0))) is False


def test_time_of_day_between_missing_now_is_false():
    cond = {"type": "time_of_day_between", "start": "00:00", "end": "23:59"}
    assert engine.test_conditions(cond, _ctx(now=None)) is False


def test_day_of_week_in():
    # 2026-06-24 is a Wednesday -> weekday() == 2
    cond = {"type": "day_of_week_in", "value": [2, 3]}
    assert engine.test_conditions(cond, _ctx(now=datetime(2026, 6, 24))) is True
    cond_excl = {"type": "day_of_week_in", "value": [5, 6]}
    assert engine.test_conditions(cond_excl, _ctx(now=datetime(2026, 6, 24))) is False


def test_unknown_leaf_type_never_matches():
    assert engine.test_conditions({"type": "made_up_condition", "value": 1}, _ctx()) is False


def test_time_since_last_message_minutes_operators():
    base = _ctx(minutes_since_last_message=30)
    assert engine.test_conditions({"type": "time_since_last_message_minutes", "op": ">=", "value": 30}, base) is True
    assert engine.test_conditions({"type": "time_since_last_message_minutes", "op": ">", "value": 30}, base) is False
    assert engine.test_conditions({"type": "time_since_last_message_minutes", "op": "<=", "value": 30}, base) is True
    assert engine.test_conditions({"type": "time_since_last_message_minutes", "op": "<", "value": 30}, base) is False
    assert engine.test_conditions({"type": "time_since_last_message_minutes", "op": "==", "value": 30}, base) is True
    assert engine.test_conditions({"type": "time_since_last_message_minutes", "op": "==", "value": 31}, base) is False


def test_time_since_last_message_minutes_defaults_to_gte_when_op_omitted():
    cond = {"type": "time_since_last_message_minutes", "value": 10}
    assert engine.test_conditions(cond, _ctx(minutes_since_last_message=15)) is True
    assert engine.test_conditions(cond, _ctx(minutes_since_last_message=5)) is False


def test_time_since_last_message_minutes_missing_values_are_false():
    cond = {"type": "time_since_last_message_minutes", "op": ">=", "value": 30}
    assert engine.test_conditions(cond, _ctx(minutes_since_last_message=None)) is False
    cond_no_threshold = {"type": "time_since_last_message_minutes", "op": ">="}
    assert engine.test_conditions(cond_no_threshold, _ctx(minutes_since_last_message=30)) is False


def test_time_since_last_message_minutes_unknown_op_is_false():
    cond = {"type": "time_since_last_message_minutes", "op": "weird", "value": 10}
    assert engine.test_conditions(cond, _ctx(minutes_since_last_message=10)) is False


# ── AND/OR composition ───────────────────────────────────────────────────────

def test_empty_condition_tree_always_matches():
    assert engine.test_conditions({"op": "and", "rules": []}, _ctx()) is True
    assert engine.test_conditions({}, _ctx()) is True


def test_and_requires_every_leaf_to_match():
    tree = {"op": "and", "rules": [
        {"type": "priority_equals", "value": "high"},
        {"type": "channel_equals", "value": "website"},
    ]}
    assert engine.test_conditions(tree, _ctx(priority="high", channel="website")) is True
    assert engine.test_conditions(tree, _ctx(priority="low", channel="website")) is False


def test_or_requires_any_leaf_to_match():
    tree = {"op": "or", "rules": [
        {"type": "priority_equals", "value": "high"},
        {"type": "channel_equals", "value": "telegram"},
    ]}
    assert engine.test_conditions(tree, _ctx(priority="low", channel="telegram")) is True
    assert engine.test_conditions(tree, _ctx(priority="low", channel="website")) is False


def test_nested_groups():
    tree = {"op": "and", "rules": [
        {"type": "channel_equals", "value": "website"},
        {"op": "or", "rules": [
            {"type": "priority_equals", "value": "high"},
            {"type": "department_equals", "value": 5},
        ]},
    ]}
    assert engine.test_conditions(tree, _ctx(channel="website", priority="low", department_id=5)) is True
    assert engine.test_conditions(tree, _ctx(channel="website", priority="low", department_id=1)) is False
    assert engine.test_conditions(tree, _ctx(channel="telegram", priority="high")) is False


# ── evaluate(): caching, ordering, stop_on_match ──────────────────────────────

def test_evaluate_returns_only_enabled_rules_for_matching_trigger():
    db.AutomationRule.create(name="R1", trigger="new_message", is_enabled=True,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    db.AutomationRule.create(name="R2-disabled", trigger="new_message", is_enabled=False,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    db.AutomationRule.create(name="R3-other-trigger", trigger="new_conversation", is_enabled=True,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    engine.invalidate()
    matched = engine.evaluate("new_message", _ctx())
    assert [m["name"] for m in matched] == ["R1"]


def test_has_rules_for_trigger():
    assert engine.has_rules_for_trigger("time_based") is False
    db.AutomationRule.create(name="TimeRule", trigger="time_based", is_enabled=True,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    engine.invalidate()
    assert engine.has_rules_for_trigger("time_based") is True
    assert engine.has_rules_for_trigger("new_message") is False


def test_evaluate_orders_by_priority_descending_then_id():
    db.AutomationRule.create(name="Low", trigger="new_message", priority=0,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    db.AutomationRule.create(name="High", trigger="new_message", priority=10,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    engine.invalidate()
    matched = engine.evaluate("new_message", _ctx())
    assert [m["name"] for m in matched] == ["High", "Low"]


def test_evaluate_stop_on_match_halts_lower_priority_rules():
    db.AutomationRule.create(name="First", trigger="new_message", priority=10, stop_on_match=True,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    db.AutomationRule.create(name="Second", trigger="new_message", priority=0,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    engine.invalidate()
    matched = engine.evaluate("new_message", _ctx())
    assert [m["name"] for m in matched] == ["First"]


def test_evaluate_skips_unmatched_rules_but_continues_to_next():
    db.AutomationRule.create(name="NoMatch", trigger="new_message", priority=10,
                              conditions_json='{"op":"and","rules":[{"type":"priority_equals","value":"high"}]}',
                              actions_json="[]")
    db.AutomationRule.create(name="Matches", trigger="new_message", priority=0,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    engine.invalidate()
    matched = engine.evaluate("new_message", _ctx(priority="low"))
    assert [m["name"] for m in matched] == ["Matches"]


def test_invalidate_picks_up_newly_created_rule():
    matched_before = engine.evaluate("new_message", _ctx())
    assert matched_before == []
    db.AutomationRule.create(name="New", trigger="new_message",
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    engine.invalidate()
    matched_after = engine.evaluate("new_message", _ctx())
    assert [m["name"] for m in matched_after] == ["New"]


def test_corrupt_json_falls_back_to_empty_tree_and_actions():
    db.AutomationRule.create(name="Corrupt", trigger="new_message",
                              conditions_json="not json", actions_json="not json either")
    engine.invalidate()
    matched = engine.evaluate("new_message", _ctx())
    assert matched == [{"id": matched[0]["id"], "name": "Corrupt", "actions": []}]


# ── run_actions(): every action type ─────────────────────────────────────────

def _rule(actions_list, rule_id=1, name="Rule"):
    return {"id": rule_id, "name": name, "actions": actions_list}


def test_run_actions_auto_reply_fires_when_nothing_already_replied():
    conv = db.Conversation.create(visitor_id="v_auto1", status="open")
    matched = [_rule([{"type": "auto_reply", "text": "We'll be right with you"}])]
    reply = asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    assert reply == {"text": "We'll be right with you", "rule_id": 1, "rule_name": "Rule"}


def test_run_actions_auto_reply_suppressed_when_already_replied():
    """Regression guard: BotRule (or AI auto-reply) already answering in the
    same request must mean automation's own auto_reply never double-sends."""
    conv = db.Conversation.create(visitor_id="v_auto2", status="open")
    matched = [_rule([{"type": "auto_reply", "text": "Should not be sent"}])]
    reply = asyncio.run(actions.run_actions(conv, matched, reply_already_sent=True))
    assert reply is None


def test_run_actions_auto_reply_blank_text_produces_no_reply():
    conv = db.Conversation.create(visitor_id="v_auto3", status="open")
    matched = [_rule([{"type": "auto_reply", "text": "   "}])]
    reply = asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    assert reply is None


def test_run_actions_assign_agent():
    conv = db.Conversation.create(visitor_id="v_auto4", status="open")
    agent = db.Agent.create(username="auto_agent1", password_hash="x")
    matched = [_rule([{"type": "assign_agent", "agent_id": agent.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id == agent.id
    assert fresh.status == "assigned"


def test_run_actions_assign_team_routes_to_online_member(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto5", status="open")
    team = db.Team.create(name="AutoTeam")
    agent = db.Agent.create(username="auto_agent2", password_hash="x")
    db.TeamMember.create(team=team, agent=agent)
    teams.invalidate()
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [agent.id])

    matched = [_rule([{"type": "assign_team", "team_id": team.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.team_id == team.id
    assert fresh.assigned_to_id == agent.id
    assert fresh.status == "assigned"


def test_run_actions_assign_team_with_nobody_online_still_sets_team(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto6", status="open")
    team = db.Team.create(name="AutoTeam2")
    agent = db.Agent.create(username="auto_agent3", password_hash="x")
    db.TeamMember.create(team=team, agent=agent)
    teams.invalidate()
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [])

    matched = [_rule([{"type": "assign_team", "team_id": team.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.team_id == team.id
    assert fresh.assigned_to_id is None
    assert fresh.status == "open"


def test_run_actions_assign_team_least_loaded_strategy(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto_ll", status="open")
    team = db.Team.create(name="AutoTeamLL")
    a1 = db.Agent.create(username="auto_ll_a1", password_hash="x")
    a2 = db.Agent.create(username="auto_ll_a2", password_hash="x")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    teams.invalidate()
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    db.Conversation.create(visitor_id="v_auto_ll_busy", status="open", assigned_to=a1)

    matched = [_rule([{"type": "assign_team", "team_id": team.id, "strategy": "least_loaded"}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id == a2.id  # a1 already has an open conversation


def test_run_actions_assign_team_required_skill_ids(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto_skill", status="open")
    team = db.Team.create(name="AutoTeamSkill")
    a1 = db.Agent.create(username="auto_skill_a1", password_hash="x")
    a2 = db.Agent.create(username="auto_skill_a2", password_hash="x")
    db.TeamMember.create(team=team, agent=a1)
    db.TeamMember.create(team=team, agent=a2)
    teams.invalidate()
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    from server import agent_routing
    tag = db.Tag.create(name="refunds")
    agent_routing.set_agent_skills(a2.id, [tag.id])

    matched = [_rule([{"type": "assign_team", "team_id": team.id, "required_skill_ids": [tag.id]}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id == a2.id


def test_run_actions_assign_by_skill_picks_least_loaded_qualifying_agent(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto_byskill", status="open")
    a1 = db.Agent.create(username="byskill_a1", password_hash="x")
    a2 = db.Agent.create(username="byskill_a2", password_hash="x")
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    from server import agent_routing
    tag = db.Tag.create(name="spanish")
    agent_routing.set_agent_skills(a1.id, [tag.id])
    agent_routing.set_agent_skills(a2.id, [tag.id])
    db.Conversation.create(visitor_id="v_auto_byskill_busy", status="open", assigned_to=a1)

    matched = [_rule([{"type": "assign_by_skill", "skill_tag_ids": [tag.id]}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id == a2.id
    assert fresh.status == "assigned"


def test_run_actions_assign_by_skill_excludes_agents_missing_the_skill(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto_byskill2", status="open")
    a1 = db.Agent.create(username="byskill2_a1", password_hash="x")  # no skill
    a2 = db.Agent.create(username="byskill2_a2", password_hash="x")  # has skill
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    from server import agent_routing
    tag = db.Tag.create(name="german")
    agent_routing.set_agent_skills(a2.id, [tag.id])

    matched = [_rule([{"type": "assign_by_skill", "skill_tag_ids": [tag.id]}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id == a2.id


def test_run_actions_assign_by_skill_respects_department_filter(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto_byskill3", status="open")
    dept = db.Department.create(name="Sales")
    a1 = db.Agent.create(username="byskill3_a1", password_hash="x")  # right skill, wrong dept
    a2 = db.Agent.create(username="byskill3_a2", password_hash="x", department=dept)
    monkeypatch.setattr(teams.manager, "online_agents", lambda: [a1.id, a2.id])
    from server import agent_routing
    tag = db.Tag.create(name="upsell")
    agent_routing.set_agent_skills(a1.id, [tag.id])
    agent_routing.set_agent_skills(a2.id, [tag.id])

    matched = [_rule([{"type": "assign_by_skill", "skill_tag_ids": [tag.id], "department_id": dept.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id == a2.id


def test_run_actions_assign_by_skill_no_skill_ids_is_a_no_op():
    conv = db.Conversation.create(visitor_id="v_auto_byskill4", status="open")
    matched = [_rule([{"type": "assign_by_skill", "skill_tag_ids": []}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.assigned_to_id is None


def test_run_actions_set_department():
    conv = db.Conversation.create(visitor_id="v_auto7", status="open")
    dept = db.Department.create(name="Billing")
    matched = [_rule([{"type": "set_department", "department_id": dept.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.department_id == dept.id


def test_run_actions_set_priority_only_accepts_valid_values():
    conv = db.Conversation.create(visitor_id="v_auto8", status="open", priority="normal")
    matched = [_rule([{"type": "set_priority", "value": "bogus"}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.priority == "normal"

    matched_valid = [_rule([{"type": "set_priority", "value": "high"}])]
    asyncio.run(actions.run_actions(fresh, matched_valid, reply_already_sent=False))
    assert db.Conversation.get(db.Conversation.id == conv.id).priority == "high"


def test_run_actions_escalate_forces_high_priority():
    conv = db.Conversation.create(visitor_id="v_auto9", status="open", priority="low")
    matched = [_rule([{"type": "escalate"}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    assert db.Conversation.get(db.Conversation.id == conv.id).priority == "high"


def test_run_actions_add_tag_is_idempotent():
    conv = db.Conversation.create(visitor_id="v_auto10", status="open")
    tag = db.Tag.create(name="vip")
    matched = [_rule([{"type": "add_tag", "tag_id": tag.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    count = db.ConversationTag.select().where(db.ConversationTag.conversation == conv).count()
    assert count == 1


def test_run_actions_increments_match_count_for_every_matched_rule():
    conv = db.Conversation.create(visitor_id="v_auto_mc", status="open")
    rule = db.AutomationRule.create(name="Counted", trigger="new_message",
                                     conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    matched = [_rule([{"type": "escalate"}], rule_id=rule.id, name=rule.name)]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    assert db.AutomationRule.get(db.AutomationRule.id == rule.id).match_count == 2


def test_run_actions_set_sla_policy_overrides_conversation():
    conv = db.Conversation.create(visitor_id="v_auto_sla1", status="open")
    policy = db.SLAPolicy.create(name="Gold", first_response_minutes=15, resolution_minutes=60)
    matched = [_rule([{"type": "set_sla_policy", "policy_id": policy.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.sla_policy_override_id == policy.id


def test_run_actions_set_sla_policy_missing_policy_is_a_no_op():
    conv = db.Conversation.create(visitor_id="v_auto_sla2", status="open")
    matched = [_rule([{"type": "set_sla_policy", "policy_id": 999999}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.sla_policy_override_id is None


def test_run_actions_send_campaign_email_prefers_contact_email_over_visitor_email(monkeypatch):
    contact = db.Contact.create(name="Cara Contact", email="cara@example.com")
    conv = db.Conversation.create(
        visitor_id="v_auto_camp1", status="open", contact=contact,
        visitor_name="Visitor Name", visitor_email="visitor@example.com",
    )
    calls = []
    monkeypatch.setattr(actions.emailer, "send", lambda *a, **k: calls.append((a, k)))

    matched = [_rule([{"type": "send_campaign_email", "subject": "Hi {user}", "body_text": "Hello {user}!"}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == "cara@example.com"
    assert "Cara Contact" in args[1]
    assert kwargs["require_verified"] is True
    assert kwargs["kind"] == "campaign"
    assert kwargs["category"] == "advertisement"


def test_run_actions_send_campaign_email_falls_back_to_visitor_email_without_contact(monkeypatch):
    conv = db.Conversation.create(
        visitor_id="v_auto_camp2", status="open",
        visitor_name="Vis", visitor_email="visitor2@example.com",
    )
    calls = []
    monkeypatch.setattr(actions.emailer, "send", lambda *a, **k: calls.append((a, k)))

    matched = [_rule([{"type": "send_campaign_email", "subject": "Subject", "body_text": "Body"}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    assert len(calls) == 1
    assert calls[0][0][0] == "visitor2@example.com"


def test_run_actions_send_campaign_email_is_a_no_op_without_recipient():
    conv = db.Conversation.create(visitor_id="v_auto_camp3", status="open")
    matched = [_rule([{"type": "send_campaign_email", "subject": "Subject", "body_text": "Body"}])]
    # No monkeypatch on emailer.send: if this were (incorrectly) called it would
    # try to actually send mail and fail loudly rather than silently passing.
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))


def test_run_actions_send_campaign_email_is_a_no_op_with_blank_subject_or_body(monkeypatch):
    contact = db.Contact.create(name="Blanky", email="blank@example.com")
    conv = db.Conversation.create(visitor_id="v_auto_camp4", status="open", contact=contact)
    calls = []
    monkeypatch.setattr(actions.emailer, "send", lambda *a, **k: calls.append(1))

    matched_blank_subject = [_rule([{"type": "send_campaign_email", "subject": "   ", "body_text": "Body"}])]
    asyncio.run(actions.run_actions(conv, matched_blank_subject, reply_already_sent=False))
    matched_blank_body = [_rule([{"type": "send_campaign_email", "subject": "Subject", "body_text": ""}])]
    asyncio.run(actions.run_actions(conv, matched_blank_body, reply_already_sent=False))

    assert calls == []


def test_run_actions_send_webhook_dispatches_to_named_hook(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto11", status="open")
    hook = db.WebhookConfig.create(name="Slack", type="slack", url="https://hooks.example.com/x")
    calls = []

    async def fake_fire_event_single(h, event_type, data):
        calls.append((h.id, event_type, data))

    monkeypatch.setattr(actions, "fire_event_single", fake_fire_event_single)

    matched = [_rule([{"type": "send_webhook", "webhook_id": hook.id}], rule_id=7, name="WebhookRule")]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    assert len(calls) == 1
    hook_id, event_type, data = calls[0]
    assert hook_id == hook.id
    assert event_type == "automation_rule"
    assert data["rule_id"] == 7
    assert data["conversation_id"] == conv.id


def test_run_actions_send_webhook_skips_disabled_hook(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto12", status="open")
    hook = db.WebhookConfig.create(name="Disabled", type="generic", url="https://x.example.com", is_enabled=False)
    calls = []
    monkeypatch.setattr(actions, "fire_event_single", lambda *a, **k: calls.append(1))

    matched = [_rule([{"type": "send_webhook", "webhook_id": hook.id}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))
    assert calls == []


def test_run_actions_broadcasts_automation_applied(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto13", status="open")
    broadcasts = []

    async def fake_broadcast(data):
        broadcasts.append(data)

    monkeypatch.setattr(actions.manager, "broadcast_to_agents", fake_broadcast)

    matched = [_rule([{"type": "escalate"}])]
    asyncio.run(actions.run_actions(conv, matched, reply_already_sent=False))

    assert len(broadcasts) == 1
    assert broadcasts[0]["type"] == "automation_applied"
    assert broadcasts[0]["conversation_id"] == conv.id


def test_run_actions_no_matched_rules_is_a_no_op(monkeypatch):
    conv = db.Conversation.create(visitor_id="v_auto14", status="open", priority="normal")
    broadcasts = []
    monkeypatch.setattr(actions.manager, "broadcast_to_agents", lambda d: broadcasts.append(d))
    reply = asyncio.run(actions.run_actions(conv, [], reply_already_sent=False))
    assert reply is None
    assert broadcasts == []


# ── AutomationRuleFire: fire-once-ever dedup for the time_based trigger ──────
# (background_tasks._automation_time_check_loop relies on this; the loop
# itself is an infinite while-True poller and, like the other three loops in
# background_tasks.py, isn't unit-tested directly — only the dedup primitive
# and the evaluator/action pieces it calls are.)

def test_automation_rule_fire_get_or_create_dedups_same_pair():
    conv = db.Conversation.create(visitor_id="v_fire1", status="open")
    rule = db.AutomationRule.create(name="TimeRule", trigger="time_based",
                                     conditions_json='{"op":"and","rules":[]}', actions_json="[]")

    _, created_first = db.AutomationRuleFire.get_or_create(rule=rule, conversation=conv)
    assert created_first is True

    _, created_second = db.AutomationRuleFire.get_or_create(rule=rule, conversation=conv)
    assert created_second is False

    assert db.AutomationRuleFire.select().where(
        db.AutomationRuleFire.rule == rule, db.AutomationRuleFire.conversation == conv
    ).count() == 1


def test_automation_rule_fire_distinguishes_different_conversations():
    rule = db.AutomationRule.create(name="TimeRule2", trigger="time_based",
                                     conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    conv1 = db.Conversation.create(visitor_id="v_fire2", status="open")
    conv2 = db.Conversation.create(visitor_id="v_fire3", status="open")

    _, created1 = db.AutomationRuleFire.get_or_create(rule=rule, conversation=conv1)
    _, created2 = db.AutomationRuleFire.get_or_create(rule=rule, conversation=conv2)
    assert created1 is True
    assert created2 is True
