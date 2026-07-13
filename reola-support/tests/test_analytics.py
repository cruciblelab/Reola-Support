"""Tests for the cross-feature analytics rollup (server/routes/admin/analytics.py):
conversations-per-team, automation rule hit counts, contact growth, and SLA
compliance, and the view_analytics permission gate. Calls the route function
directly (admin=...), the same convention used by tests/test_sla.py and
tests/test_email_marketing.py, rather than going through TestClient + cookie
auth.
"""
from datetime import timedelta

import pytest
from fastapi import HTTPException

from server import database as db
from server.auth import require_permission
from server.clock import utcnow
from server.routes.admin import analytics as analytics_routes


def _clear_tables():
    db.ConversationTag.delete().execute()
    db.Conversation.delete().execute()
    db.ContactIdentity.delete().execute()
    db.Contact.delete().execute()
    db.AutomationRule.delete().execute()
    db.SLAPolicy.delete().execute()
    db.TeamMember.delete().execute()
    db.Team.delete().execute()
    db.Department.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


def _admin():
    return db.Agent.create(username=f"an_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


def _conv(**over):
    fields = dict(visitor_id=f"v_an_{db.Conversation.select().count()}", status="open")
    fields.update(over)
    return db.Conversation.create(**fields)


# ── permission gating ─────────────────────────────────────────────────────────

def test_view_analytics_denied_without_permission():
    agent = db.Agent.create(username="an_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("view_analytics")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_view_analytics_allowed_for_admin_role():
    agent = db.Agent.create(username="an_perm_admin", password_hash="x", role="admin")
    dep = require_permission("view_analytics")
    assert dep(agent=agent) is agent


# ── days clamping ─────────────────────────────────────────────────────────────

def test_days_param_is_clamped_to_1_365():
    admin = _admin()
    assert analytics_routes.analytics_overview(days=0, admin=admin)["days"] == 1
    assert analytics_routes.analytics_overview(days=10000, admin=admin)["days"] == 365
    assert analytics_routes.analytics_overview(days=30, admin=admin)["days"] == 30


# ── conversations per team ────────────────────────────────────────────────────

def test_conversations_per_team_counts_and_labels_unassigned():
    admin = _admin()
    team = db.Team.create(name="Support")
    _conv(team=team)
    _conv(team=team)
    _conv()  # unassigned

    result = analytics_routes.analytics_overview(days=30, admin=admin)
    by_name = {row["team_name"]: row["count"] for row in result["conversations_per_team"]}
    assert by_name["Support"] == 2
    assert by_name["Unassigned"] == 1


def test_conversations_per_team_excludes_conversations_outside_period():
    admin = _admin()
    team = db.Team.create(name="OldTeam")
    old = _conv(team=team)
    db.Conversation.update(created_at=utcnow() - timedelta(days=60)).where(db.Conversation.id == old.id).execute()
    _conv(team=team)  # within period

    result = analytics_routes.analytics_overview(days=30, admin=admin)
    by_name = {row["team_name"]: row["count"] for row in result["conversations_per_team"]}
    assert by_name["OldTeam"] == 1


# ── automation rule hit counts ────────────────────────────────────────────────

def test_automation_rule_hits_are_all_time_not_scoped_to_days():
    admin = _admin()
    rule = db.AutomationRule.create(name="OldHits", trigger="new_message",
                                     conditions_json='{"op":"and","rules":[]}', actions_json="[]",
                                     match_count=5)
    db.AutomationRule.update(created_at=utcnow() - timedelta(days=999)).where(db.AutomationRule.id == rule.id).execute()

    result = analytics_routes.analytics_overview(days=1, admin=admin)
    hits = {row["rule_name"]: row["match_count"] for row in result["automation_rule_hits"]}
    assert hits["OldHits"] == 5


def test_automation_rule_hits_ordered_descending_and_report_enabled_state():
    admin = _admin()
    db.AutomationRule.create(name="Low", trigger="new_message", match_count=1,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")
    db.AutomationRule.create(name="High", trigger="new_message", match_count=9, is_enabled=False,
                              conditions_json='{"op":"and","rules":[]}', actions_json="[]")

    result = analytics_routes.analytics_overview(days=30, admin=admin)
    hits = result["automation_rule_hits"]
    assert [h["rule_name"] for h in hits] == ["High", "Low"]
    assert hits[0]["is_enabled"] is False


# ── contact growth + total contacts ───────────────────────────────────────────

def test_contact_growth_buckets_by_day_and_excludes_merged_away_contacts():
    admin = _admin()
    survivor = db.Contact.create(name="Survivor", email="s@example.com")
    loser = db.Contact.create(name="Loser", email="l@example.com", merged_into=survivor)

    result = analytics_routes.analytics_overview(days=7, admin=admin)
    total_today = sum(d["count"] for d in result["contact_growth"])
    assert total_today == 1  # the merged-away loser is excluded
    assert result["total_contacts"] == 1


def test_total_contacts_counts_all_unmerged_regardless_of_days_window():
    admin = _admin()
    c = db.Contact.create(name="Old", email="old@example.com")
    db.Contact.update(created_at=utcnow() - timedelta(days=400)).where(db.Contact.id == c.id).execute()

    result = analytics_routes.analytics_overview(days=1, admin=admin)
    assert result["total_contacts"] == 1


# ── SLA compliance rollup ─────────────────────────────────────────────────────

def test_sla_compliance_rollup_counts_breaches_and_compliance_rate():
    admin = _admin()
    db.SLAPolicy.create(name="Generic", first_response_minutes=15, resolution_minutes=60)

    ok_conv = _conv()
    breached_conv = _conv(sla_first_response_breached=True)
    both_breached_conv = _conv(sla_first_response_breached=True, sla_resolution_breached=True)

    result = analytics_routes.analytics_overview(days=30, admin=admin)
    sla = result["sla_compliance"]
    assert sla["applicable"] == 3
    assert sla["first_response_breached"] == 2
    assert sla["resolution_breached"] == 1
    assert sla["any_breach"] == 2
    assert sla["compliance_rate_pct"] == pytest.approx(round((3 - 2) / 3 * 100, 1))


def test_sla_compliance_rollup_none_applicable_when_no_policy_matches():
    admin = _admin()
    _conv()  # no SLAPolicy rows exist at all -> match_policy_for_conversation is None

    result = analytics_routes.analytics_overview(days=30, admin=admin)
    sla = result["sla_compliance"]
    assert sla["applicable"] == 0
    assert sla["compliance_rate_pct"] is None


def test_sla_compliance_rollup_respects_set_sla_policy_override():
    admin = _admin()
    # Department-only policy that would otherwise not apply to a department-less conv.
    dept = db.Department.create(name="Billing")
    db.SLAPolicy.create(name="BillingOnly", department=dept, first_response_minutes=15)
    override = db.SLAPolicy.create(name="Override", first_response_minutes=5)

    conv = _conv(sla_policy_override=override)  # no department set
    result = analytics_routes.analytics_overview(days=30, admin=admin)
    assert result["sla_compliance"]["applicable"] == 1
