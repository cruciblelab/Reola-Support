"""Aggregated cross-feature reporting — conversations-per-team, automation
rule hit counts, contact growth, and SLA compliance rollups. Read-only, no
mutating endpoints. Deliberately separate from insights.py's /stats and
/stats/detailed (which predate Team/AutomationRule/Contact existing at all).
"""
from __future__ import annotations
from datetime import timedelta
from typing import Optional

from fastapi import Depends

from ...clock import utcnow
from ...database import Agent, Conversation, Team, Contact, AutomationRule
from ...auth import require_permission
from ... import sla as sla_module
from ._base import router


@router.get("/analytics/overview")
def analytics_overview(days: int = 30,
                        admin: Agent = Depends(require_permission("view_analytics"))):
    days = max(1, min(365, days))
    cutoff = utcnow() - timedelta(days=days)
    period_convs = list(Conversation.select().where(Conversation.created_at >= cutoff))

    # Conversations per team
    teams_by_id = {t.id: t for t in Team.select()}
    team_counts: dict[Optional[int], int] = {}
    for conv in period_convs:
        team_counts[conv.team_id] = team_counts.get(conv.team_id, 0) + 1
    conversations_per_team = sorted([
        {
            "team_id": tid,
            "team_name": teams_by_id[tid].name if tid in teams_by_id else "Unassigned",
            "count": count,
        }
        for tid, count in team_counts.items()
    ], key=lambda x: -x["count"])

    # Automation rule hit counts — match_count is a running all-time total
    # (no timestamp dimension to filter by), not scoped to `days`.
    automation_rule_hits = [
        {"rule_id": r.id, "rule_name": r.name, "is_enabled": r.is_enabled, "match_count": r.match_count}
        for r in AutomationRule.select().order_by(AutomationRule.match_count.desc())
    ]

    # Contact growth over the period, daily buckets (mirrors insights.py's
    # daily_conversations pattern). Merged-away contacts are excluded since
    # they're not "new" — they're a soft-merge artifact of an existing one.
    period_contacts = list(
        Contact.select().where(Contact.created_at >= cutoff, Contact.merged_into.is_null())
    )
    daily: dict[str, int] = {}
    for i in range(days):
        d = (utcnow() - timedelta(days=i)).date()
        daily[str(d)] = 0
    for c in period_contacts:
        day_str = c.created_at.date().isoformat()
        if day_str in daily:
            daily[day_str] += 1
    contact_growth = [{"date": k, "count": v} for k, v in sorted(daily.items())]
    total_contacts = Contact.select().where(Contact.merged_into.is_null()).count()

    # SLA compliance rollup: of the period's conversations that an SLA policy
    # actually applies to (match_policy_for_conversation, override-aware),
    # how many have breached either leg. Uses the same dedup booleans the
    # background breach loop maintains, so this always agrees with the
    # webhooks that already fired.
    sla_eligible = [c for c in period_convs if sla_module.match_policy_for_conversation(c) is not None]
    first_response_breached = sum(1 for c in sla_eligible if c.sla_first_response_breached)
    resolution_breached = sum(1 for c in sla_eligible if c.sla_resolution_breached)
    any_breach = sum(1 for c in sla_eligible if c.sla_first_response_breached or c.sla_resolution_breached)
    applicable = len(sla_eligible)
    compliance_rate = round(((applicable - any_breach) / applicable) * 100, 1) if applicable else None

    return {
        "days": days,
        "conversations_per_team": conversations_per_team,
        "automation_rule_hits": automation_rule_hits,
        "contact_growth": contact_growth,
        "total_contacts": total_contacts,
        "sla_compliance": {
            "applicable": applicable,
            "first_response_breached": first_response_breached,
            "resolution_breached": resolution_breached,
            "any_breach": any_breach,
            "compliance_rate_pct": compliance_rate,
        },
    }
