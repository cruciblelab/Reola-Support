"""Package split of the former monolithic chat.py: one shared APIRouter
(`_base.router`) with routes registered across submodules by transport/
purpose — `rest.py` (offline-message/rating/greeting/schedule/ban-appeal),
`channels.py` (non-website inbound webhooks), `visitor_ws.py`/`agent_ws.py`
(the two WebSocket endpoints) — plus `replies.py`'s deferred reply senders
shared by the latter two.

Re-exports below are not cosmetic: several tests and `server/channels/email.py`
import this package and reach into these exact names directly (e.g.
`chat.visitor_ws(...)`, `chat._visitor_conv_locks`, `chat_routes.manager`,
`chat_routes._automation_reply(...)`, `chat_routes._process_inbound_message(...)`).
"""
from __future__ import annotations
from ._base import router, manager, _visitor_conv_locks
from . import rest  # noqa: F401  (registers REST routes on import)
from .channels import _process_inbound_message  # also registers channel-webhook routes
from . import discord_interactions  # noqa: F401  (registers the signed Discord Interactions route)
from .replies import _automation_reply
from .visitor_ws import visitor_ws
from .agent_ws import agent_ws

__all__ = [
    "router",
    "visitor_ws",
    "agent_ws",
    "_visitor_conv_locks",
    "manager",
    "_automation_reply",
    "_process_inbound_message",
]
