"""First-login onboarding checklist route. See server/onboarding.py for the
step catalog and detection logic."""
from __future__ import annotations
from fastapi import Depends

from ...database import Agent
from ...auth import get_current_agent
from ... import onboarding
from ._base import router


@router.get("/onboarding")
def get_onboarding_status(agent: Agent = Depends(get_current_agent)):
    return onboarding.status()


@router.post("/onboarding/dismiss")
def dismiss_onboarding(agent: Agent = Depends(get_current_agent)):
    onboarding.dismiss()
    return {"ok": True}
