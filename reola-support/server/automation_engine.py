"""Conditional routing/action engine: pure evaluation of an AutomationRule's
JSON condition tree against an event context. Mirrors bot_matcher.py's
hand-rolled TTL-cache style (not RefCache) since this is BotRule's closest
sibling in shape, not a plain reference-table lookup.

BotRule (fuzzy keyword text matching) and AutomationRule (discrete predicate
matching) are intentionally separate engines — see database.py's
AutomationRule docstring. Both run on the same message-received event in
routes/chat.py, in sequence, never merged into one model.

Three trigger values exist: new_message/new_conversation are evaluated
inline from routes/chat.py at the moment the event happens. time_based has
no single triggering event — it's polled by
background_tasks._automation_time_check_loop, which re-evaluates every
open conversation on each tick and relies on AutomationRuleFire (see
database.py) to fire each (rule, conversation) pair at most once, since a
time-since-last-message-style condition stays true on every later poll
once it first becomes true.
"""
from __future__ import annotations
import json
import time
import threading
from datetime import time as dtime
from typing import Any, Dict, List, Optional

_TTL = 30.0
_lock = threading.Lock()
_cache: Optional[Dict[str, list]] = None
_expires_at: float = 0.0


def _load_rules() -> Dict[str, list]:
    """{trigger: [rule_dict, ...]} for enabled rules, ordered by priority
    desc then id asc, so evaluate() naturally returns matches in fire order."""
    global _cache, _expires_at
    now = time.monotonic()
    with _lock:
        if _cache is not None and now < _expires_at:
            return _cache

    # Import here to avoid a circular import at module load time.
    from .database import AutomationRule

    by_trigger: Dict[str, list] = {}
    for rule in (AutomationRule.select()
                 .where(AutomationRule.is_enabled == True)
                 .order_by(AutomationRule.priority.desc(), AutomationRule.id)):
        try:
            conditions = json.loads(rule.conditions_json or '{"op":"and","rules":[]}')
        except Exception:
            conditions = {"op": "and", "rules": []}
        try:
            actions = json.loads(rule.actions_json or "[]")
        except Exception:
            actions = []
        by_trigger.setdefault(rule.trigger, []).append({
            "id": rule.id,
            "name": rule.name,
            "conditions": conditions,
            "actions": actions,
            "stop_on_match": rule.stop_on_match,
        })

    with _lock:
        _cache = by_trigger
        _expires_at = time.monotonic() + _TTL
    return by_trigger


def invalidate() -> None:
    """Drop the cache immediately (call after writing automation rules)."""
    global _cache, _expires_at
    with _lock:
        _cache = None
        _expires_at = 0.0


def _time_between(now_t: dtime, start_s: str, end_s: str) -> bool:
    """HH:MM-HH:MM window; wraps past midnight when end < start."""
    try:
        sh, sm = (int(p) for p in start_s.split(":"))
        eh, em = (int(p) for p in end_s.split(":"))
    except Exception:
        return False
    start, end = dtime(sh, sm), dtime(eh, em)
    if start <= end:
        return start <= now_t <= end
    return now_t >= start or now_t <= end


def _eval_leaf(cond: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    ctype = cond.get("type")
    if ctype == "message_contains":
        needle = str(cond.get("value", "")).strip().lower()
        return bool(needle) and needle in (ctx.get("message_text") or "").lower()
    if ctype == "department_equals":
        return ctx.get("department_id") == cond.get("value")
    if ctype == "priority_equals":
        return ctx.get("priority") == cond.get("value")
    if ctype == "channel_equals":
        return ctx.get("channel") == cond.get("value")
    if ctype == "is_new_conversation":
        return bool(ctx.get("is_new_conversation")) == bool(cond.get("value", True))
    if ctype == "time_of_day_between":
        now = ctx.get("now")
        if now is None:
            return False
        return _time_between(now.time(), str(cond.get("start", "00:00")), str(cond.get("end", "23:59")))
    if ctype == "day_of_week_in":
        now = ctx.get("now")
        if now is None:
            return False
        return now.weekday() in (cond.get("value") or [])
    if ctype == "time_since_last_message_minutes":
        minutes = ctx.get("minutes_since_last_message")
        threshold = cond.get("value")
        if minutes is None or threshold is None:
            return False
        try:
            minutes, threshold = float(minutes), float(threshold)
        except (TypeError, ValueError):
            return False
        op = cond.get("op", ">=")
        if op == ">=":
            return minutes >= threshold
        if op == ">":
            return minutes > threshold
        if op == "<=":
            return minutes <= threshold
        if op == "<":
            return minutes < threshold
        if op == "==":
            return minutes == threshold
        return False
    return False


def _eval_node(node: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    """A node is either a group ({"op": "and"/"or", "rules": [...]}) or a
    leaf ({"type": ..., ...}). An empty/missing group always matches."""
    if not node:
        return True
    if "rules" in node:
        rules = node.get("rules") or []
        if not rules:
            return True
        op = (node.get("op") or "and").lower()
        results = [_eval_node(r, ctx) for r in rules]
        return any(results) if op == "or" else all(results)
    return _eval_leaf(node, ctx)


def test_conditions(conditions: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    """Evaluate an arbitrary (not necessarily saved/enabled) condition tree
    against a sample context. Used by the admin "test rule" endpoint so a
    rule can be sanity-checked before it's switched on."""
    return _eval_node(conditions, ctx)


def has_rules_for_trigger(trigger: str) -> bool:
    """Cheap short-circuit for background_tasks._automation_time_check_loop:
    skip the whole conversation scan on a tick where no time_based rule
    is even enabled."""
    return bool(_load_rules().get(trigger))


def evaluate(trigger: str, ctx: Dict[str, Any]) -> List[dict]:
    """Returns matched rules' {id, name, actions} for this trigger, in
    priority order. A rule with stop_on_match halts evaluation of any
    further (lower-priority) rules once it matches, but is itself included."""
    matched = []
    for rule in _load_rules().get(trigger, []):
        if _eval_node(rule["conditions"], ctx):
            matched.append({"id": rule["id"], "name": rule["name"], "actions": rule["actions"]})
            if rule["stop_on_match"]:
                break
    return matched
