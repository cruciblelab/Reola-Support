"""Side-effecting executor for matched AutomationRule actions. Split from
automation_engine.py so the evaluator itself stays a pure, unit-testable
function — this module is the only one that touches the DB, websockets and
webhook senders.

Actions are split into reply-producing (auto_reply, which competes with
BotRule/AI auto-reply — only fires if neither already replied) and
everything else (assign/tag/set-field/webhook/escalate, which never compete
with anything and always run when their rule matched).
"""
from __future__ import annotations
import asyncio
import html
from typing import Dict, List, Optional

from .clock import utcnow
from .database import (
    Conversation, Agent, Department, Team, Tag, ConversationTag, WebhookConfig, SLAPolicy,
    AutomationRule,
)
from . import teams, emailer, agent_routing
from .config import config
from .ws_manager import manager
from .webhook_sender import fire_event, fire_event_single


def _config_base_url() -> str:
    """This instance's own public base URL, for the unsubscribe link inside
    a send_campaign_email action's outbound mail. Same precedence as
    routes/admin/email.py:_admin_origin's first branch, minus the
    request-header fallback — there's no Request object here (called from
    routes/chat.py's WS handler and the time-based background loop alike)."""
    if config.site.domain:
        return f"https://{config.site.domain}"
    return ""


async def run_actions(conv: Conversation, matched: List[dict], *, reply_already_sent: bool) -> Optional[dict]:
    """Applies every non-reply action from every matched rule's action list
    against conv, batched into one Conversation.update() + one
    automation_applied broadcast. Returns an {"text": ..., "rule_id": ...,
    "rule_name": ...} dict for the first auto_reply action found (if any
    matched and reply_already_sent is False) for the caller to actually
    send — this module never creates a Message itself, since routes/chat.py
    already owns that pattern (see _bot_rule_reply) for both channels it
    serves (website WS + Telegram).
    """
    if matched:
        rule_ids = [rule["id"] for rule in matched]
        AutomationRule.update(match_count=AutomationRule.match_count + 1).where(
            AutomationRule.id.in_(rule_ids)
        ).execute()

    update_fields: Dict[str, object] = {}
    applied: List[dict] = []
    reply: Optional[dict] = None
    assigned_agent: Optional[Agent] = None

    for rule in matched:
        for action in rule.get("actions", []):
            atype = action.get("type")

            if atype == "auto_reply":
                if reply is None and not reply_already_sent:
                    text = str(action.get("text", "")).strip()
                    if text:
                        reply = {"text": text, "rule_id": rule["id"], "rule_name": rule["name"]}
                continue

            if atype == "assign_agent":
                agent = Agent.get_or_none(Agent.id == action.get("agent_id"))
                if agent:
                    assigned_agent = agent
                    update_fields["assigned_to"] = agent
                    update_fields["status"] = "assigned"

            elif atype == "assign_team":
                team = Team.get_or_none(Team.id == action.get("team_id"))
                if team:
                    update_fields["team"] = team
                    # Advanced routing (Faz 5.2): a team's assignment can
                    # optionally pick the least-loaded eligible member instead
                    # of plain round-robin, and/or require specific skill
                    # tags (see agent_routing.py) — both default off so
                    # existing rules keep their exact prior behavior.
                    strategy = action.get("strategy") or "round_robin"
                    required_skill_ids = action.get("required_skill_ids") or None
                    agent = teams.auto_assign(team.id, strategy=strategy, required_skill_ids=required_skill_ids)
                    if agent:
                        assigned_agent = agent
                        update_fields["assigned_to"] = agent
                        update_fields["status"] = "assigned"

            elif atype == "assign_by_skill":
                # Skill-based routing with no team involved: pick the
                # least-loaded active, online, on-shift agent (optionally
                # scoped to one department) who holds every required skill
                # tag. No round-robin cursor exists at this granularity, so
                # least-loaded is the only strategy — see agent_routing.py.
                skill_tag_ids = [int(x) for x in (action.get("skill_tag_ids") or []) if str(x).lstrip("-").isdigit()]
                if skill_tag_ids:
                    candidates = Agent.select(Agent.id).where(Agent.is_active == True)
                    dept_id = action.get("department_id")
                    if dept_id:
                        candidates = candidates.where(Agent.department_id == dept_id)
                    eligible = agent_routing.eligible_agents(
                        [a.id for a in candidates], required_skill_ids=skill_tag_ids)
                    agent = agent_routing.pick_least_loaded(eligible)
                    if agent:
                        assigned_agent = agent
                        update_fields["assigned_to"] = agent
                        update_fields["status"] = "assigned"

            elif atype == "set_department":
                dept = Department.get_or_none(Department.id == action.get("department_id"))
                if dept:
                    update_fields["department"] = dept

            elif atype == "set_priority":
                value = action.get("value")
                if value in ("low", "normal", "high"):
                    update_fields["priority"] = value

            elif atype == "escalate":
                update_fields["priority"] = "high"

            elif atype == "add_tag":
                tag = Tag.get_or_none(Tag.id == action.get("tag_id"))
                if tag:
                    ConversationTag.get_or_create(conversation=conv, tag=tag)

            elif atype == "set_sla_policy":
                policy = SLAPolicy.get_or_none(SLAPolicy.id == action.get("policy_id"))
                if policy:
                    update_fields["sla_policy_override"] = policy

            elif atype == "send_campaign_email":
                # Targets Contact.email (resolved cross-channel identity), not
                # the raw visitor_email — campaign sends only ever reach an
                # address that's both on the opt-in EmailContact list AND
                # verified (require_verified=True below), exactly like the
                # existing manual broadcast in routes/admin/email.py:
                # send_broadcast. No new consent-checking logic needed —
                # emailer.send() already enforces the whole opt-in chain.
                contact = conv.contact
                to_email = (contact.email if contact else "") or conv.visitor_email
                subject_raw = str(action.get("subject", "")).strip()
                body_raw = str(action.get("body_text", "")).strip()
                if to_email and subject_raw and body_raw:
                    name = (contact.name if contact else "") or conv.visitor_name
                    rcpt_subject = emailer.personalize(subject_raw, name)
                    rcpt_text = emailer.personalize(body_raw, name)
                    rcpt_html = "<p>" + "</p><p>".join(
                        html.escape(line) for line in rcpt_text.splitlines() if line.strip()
                    ) + "</p>"
                    await asyncio.to_thread(
                        emailer.send, to_email, rcpt_subject, rcpt_html,
                        text=rcpt_text, kind="campaign", category="advertisement",
                        sent_by=f"automation:{rule['name']}", require_verified=True,
                        base_url=_config_base_url(),
                    )

            elif atype == "send_webhook":
                hook = WebhookConfig.get_or_none(WebhookConfig.id == action.get("webhook_id"))
                if hook and hook.is_enabled:
                    await fire_event_single(hook, "automation_rule", {
                        "rule_id": rule["id"],
                        "rule_name": rule["name"],
                        "conversation_id": conv.id,
                        "visitor_id": conv.visitor_id,
                    })

            applied.append({"rule_id": rule["id"], "rule_name": rule["name"], "type": atype})

    if update_fields:
        update_fields["updated_at"] = utcnow()
        Conversation.update(**update_fields).where(Conversation.id == conv.id).execute()
        # Reflect the chosen agent back onto the in-memory conv object so
        # any caller-side post-processing in the same request sees it.
        if assigned_agent is not None:
            conv.assigned_to = assigned_agent
            conv.status = "assigned"
            asyncio.create_task(fire_event("agent_assigned", {
                "conversation_id": conv.id,
                "visitor_id": conv.visitor_id,
                "agent": {"id": assigned_agent.id, "username": assigned_agent.username,
                          "display_name": assigned_agent.display_name},
            }))

    if applied:
        await manager.broadcast_to_agents({
            "type": "automation_applied",
            "conversation_id": conv.id,
            "actions": applied,
        })

    return reply
