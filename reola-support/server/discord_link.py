"""Discord account linking: proves that whoever runs the /link slash
command in Discord is the same person logged into a given agent's
admin-panel session — without a Discord OAuth flow.

The agent generates a short-lived, single-use code from their Profile page
(which requires an authenticated panel session to reach) and reads it there;
running `/link code:<code>` in the guild consumes it and stamps that
Discord user's id onto the agent's account. Anyone who could see the code
would already need panel access to that account, so the code itself is the
only secret — Discord's own signed interaction guarantees the id being
stamped is the real caller's, not something they can spoof by typing an ID.
"""
from __future__ import annotations
import secrets
from datetime import timedelta

from .database import Agent, DiscordLinkCode
from .clock import utcnow

_CODE_TTL = timedelta(minutes=10)


def generate_link_code(agent: Agent) -> str:
    """One active code per agent — generating a new one invalidates any
    earlier unused code for the same account."""
    DiscordLinkCode.delete().where(DiscordLinkCode.agent == agent).execute()
    code = "-".join(secrets.token_hex(2).upper() for _ in range(2))  # e.g. "A1B2-C3D4"
    DiscordLinkCode.create(agent=agent, code=code)
    return code


def consume_link_code(code: str) -> Agent | None:
    """Single-use: the row is deleted whether or not it turns out to be
    expired, so a leaked/guessed code can't be retried."""
    row = DiscordLinkCode.get_or_none(DiscordLinkCode.code == (code or "").strip().upper())
    if row is None:
        return None
    agent = row.agent
    created_at = row.created_at
    DiscordLinkCode.delete().where(DiscordLinkCode.id == row.id).execute()
    if utcnow() - created_at > _CODE_TTL:
        return None
    return agent
