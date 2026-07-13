"""First-login onboarding checklist: a small set of "have you done this yet"
steps computed from real DB state. Dismissible independently of completion —
once dismissed, GET /api/admin/onboarding still reports real progress, but
the admin UI's dashboard card hides itself until re-shown.
"""
from __future__ import annotations
from .database import Setting
from .clock import utcnow

_DISMISS_KEY = "onboarding_dismissed"


def _step_channel_connected() -> bool:
    from . import telegram_channel
    from . import discord_channel
    from .channels import whatsapp, messenger, instagram, line
    from .channels import email as email_channel
    return any([
        bool(telegram_channel.bot_token()),
        bool(whatsapp.access_token()),
        bool(messenger.access_token()),
        bool(instagram.access_token()),
        bool(line.access_token()),
        bool(email_channel.username()) and bool(email_channel.imap_host()),
        bool(discord_channel.bot_token()) and bool(discord_channel.guild_id()),
    ])


def _step_team_invited() -> bool:
    from .database import Agent
    return Agent.select().count() > 1


def _step_widget_customized() -> bool:
    return Setting.get_or_none(Setting.key == "widget_color") is not None


def _step_work_hours_set() -> bool:
    from .database import WorkSchedule
    return WorkSchedule.select().exists()


def _step_automation_tried() -> bool:
    from .database import AutomationRule
    return AutomationRule.select().exists()


def _step_canned_response_added() -> bool:
    from .database import CannedResponse
    return CannedResponse.select().exists()


# "action" is the literal JS run when the admin clicks the step in the UI —
# a page navigation for full pages, a modal-opener call for the two settings
# that live in a modal rather than a nav page (Agents, Canned Replies).
STEPS = [
    {
        "key": "connect_channel",
        "title": "Connect a messaging channel",
        "description": "Link Telegram, WhatsApp, Email, or another channel so messages from there land in this inbox too.",
        "action": "showPage('telegram')",
        "check": _step_channel_connected,
    },
    {
        "key": "invite_team",
        "title": "Invite your team",
        "description": "Add the other agents who'll be answering conversations alongside you.",
        "action": "openAgentsModal()",
        "check": _step_team_invited,
    },
    {
        "key": "customize_widget",
        "title": "Customize your chat widget",
        "description": "Set your brand color, welcome message, and icon so the widget matches your site.",
        "action": "showPage('settings')",
        "check": _step_widget_customized,
    },
    {
        "key": "set_work_hours",
        "title": "Set your work hours",
        "description": "Let visitors know when you're online so the widget can show the right offline message.",
        "action": "showPage('schedule')",
        "check": _step_work_hours_set,
    },
    {
        "key": "try_automation",
        "title": "Create an automation rule",
        "description": "Automatically tag, route, or reply to conversations that match a condition you set.",
        "action": "showPage('automation')",
        "check": _step_automation_tried,
    },
    {
        "key": "add_canned_response",
        "title": "Add a canned response",
        "description": "Save a reusable reply for a question you answer often.",
        "action": "openCannedModal()",
        "check": _step_canned_response_added,
    },
]


def status() -> dict:
    steps = []
    done_count = 0
    for s in STEPS:
        done = bool(s["check"]())
        if done:
            done_count += 1
        steps.append({
            "key": s["key"],
            "title": s["title"],
            "description": s["description"],
            "action": s["action"],
            "done": done,
        })
    dismissed = Setting.get_or_none(Setting.key == _DISMISS_KEY) is not None
    return {
        "steps": steps,
        "done_count": done_count,
        "total": len(steps),
        "complete": done_count == len(steps),
        "dismissed": dismissed,
    }


def dismiss() -> None:
    (Setting.insert(key=_DISMISS_KEY, value="1", updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key], update={Setting.value: "1", Setting.updated_at: utcnow()})
     .execute())
