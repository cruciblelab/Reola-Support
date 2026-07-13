"""Web Push self-service routes.
Self-service like /profile (any logged-in agent manages their own
subscriptions, no manage_* permission needed): a subscription is a personal
device preference, not an administrative action, so nothing here is
audit-logged, consistent with /profile.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent, PushSubscription
from ...auth import get_current_agent
from ... import web_push as web_push_engine
from ._base import router
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/web-push/vapid-public-key")
def get_vapid_public_key(agent: Agent = Depends(get_current_agent)):
    return {"public_key": web_push_engine.vapid_public_key()}


@router.get("/web-push/subscriptions")
def list_subscriptions(agent: Agent = Depends(get_current_agent)):
    return [
        {"id": s.id, "user_agent": s.user_agent, "created_at": s.created_at.isoformat()}
        for s in PushSubscription.select().where(PushSubscription.agent == agent.id)
    ]


@router.post("/web-push/subscribe")
def subscribe(req: PushSubscribeRequest, agent: Agent = Depends(get_current_agent)):
    (PushSubscription.insert(
        agent=agent.id, endpoint=req.endpoint, p256dh=req.keys.p256dh,
        auth=req.keys.auth, user_agent=req.user_agent,
    ).on_conflict(
        conflict_target=[PushSubscription.endpoint],
        update={
            PushSubscription.agent: agent.id,
            PushSubscription.p256dh: req.keys.p256dh,
            PushSubscription.auth: req.keys.auth,
            PushSubscription.user_agent: req.user_agent,
        },
    ).execute())
    return {"ok": True}


@router.delete("/web-push/subscribe")
def unsubscribe(req: PushUnsubscribeRequest, agent: Agent = Depends(get_current_agent)):
    # Scoped to the current agent's own rows -- can't unsubscribe someone
    # else's device even by guessing/replaying an endpoint URL.
    PushSubscription.delete().where(
        (PushSubscription.endpoint == req.endpoint) & (PushSubscription.agent == agent.id)
    ).execute()
    return {"ok": True}


@router.post("/web-push/test")
def send_test(agent: Agent = Depends(get_current_agent)):
    if not PushSubscription.select().where(PushSubscription.agent == agent.id).exists():
        raise HTTPException(400, "No push subscriptions registered on this device yet.")
    sent = web_push_engine.notify_agent(
        agent.id, "Test notification",
        "Push notifications are working correctly.",
    )
    if not sent:
        raise HTTPException(502, "Delivery failed for every registered device — it may have expired; try re-enabling.")
    return {"ok": True, "sent": sent}
