"""Team CRUD + membership + manual team assignment. Roster cache + round-robin auto-assign logic lives in
server/teams.py; this module is the HTTP surface over it.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...clock import utcnow
from ...database import Agent, Team, TeamMember, Conversation, Message
from ...auth import get_current_agent, require_permission
from ...ws_manager import manager
from ... import teams as teams_svc
from ._base import router, _audit, _msg_dict
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/teams")
def list_teams(agent: Agent = Depends(get_current_agent)):
    """Open to any authenticated agent, not just manage_teams holders —
    mirrors list_departments() in departments.py. The team-select dropdown
    in every agent's chat header (populated via loadTeams() at boot) needs
    this regardless of who's logged in; only mutations below are
    permission-gated."""
    out = []
    for t in Team.select().order_by(Team.name):
        member_count = TeamMember.select().where(TeamMember.team == t).count()
        out.append({
            "id": t.id, "name": t.name, "description": t.description, "color": t.color,
            "is_enabled": t.is_enabled, "member_count": member_count,
            "created_at": t.created_at.isoformat(),
        })
    return out


@router.post("/teams")
def create_team(req: TeamCreate, admin: Agent = Depends(require_permission("manage_teams"))):
    if Team.get_or_none(Team.name == req.name):
        raise HTTPException(400, "A team with this name already exists")
    t = Team.create(name=req.name, description=req.description, color=req.color)
    teams_svc.invalidate()
    _audit(admin.display_name or admin.username, "team_create", "team", t.id, req.name)
    return {"id": t.id, "name": t.name}


@router.patch("/teams/{team_id}")
def update_team(team_id: int, req: TeamUpdate, admin: Agent = Depends(require_permission("manage_teams"))):
    t = Team.get_or_none(Team.id == team_id)
    if not t:
        raise HTTPException(404, "Team not found")
    updates = {}
    if req.name is not None: updates["name"] = req.name
    if req.description is not None: updates["description"] = req.description
    if req.color is not None: updates["color"] = req.color
    if req.is_enabled is not None: updates["is_enabled"] = req.is_enabled
    if updates:
        Team.update(**updates).where(Team.id == team_id).execute()
        teams_svc.invalidate()
    return {"ok": True}


@router.delete("/teams/{team_id}")
def delete_team(team_id: int, admin: Agent = Depends(require_permission("manage_teams"))):
    Team.delete().where(Team.id == team_id).execute()
    teams_svc.invalidate()
    return {"ok": True}


@router.get("/teams/{team_id}/members")
def list_team_members(team_id: int, agent: Agent = Depends(get_current_agent)):
    rows = (TeamMember.select(TeamMember, Agent)
            .join(Agent)
            .where(TeamMember.team == team_id)
            .order_by(TeamMember.id))
    return [
        {"agent_id": r.agent.id, "username": r.agent.username, "display_name": r.agent.display_name}
        for r in rows
    ]


@router.post("/teams/{team_id}/members")
def add_team_member(team_id: int, req: TeamMemberAdd, admin: Agent = Depends(require_permission("manage_teams"))):
    team = Team.get_or_none(Team.id == team_id)
    if not team:
        raise HTTPException(404, "Team not found")
    agent = Agent.get_or_none(Agent.id == req.agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    TeamMember.get_or_create(team=team, agent=agent)
    teams_svc.invalidate()
    return {"ok": True}


@router.delete("/teams/{team_id}/members/{agent_id}")
def remove_team_member(team_id: int, agent_id: int, admin: Agent = Depends(require_permission("manage_teams"))):
    TeamMember.delete().where(TeamMember.team_id == team_id, TeamMember.agent_id == agent_id).execute()
    teams_svc.invalidate()
    return {"ok": True}


@router.post("/conversations/{conv_id}/assign-team")
async def assign_conversation_team(conv_id: int, req: AssignTeamRequest,
                                    agent_caller: Agent = Depends(get_current_agent)):
    """Open to any authenticated agent, not just manage_teams holders — mirrors
    set_conv_department() in conversations.py. Routing a conversation to a team
    while handling it is a routine chat action, distinct from the
    higher-privilege act of creating/editing teams themselves (gated above)."""
    conv = Conversation.get_or_none(Conversation.id == conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    team = Team.get_or_none(Team.id == req.team_id)
    if not team:
        raise HTTPException(404, "Team not found")

    update_fields = {"team": team, "updated_at": utcnow()}
    agent = teams_svc.auto_assign(team.id)
    if agent:
        update_fields["assigned_to"] = agent
        update_fields["status"] = "assigned"
    Conversation.update(**update_fields).where(Conversation.id == conv.id).execute()
    _audit(agent_caller.display_name or agent_caller.username, "assign_team", "conversation", conv.id, team.name)

    if agent:
        sys_msg = Message.create(
            conversation=conv,
            sender_type="system",
            sender_name="System",
            content=f"{agent.display_name or agent.username} took over the conversation.",
        )
        notify = {
            "type": "conversation_assigned",
            "conversation_id": conv.id,
            "agent": {"id": agent.id, "username": agent.username, "display_name": agent.display_name},
            "message": _msg_dict(sys_msg),
        }
        await manager.send_to_visitor(conv.visitor_id, {"type": "message", "message": _msg_dict(sys_msg)})
        await manager.broadcast_to_agents(notify)
    return {"ok": True, "team_id": team.id, "assigned_agent_id": agent.id if agent else None}
