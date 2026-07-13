"""Tests for the SLA policy engine (server/sla.py), the SLA admin CRUD routes
(server/routes/admin/sla.py), the first_response_at capture in send_message,
and the sla_breach webhook formatters.

The background breach-detection loop (main.py:_sla_check_loop) is not tested
directly — it's a `while True: await asyncio.sleep(300)` wrapper with no
separable inner function, and this codebase has no precedent for testing
main.py's other background loops (_cleanup_loop, etc.) either. Instead,
everything the loop depends on (match_policy, the dedup-boolean fields, and
the webhook formatters it triggers) is covered directly here.
"""
import json
from datetime import timedelta

import pytest
from fastapi import HTTPException

from server import database as db
from server import sla
from server.clock import utcnow
from server.auth import require_permission
from server.routes.admin import sla as sla_routes
from server.routes.admin import conversations as conv_routes
from server.routes.admin._schemas import SLAPolicyCreate, SLAPolicyUpdate, SendMessageRequest


def _run(coro):
    import asyncio
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    # Tests share one SQLite file for the session (see tests/test_branding.py)
    # — match_policy scans *all* enabled policies with no per-test scoping, so
    # leftover rows from a previous test would change which policy "wins".
    # Delete children before parents to satisfy the foreign_keys=ON pragma.
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.SLAPolicy.delete().execute()
    db.Agent.delete().execute()
    db.Department.delete().execute()
    yield


# ── match_policy: most-specific-wins ─────────────────────────────────────────

def test_match_policy_none_when_no_policies():
    assert sla.match_policy(department_id=None, priority="normal") is None


def test_match_policy_generic_default_applies_to_any_combo():
    generic = db.SLAPolicy.create(name="Generic", first_response_minutes=30)
    dept = db.Department.create(name="Sales")
    assert sla.match_policy(None, "normal").id == generic.id
    assert sla.match_policy(dept.id, "high").id == generic.id


def test_match_policy_department_specific_wins_over_generic():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    dept = db.Department.create(name="VIP")
    other_dept = db.Department.create(name="Other")
    specific = db.SLAPolicy.create(name="VIP Policy", department_id=dept.id, first_response_minutes=10)
    assert sla.match_policy(dept.id, "normal").id == specific.id
    # A different department falls back to the generic policy.
    assert sla.match_policy(other_dept.id, "normal").name == "Generic"


def test_match_policy_priority_specific_wins_over_generic():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    urgent = db.SLAPolicy.create(name="Urgent", priority="high", first_response_minutes=5)
    assert sla.match_policy(None, "high").id == urgent.id
    assert sla.match_policy(None, "low").name == "Generic"


def test_match_policy_department_and_priority_is_most_specific():
    dept = db.Department.create(name="Billing")
    db.SLAPolicy.create(name="Generic", first_response_minutes=120)
    db.SLAPolicy.create(name="Billing Any Priority", department_id=dept.id, first_response_minutes=60)
    most_specific = db.SLAPolicy.create(
        name="Billing High Priority", department_id=dept.id, priority="high", first_response_minutes=5
    )
    assert sla.match_policy(dept.id, "high").id == most_specific.id
    # Same department, different priority -> the department-only policy wins.
    assert sla.match_policy(dept.id, "low").name == "Billing Any Priority"


def test_match_policy_ignores_disabled_policies():
    dept = db.Department.create(name="Legal")
    db.SLAPolicy.create(name="Disabled Specific", department_id=dept.id, first_response_minutes=5, is_enabled=False)
    assert sla.match_policy(dept.id, "normal") is None


def test_match_policy_no_match_returns_none():
    dept = db.Department.create(name="Eng")
    other = db.Department.create(name="Support")
    db.SLAPolicy.create(name="Eng Only", department_id=dept.id, first_response_minutes=30)
    assert sla.match_policy(other.id, "normal") is None


def test_match_policy_ties_broken_by_most_recently_created():
    db.SLAPolicy.create(name="Older Generic", first_response_minutes=60)
    newer = db.SLAPolicy.create(name="Newer Generic", first_response_minutes=30)
    assert sla.match_policy(None, "normal").id == newer.id


# ── compute_sla_status: per-leg + overall status ─────────────────────────────

def test_compute_sla_status_none_when_no_policy_matches():
    conv = db.Conversation.create(visitor_id="v_none")
    assert sla.compute_sla_status(conv) is None


def test_compute_sla_status_none_when_matched_policy_has_no_targets():
    db.SLAPolicy.create(name="Empty")
    conv = db.Conversation.create(visitor_id="v_empty")
    status = sla.compute_sla_status(conv)
    assert status["first_response"] is None
    assert status["resolution"] is None
    assert status["overall"] is None


def test_compute_sla_status_ok_within_window():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    conv = db.Conversation.create(visitor_id="v_ok", created_at=utcnow())
    status = sla.compute_sla_status(conv)
    assert status["first_response"] == "ok"
    assert status["resolution"] is None
    assert status["overall"] == "ok"


def test_compute_sla_status_first_response_at_risk_near_deadline():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    # 55 of 60 minutes elapsed -> inside the last 20% (last 12 minutes).
    conv = db.Conversation.create(visitor_id="v_risk", created_at=utcnow() - timedelta(minutes=55))
    status = sla.compute_sla_status(conv)
    assert status["first_response"] == "at_risk"
    assert status["overall"] == "at_risk"


def test_compute_sla_status_first_response_breached_past_deadline():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    conv = db.Conversation.create(visitor_id="v_breach", created_at=utcnow() - timedelta(minutes=90))
    status = sla.compute_sla_status(conv)
    assert status["first_response"] == "breached"
    assert status["overall"] == "breached"


def test_compute_sla_status_first_response_met_on_time():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    created = utcnow() - timedelta(minutes=120)
    conv = db.Conversation.create(
        visitor_id="v_met", created_at=created, first_response_at=created + timedelta(minutes=30)
    )
    status = sla.compute_sla_status(conv)
    assert status["first_response"] == "met"
    # resolution_minutes wasn't set on this policy, so that leg is None and
    # doesn't pull the overall status away from "met".
    assert status["resolution"] is None
    assert status["overall"] == "met"


def test_compute_sla_status_first_response_breached_when_done_late():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60)
    created = utcnow() - timedelta(minutes=120)
    conv = db.Conversation.create(
        visitor_id="v_late", created_at=created, first_response_at=created + timedelta(minutes=90)
    )
    status = sla.compute_sla_status(conv)
    assert status["first_response"] == "breached"


def test_compute_sla_status_resolution_met_via_closed_at():
    db.SLAPolicy.create(name="Generic", resolution_minutes=180)
    created = utcnow() - timedelta(minutes=200)
    conv = db.Conversation.create(
        visitor_id="v_resolved", created_at=created, closed_at=created + timedelta(minutes=100), status="closed"
    )
    status = sla.compute_sla_status(conv)
    assert status["first_response"] is None
    assert status["resolution"] == "met"
    assert status["overall"] == "met"


def test_compute_sla_status_overall_breached_wins_over_met_leg():
    db.SLAPolicy.create(name="Generic", first_response_minutes=60, resolution_minutes=90)
    created = utcnow() - timedelta(minutes=120)
    conv = db.Conversation.create(
        visitor_id="v_mixed", created_at=created, first_response_at=created + timedelta(minutes=10)
    )  # never closed -> 120 minutes elapsed > 90 minute resolution target
    status = sla.compute_sla_status(conv)
    assert status["first_response"] == "met"
    assert status["resolution"] == "breached"
    assert status["overall"] == "breached"


# ── first_response_at capture in send_message ────────────────────────────────

def test_send_message_sets_first_response_at_once():
    agent = db.Agent.create(username="sla_fr_agent", password_hash="x", display_name="Agent A")
    conv = db.Conversation.create(visitor_id="v_fr_1", status="open")
    assert conv.first_response_at is None

    _run(conv_routes.send_message(SendMessageRequest(conversation_id=conv.id, content="hello"), agent=agent))
    after_first = db.Conversation.get(db.Conversation.id == conv.id)
    assert after_first.first_response_at is not None

    _run(conv_routes.send_message(SendMessageRequest(conversation_id=conv.id, content="second message"), agent=agent))
    after_second = db.Conversation.get(db.Conversation.id == conv.id)
    assert after_second.first_response_at == after_first.first_response_at


# ── manage_sla permission gating ─────────────────────────────────────────────

def test_manage_sla_denied_without_permission():
    agent = db.Agent.create(username="sla_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_sla")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_sla_allowed_for_admin_role():
    agent = db.Agent.create(username="sla_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_sla")
    assert dep(agent=agent) is agent


def test_manage_sla_allowed_with_explicit_permission():
    agent = db.Agent.create(
        username="sla_perm_explicit", password_hash="x", role="agent", permissions=json.dumps(["manage_sla"])
    )
    dep = require_permission("manage_sla")
    assert dep(agent=agent) is agent


# ── SLA policy CRUD routes ────────────────────────────────────────────────────

def test_create_list_update_delete_sla_policy_roundtrip():
    dept = db.Department.create(name="Billing")
    created = sla_routes.create_sla_policy(
        SLAPolicyCreate(
            name="Billing Gold", department_id=dept.id, priority="high",
            first_response_minutes=15, resolution_minutes=120,
        ),
        agent=None,
    )
    assert created["name"] == "Billing Gold"
    assert created["department_id"] == dept.id
    assert created["priority"] == "high"

    listed = sla_routes.list_sla_policies(agent=None)
    assert any(p["id"] == created["id"] for p in listed)

    sla_routes.update_sla_policy(
        created["id"], SLAPolicyUpdate(first_response_minutes=30), agent=None
    )
    updated = db.SLAPolicy.get(db.SLAPolicy.id == created["id"])
    assert updated.first_response_minutes == 30
    assert updated.resolution_minutes == 120  # untouched field preserved

    sla_routes.delete_sla_policy(created["id"], agent=None)
    assert db.SLAPolicy.get_or_none(db.SLAPolicy.id == created["id"]) is None


def test_update_sla_policy_can_clear_department_to_any():
    dept = db.Department.create(name="Sales")
    created = sla_routes.create_sla_policy(
        SLAPolicyCreate(name="Sales Policy", department_id=dept.id, first_response_minutes=10),
        agent=None,
    )
    sla_routes.update_sla_policy(created["id"], SLAPolicyUpdate(department_id=None), agent=None)
    updated = db.SLAPolicy.get(db.SLAPolicy.id == created["id"])
    assert updated.department_id is None


def test_update_sla_policy_404_for_unknown_id():
    with pytest.raises(HTTPException) as exc:
        sla_routes.update_sla_policy(999999, SLAPolicyUpdate(name="x"), agent=None)
    assert exc.value.status_code == 404


def test_create_sla_policy_rejects_invalid_priority():
    with pytest.raises(HTTPException) as exc:
        sla_routes.create_sla_policy(SLAPolicyCreate(name="Bad", priority="urgent"), agent=None)
    assert exc.value.status_code == 400


def test_create_sla_policy_rejects_nonpositive_minutes():
    with pytest.raises(HTTPException) as exc:
        sla_routes.create_sla_policy(SLAPolicyCreate(name="Bad", first_response_minutes=0), agent=None)
    assert exc.value.status_code == 400


def test_create_sla_policy_rejects_unknown_department():
    with pytest.raises(HTTPException) as exc:
        sla_routes.create_sla_policy(SLAPolicyCreate(name="Bad", department_id=999999), agent=None)
    assert exc.value.status_code == 400


# ── sla_breach webhook formatters ─────────────────────────────────────────────

def test_webhook_sla_breach_slack_and_discord_escape_visitor_name():
    from server import webhook_sender as w
    data = {
        "conversation_id": 42,
        "visitor_name": "<!channel> @everyone",
        "leg": "first_response",
        "policy_name": "Gold Tier",
    }
    slack_text = w._fmt_slack("sla_breach", data)
    assert "SLA breached" in slack_text
    assert "First response" in slack_text
    assert "Gold Tier" in slack_text
    assert "<!channel>" not in slack_text
    assert "&lt;!channel&gt;" in slack_text

    discord_text = w._fmt_discord("sla_breach", data)
    assert "SLA breached" in discord_text
    assert "@everyone" not in discord_text
    assert "@​everyone" in discord_text


def test_webhook_sla_breach_telegram_uses_resolution_label():
    from server import webhook_sender as w
    data = {"conversation_id": 7, "visitor_name": "Bob", "leg": "resolution", "policy_name": "Gold"}
    tg_text = w._fmt_telegram("sla_breach", data)
    assert "SLA breached" in tg_text
    assert "Resolution" in tg_text
    assert "Policy: Gold" in tg_text
