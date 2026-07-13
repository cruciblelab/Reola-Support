"""Tests for the first-login onboarding checklist (server/onboarding.py,
server/routes/admin/onboarding.py) — step detection reflects real DB state,
dismiss persists, and the admin route wiring returns the same shape."""
import json

import pytest

from server import database as db
from server import onboarding
from server.routes.admin import onboarding as onboarding_routes


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    db.Agent.delete().execute()
    db.WorkSchedule.delete().execute()
    db.AutomationRule.delete().execute()
    db.CannedResponse.delete().execute()
    db.Setting.delete().where(db.Setting.key.in_(["widget_color", onboarding._DISMISS_KEY])).execute()
    yield


def test_fresh_instance_has_no_steps_done():
    db.Agent.create(username="onb_solo", password_hash="x", role="admin")
    s = onboarding.status()
    assert s["done_count"] == 0
    assert s["total"] == len(onboarding.STEPS)
    assert s["complete"] is False
    assert s["dismissed"] is False
    assert all(not step["done"] for step in s["steps"])


def test_team_invited_step_reflects_agent_count():
    db.Agent.create(username="onb_a1", password_hash="x", role="admin")
    s = onboarding.status()
    step = next(s2 for s2 in s["steps"] if s2["key"] == "invite_team")
    assert step["done"] is False

    db.Agent.create(username="onb_a2", password_hash="x", role="agent")
    s2 = onboarding.status()
    step2 = next(s3 for s3 in s2["steps"] if s3["key"] == "invite_team")
    assert step2["done"] is True


def test_widget_customized_step_reflects_setting_row():
    step = next(s for s in onboarding.status()["steps"] if s["key"] == "customize_widget")
    assert step["done"] is False
    db.Setting.create(key="widget_color", value="#ff0000")
    step2 = next(s for s in onboarding.status()["steps"] if s["key"] == "customize_widget")
    assert step2["done"] is True


def test_work_hours_step_reflects_work_schedule_rows():
    step = next(s for s in onboarding.status()["steps"] if s["key"] == "set_work_hours")
    assert step["done"] is False
    db.WorkSchedule.create(agent=db.Agent.get_or_none(db.Agent.username == "onb_ws_owner") or db.Agent.create(username="onb_ws_owner", password_hash="x"), schedule_json="{}")
    step2 = next(s for s in onboarding.status()["steps"] if s["key"] == "set_work_hours")
    assert step2["done"] is True


def test_automation_step_reflects_automation_rule_rows():
    step = next(s for s in onboarding.status()["steps"] if s["key"] == "try_automation")
    assert step["done"] is False
    db.AutomationRule.create(name="Rule 1")
    step2 = next(s for s in onboarding.status()["steps"] if s["key"] == "try_automation")
    assert step2["done"] is True


def test_canned_response_step_reflects_canned_response_rows():
    step = next(s for s in onboarding.status()["steps"] if s["key"] == "add_canned_response")
    assert step["done"] is False
    db.CannedResponse.create(title="Greeting", shortcut="hi", content="Hello!")
    step2 = next(s for s in onboarding.status()["steps"] if s["key"] == "add_canned_response")
    assert step2["done"] is True


def test_channel_connected_step_reflects_any_channel_configured(monkeypatch):
    from server.channels import whatsapp
    step = next(s for s in onboarding.status()["steps"] if s["key"] == "connect_channel")
    assert step["done"] is False  # fresh test DB, no channel configured

    monkeypatch.setattr(whatsapp, "access_token", lambda: "some-token")
    step2 = next(s for s in onboarding.status()["steps"] if s["key"] == "connect_channel")
    assert step2["done"] is True


def test_complete_true_only_when_every_step_done():
    db.Agent.create(username="onb_c1", password_hash="x", role="admin")
    db.Agent.create(username="onb_c2", password_hash="x", role="agent")
    db.Setting.create(key="widget_color", value="#111111")
    db.WorkSchedule.create(agent=db.Agent.get_or_none(db.Agent.username == "onb_ws_owner") or db.Agent.create(username="onb_ws_owner", password_hash="x"), schedule_json="{}")
    db.AutomationRule.create(name="Rule")
    db.CannedResponse.create(title="Greeting", shortcut="hi", content="Hello!")
    s = onboarding.status()
    # connect_channel is still unmet on a fresh test DB with no channel configured.
    assert s["done_count"] == len(onboarding.STEPS) - 1
    assert s["complete"] is False


def test_dismiss_persists_and_is_reported_in_status():
    assert onboarding.status()["dismissed"] is False
    onboarding.dismiss()
    assert onboarding.status()["dismissed"] is True


def test_dismiss_is_idempotent():
    onboarding.dismiss()
    onboarding.dismiss()  # must not raise (upsert, not a plain insert)
    assert onboarding.status()["dismissed"] is True


def test_route_get_onboarding_status_matches_module_status():
    agent = db.Agent.create(username="onb_route1", password_hash="x", role="admin")
    route_result = onboarding_routes.get_onboarding_status(agent=agent)
    direct_result = onboarding.status()
    assert route_result["total"] == direct_result["total"]
    assert route_result["done_count"] == direct_result["done_count"]


def test_route_dismiss_onboarding_persists():
    agent = db.Agent.create(username="onb_route2", password_hash="x", role="admin")
    assert onboarding.status()["dismissed"] is False
    result = onboarding_routes.dismiss_onboarding(agent=agent)
    assert result == {"ok": True}
    assert onboarding.status()["dismissed"] is True
