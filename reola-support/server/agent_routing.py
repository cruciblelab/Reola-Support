"""Shared "pick the best agent" core used by both team-based routing
(teams.auto_assign) and skill-based routing (automation_actions.py's
assign_by_skill action) — kept in one place so the eligibility rules
(active, online, on-shift, has every required skill) and the two selection
strategies (round-robin, least-loaded) are never duplicated or drift apart
between the two call sites.
"""
from __future__ import annotations
from typing import Dict, Iterable, List, Optional

from .database import Agent, AgentSkill, Conversation
from .ws_manager import manager
from . import work_schedule


def agent_skill_ids(agent_id: int) -> set:
    return {row.tag_id for row in AgentSkill.select(AgentSkill.tag).where(AgentSkill.agent_id == agent_id)}


def set_agent_skills(agent_id: int, tag_ids: Iterable[int]) -> None:
    """Replaces an agent's whole skill set with tag_ids (idempotent full
    overwrite — simpler and safer for an admin-facing multi-select than a
    diff, and skill sets are small enough that this is never a real cost)."""
    AgentSkill.delete().where(AgentSkill.agent_id == agent_id).execute()
    for tag_id in set(tag_ids):
        AgentSkill.create(agent_id=agent_id, tag_id=tag_id)


def _open_conversation_counts(agent_ids: List[int]) -> Dict[int, int]:
    """{agent_id: currently-open conversation count} — the load signal for
    the least_loaded strategy. "Open" mirrors what the admin inbox counts as
    an agent's active queue: assigned and not yet closed."""
    counts = {aid: 0 for aid in agent_ids}
    for row in (Conversation
                .select(Conversation.assigned_to)
                .where(Conversation.assigned_to.in_(agent_ids), Conversation.status != "closed")):
        counts[row.assigned_to_id] = counts.get(row.assigned_to_id, 0) + 1
    return counts


def eligible_agents(candidate_ids: List[int], *, required_skill_ids: Optional[List[int]] = None) -> List[Agent]:
    """candidate_ids filtered down to: active, currently online (live
    ws_manager truth, not the DB mirror — see teams.auto_assign's own
    docstring for why), on-shift per their own WorkSchedule (agents with no
    configured schedule always pass), and — when given — holding every
    required skill tag. Order is NOT guaranteed to match candidate_ids;
    callers needing a stable order (round-robin) must re-derive it."""
    if not candidate_ids:
        return []
    online = set(manager.online_agents())
    required = set(required_skill_ids or [])
    out = []
    for agent in Agent.select().where(Agent.id.in_(candidate_ids), Agent.is_active == True):
        if agent.id not in online:
            continue
        if not work_schedule.agent_on_shift(agent.id):
            continue
        if required and not required.issubset(agent_skill_ids(agent.id)):
            continue
        out.append(agent)
    return out


def pick_least_loaded(agents: List[Agent]) -> Optional[Agent]:
    """The eligible agent with the fewest open conversations; ties broken by
    agent id for determinism (arbitrary but stable, so repeated calls with an
    unchanged load distribution don't flap between equally-loaded agents)."""
    if not agents:
        return None
    counts = _open_conversation_counts([a.id for a in agents])
    return min(agents, key=lambda a: (counts.get(a.id, 0), a.id))
