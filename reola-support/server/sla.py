"""SLA policy matching and status computation.

Lives as its own top-level module (not inside routes/admin/_base.py) because
both the admin API serializers (_base.py) and the background breach-detection
loop in main.py need this logic, and having main.py import from routes/*
would invert the normal app -> routes layering.
"""
from __future__ import annotations
from datetime import timedelta
from typing import List, Optional

from .database import Conversation, SLAPolicy
from .clock import utcnow
from .ref_cache import RefCache

# The last 20% of an SLA window counts as "at risk" rather than a flat
# minute threshold — this scales correctly whether the target is a 30
# minute window or an 8 hour one.
_AT_RISK_FRACTION = 0.2


def _fetch_policies() -> List[SLAPolicy]:
    return list(SLAPolicy.select().where(SLAPolicy.is_enabled == True).order_by(SLAPolicy.id.desc()))


# compute_sla_status (and the equivalent loop in background_tasks.py) calls
# match_policy once per conversation, so an uncached query here turns into
# one SLAPolicy scan per conversation in the list — this table is small and
# rarely written (only via routes/admin/sla.py, which calls
# invalidate_policy_cache() on every write), so it's a good RefCache target.
_policy_cache = RefCache("sla_policies", _fetch_policies)


def policies_configured() -> bool:
    """True if any SLA policy is enabled — lets callers skip SLA work
    entirely on instances that don't use the feature."""
    return len(_policy_cache.get()) > 0


def invalidate_policy_cache() -> None:
    _policy_cache.invalidate()


def match_policy(department_id: Optional[int], priority: Optional[str]) -> Optional[SLAPolicy]:
    """Pick the most specific enabled policy applicable to this combination.

    Specificity: department+priority match > department-only > priority-only
    > fully-generic (department=None, priority=None) default policy. Ties are
    broken by most recently created policy.
    """
    best = None
    best_score = -1
    for p in _policy_cache.get():
        if p.department_id is not None and p.department_id != department_id:
            continue
        if p.priority is not None and p.priority != priority:
            continue
        score = (2 if p.department_id is not None else 0) + (1 if p.priority is not None else 0)
        if score > best_score:
            best = p
            best_score = score
    return best


def match_policy_for_conversation(conv: Conversation) -> Optional[SLAPolicy]:
    """Like match_policy, but checks Conversation.sla_policy_override first —
    set by an automation rule's "set_sla_policy" action to pin one
    conversation to a specific policy regardless of its department/priority.
    Falls back to the normal department/priority match if no override is
    set, or if the override has since been disabled.
    """
    override = conv.sla_policy_override
    if override is not None and override.is_enabled:
        return override
    return match_policy(getattr(conv, "department_id", None), getattr(conv, "priority", "normal"))


def _leg_status(target_minutes: Optional[int], created_at, done_at) -> Optional[str]:
    """Status of a single SLA leg (first-response or resolution).

    None means the matched policy doesn't define a target for this leg.
    """
    if target_minutes is None:
        return None
    deadline = created_at + timedelta(minutes=target_minutes)
    if done_at is not None:
        return "met" if done_at <= deadline else "breached"
    now = utcnow()
    if now > deadline:
        return "breached"
    at_risk_start = deadline - timedelta(minutes=target_minutes * _AT_RISK_FRACTION)
    return "at_risk" if now >= at_risk_start else "ok"


def compute_sla_status(conv: Conversation) -> Optional[dict]:
    """Live SLA status for a conversation, or None if no policy applies.

    Purely a read-side computation for display — never persists anything.
    The sla_*_breached booleans on Conversation exist only so the background
    loop (main.py:_sla_check_loop) can dedup the breach webhook; they're not
    read here, so this always reflects current reality even if the loop
    hasn't run yet.
    """
    policy = match_policy_for_conversation(conv)
    if policy is None:
        return None
    first_response = _leg_status(
        policy.first_response_minutes, conv.created_at, getattr(conv, "first_response_at", None)
    )
    resolution = _leg_status(
        policy.resolution_minutes, conv.created_at, getattr(conv, "closed_at", None)
    )
    legs = [s for s in (first_response, resolution) if s is not None]
    if not legs:
        overall = None
    elif "breached" in legs:
        overall = "breached"
    elif "at_risk" in legs:
        overall = "at_risk"
    elif all(s == "met" for s in legs):
        overall = "met"
    else:
        overall = "ok"
    return {
        "policy_id": policy.id,
        "policy_name": policy.name,
        "first_response": first_response,
        "resolution": resolution,
        "overall": overall,
    }
