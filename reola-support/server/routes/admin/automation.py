"""AutomationRule CRUD + a no-DB-write "test against a sample context" check. The evaluator/executor
themselves live in server/automation_engine.py + server/automation_actions.py;
this module is the HTTP surface over them.
"""
from __future__ import annotations
import json
from datetime import datetime

from fastapi import Depends, HTTPException

from ...clock import utcnow
from ...database import Agent, AutomationRule
from ...auth import require_permission
from ... import automation_engine
from ._base import router, _audit, _was_set
from ._schemas import *  # noqa: F401,F403  (request models)


def _rule_dict(r: AutomationRule) -> dict:
    return {
        "id": r.id, "name": r.name, "is_enabled": r.is_enabled, "trigger": r.trigger,
        "conditions_json": r.conditions_json, "actions_json": r.actions_json,
        "priority": r.priority, "stop_on_match": r.stop_on_match, "match_count": r.match_count,
        "created_at": r.created_at.isoformat(), "updated_at": r.updated_at.isoformat(),
    }


@router.get("/automation/rules")
def list_automation_rules(admin: Agent = Depends(require_permission("manage_automation"))):
    return [_rule_dict(r) for r in AutomationRule.select().order_by(AutomationRule.priority.desc(), AutomationRule.id)]


@router.post("/automation/rules")
def create_automation_rule(req: AutomationRuleCreate,
                            admin: Agent = Depends(require_permission("manage_automation"))):
    try:
        json.loads(req.conditions_json)
        json.loads(req.actions_json)
    except Exception:
        raise HTTPException(400, "conditions_json and actions_json must be valid JSON")
    r = AutomationRule.create(
        name=req.name, trigger=req.trigger, conditions_json=req.conditions_json,
        actions_json=req.actions_json, priority=req.priority,
        stop_on_match=req.stop_on_match, is_enabled=req.is_enabled,
    )
    automation_engine.invalidate()
    _audit(admin.display_name or admin.username, "automation_rule_create", "automation_rule", r.id, req.name)
    return _rule_dict(r)


@router.patch("/automation/rules/{rule_id}")
def update_automation_rule(rule_id: int, req: AutomationRuleUpdate,
                            admin: Agent = Depends(require_permission("manage_automation"))):
    r = AutomationRule.get_or_none(AutomationRule.id == rule_id)
    if not r:
        raise HTTPException(404, "Automation rule not found")

    if _was_set(req, "conditions_json") and req.conditions_json is not None:
        try:
            json.loads(req.conditions_json)
        except Exception:
            raise HTTPException(400, "conditions_json must be valid JSON")
    if _was_set(req, "actions_json") and req.actions_json is not None:
        try:
            json.loads(req.actions_json)
        except Exception:
            raise HTTPException(400, "actions_json must be valid JSON")

    updates = {}
    if req.name is not None: updates["name"] = req.name
    if req.trigger is not None: updates["trigger"] = req.trigger
    if req.conditions_json is not None: updates["conditions_json"] = req.conditions_json
    if req.actions_json is not None: updates["actions_json"] = req.actions_json
    if req.priority is not None: updates["priority"] = req.priority
    if req.stop_on_match is not None: updates["stop_on_match"] = req.stop_on_match
    if req.is_enabled is not None: updates["is_enabled"] = req.is_enabled
    if updates:
        updates["updated_at"] = utcnow()
        AutomationRule.update(**updates).where(AutomationRule.id == rule_id).execute()
        automation_engine.invalidate()
    return {"ok": True}


@router.delete("/automation/rules/{rule_id}")
def delete_automation_rule(rule_id: int, admin: Agent = Depends(require_permission("manage_automation"))):
    AutomationRule.delete().where(AutomationRule.id == rule_id).execute()
    automation_engine.invalidate()
    return {"ok": True}


@router.post("/automation/rules/{rule_id}/test")
def test_automation_rule(rule_id: int, req: AutomationTestRequest,
                          admin: Agent = Depends(require_permission("manage_automation"))):
    """No DB writes — evaluates the rule's (possibly not-yet-enabled)
    condition tree against an admin-supplied sample context, so a rule can
    be sanity-checked before it's switched on."""
    r = AutomationRule.get_or_none(AutomationRule.id == rule_id)
    if not r:
        raise HTTPException(404, "Automation rule not found")
    try:
        conditions = json.loads(r.conditions_json or '{"op":"and","rules":[]}')
    except Exception:
        raise HTTPException(400, "Rule's stored conditions_json is not valid JSON")

    now = utcnow()
    if req.now:
        try:
            now = datetime.fromisoformat(req.now)
        except Exception:
            raise HTTPException(400, "now must be an ISO-8601 datetime string")

    ctx = {
        "message_text": req.message_text,
        "department_id": req.department_id,
        "priority": req.priority,
        "channel": req.channel,
        "is_new_conversation": req.is_new_conversation,
        "minutes_since_last_message": req.minutes_since_last_message,
        "now": now,
    }
    matched = automation_engine.test_conditions(conditions, ctx)
    return {"matched": matched, "conditions": conditions, "context": req.model_dump()}
