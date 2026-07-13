"""Team membership + round-robin auto-assignment.

Kept deliberately separate from Department (the existing routing/SLA
dimension): a team can span several departments, so server/sla.py and
department_cache need zero changes. Conversation.team is independent of
Conversation.assigned_to (personal) — automatic team routing happens
exclusively through the automation engine's assign_team action (see
automation_actions.py), not a hardcoded department->team link.
"""
from __future__ import annotations
from typing import Dict, List, Optional

from .database import Team, TeamMember, Agent
from .ref_cache import RefCache
from .ws_manager import manager
from . import agent_routing


def _fetch_rosters() -> Dict[int, List[int]]:
    """{team_id: [agent_id, ...]} for enabled teams, in stable membership
    (insertion) order — round-robin needs a fixed order to walk."""
    rosters: Dict[int, List[int]] = {}
    rows = (TeamMember.select(TeamMember.team, TeamMember.agent)
            .join(Team)
            .where(Team.is_enabled == True)
            .order_by(TeamMember.id))
    for r in rows:
        rosters.setdefault(r.team_id, []).append(r.agent_id)
    return rosters


_cache: RefCache = RefCache("team_rosters", _fetch_rosters)


def roster(team_id: int) -> List[int]:
    return _cache.get().get(team_id, [])


def invalidate() -> None:
    _cache.invalidate()


def auto_assign(team_id: int, *, strategy: str = "round_robin",
                 required_skill_ids: Optional[List[int]] = None) -> Optional[Agent]:
    """Picks one eligible team member to assign a conversation to. Eligible
    means: on the roster, active, currently online (ws_manager's live truth,
    not the Agent.is_online DB mirror, to avoid routing to an agent who's
    actually unreachable after an unclean disconnect), on-shift per their own
    WorkSchedule (agents with none configured always pass — see
    work_schedule.py), and — when required_skill_ids is given — tagged with
    every one of those skills (see agent_routing.py / AgentSkill).

    strategy="round_robin" (default): next eligible member after
    Team.last_assigned_agent in roster order, wrapping around — falls back to
    the start of the roster if the cursor agent left it. The cursor is
    persisted on Team.last_assigned_agent (not in-process memory) so it
    survives restarts and stays correct across multiple workers.

    strategy="least_loaded": the eligible member with the fewest currently
    open (non-closed) assigned conversations — no cursor semantics, but the
    cursor is still advanced to the chosen agent so a later switch back to
    round_robin continues sensibly from there.

    Returns None if nobody is eligible — the caller leaves the conversation
    team-owned but unassigned, still useful for a team queue view.
    """
    agent_ids = roster(team_id)
    if not agent_ids:
        return None

    team = Team.get_or_none(Team.id == team_id)
    if not team:
        return None

    eligible_ids = {a.id for a in agent_routing.eligible_agents(agent_ids, required_skill_ids=required_skill_ids)}
    if not eligible_ids:
        return None

    if strategy == "least_loaded":
        pool = [a for a in Agent.select().where(Agent.id.in_(eligible_ids))]
        chosen = agent_routing.pick_least_loaded(pool)
    else:
        eligible = {a.id: a for a in Agent.select().where(Agent.id.in_(eligible_ids))}
        start = 0
        cursor_id = team.last_assigned_agent_id
        if cursor_id in agent_ids:
            start = agent_ids.index(cursor_id) + 1
        n = len(agent_ids)
        chosen = None
        for offset in range(n):
            aid = agent_ids[(start + offset) % n]
            if aid in eligible:
                chosen = eligible[aid]
                break

    if chosen is None:
        return None

    team.last_assigned_agent = chosen
    team.save()
    return chosen
