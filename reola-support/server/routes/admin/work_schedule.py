"""Work schedule view/edit."""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, WorkSchedule
from ...auth import get_current_agent, require_permission
from ._base import router
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/schedule/{agent_id}")
def get_schedule(agent_id: int, agent: Agent = Depends(get_current_agent)):
    target = Agent.get_or_none(Agent.id == agent_id)
    if not target:
        raise HTTPException(404, "Agent not found")
    sched, _ = WorkSchedule.get_or_create(agent=target)
    return {
        "agent_id": agent_id,
        "schedule_json": sched.schedule_json,
        "timezone": sched.timezone,
    }


@router.put("/schedule/{agent_id}")
def update_schedule(agent_id: int, req: ScheduleUpdate, agent: Agent = Depends(require_permission("manage_schedule"))):
    target = Agent.get_or_none(Agent.id == agent_id)
    if not target:
        raise HTTPException(404, "Agent not found")
    sched, _ = WorkSchedule.get_or_create(agent=target)
    WorkSchedule.update(
        schedule_json=req.schedule_json,
        timezone=req.timezone
    ).where(WorkSchedule.id == sched.id).execute()
    return {"ok": True}
