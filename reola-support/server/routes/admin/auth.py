from __future__ import annotations
import csv
import io
import json
from datetime import datetime, timedelta
from ...clock import utcnow
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any, List

try:
    import openpyxl
    _HAS_OPENPYXL = True
except ImportError:
    _HAS_OPENPYXL = False
from ...database import (
    Department, Agent, Conversation, Message, CannedResponse,
    Tag, ConversationTag, BlacklistedIP, BanAppeal, Rating, WorkSchedule, Bot, BotRule, Setting,
    Note, WebhookConfig, VisitorPageView, VisitorField, AuditLog, OfflineMessage,
    Form, FormField, FormSubmission, CustomRole,
)
from ... import bot_matcher
from ... import discord_link
from ... import agent_routing
from ...webhook_sender import fire_event
from ...auth import (
    hash_password, verify_password, create_token,
    get_current_agent, require_admin, require_permission, verify_ws_token,
    agent_permissions, validate_password_strength, PERMISSIONS,
    check_login_rate, record_login_failure, reset_login_rate, _DUMMY_HASH,
    create_pending_2fa_token, decode_pending_2fa_token,
    generate_totp_secret, totp_uri, verify_totp_code,
    generate_backup_codes, hash_backup_codes, verify_and_consume_backup_code,
)
from ...ws_manager import manager
from ...config import config
from ... import seclog
from ... import fingerprint

from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


# ── Auth ──────────────────────────────────────────────────────────────────────

@router.post("/login")
def login(req: LoginRequest, request: Request):
    ip = seclog.client_ip(request)

    # App-level rate limit — checked before hitting the DB
    check_login_rate(ip, req.username)

    agent = Agent.get_or_none(Agent.username == req.username, Agent.is_active == True)

    # Always run bcrypt to prevent username enumeration via response time
    candidate_hash = agent.password_hash if agent else _DUMMY_HASH
    password_ok = verify_password(req.password, candidate_hash)

    if not agent or not password_ok:
        record_login_failure(ip, req.username)
        seclog.login_failed(ip, req.username)
        raise HTTPException(status_code=401, detail="Invalid username or password")

    seclog.login_ok(ip, req.username)

    if agent.totp_enabled:
        # Password verified, but 2FA is on for this account — hand back a
        # short-lived pending token instead of a real session. The client
        # exchanges it (plus the TOTP/backup code) at /login/2fa.
        # Fingerprint only after 2FA completes (in /login/2fa), so a thief
        # who has the password but not the code never registers a device.
        #
        # Deliberately NOT calling reset_login_rate here: /login/2fa reuses
        # this same ip+username rate-limit keyspace to throttle TOTP/backup
        # code guesses. If a correct password reset the counter every time,
        # an attacker who already knows the password could loop
        # login → (counter reset) → guess codes up to the limit → login
        # again → repeat, brute-forcing the second factor indefinitely. The
        # counter is only reset once authentication is FULLY complete — see
        # the non-2FA branch below and the success path in login_2fa().
        return {"requires_2fa": True, "pending_token": create_pending_2fa_token(agent.id)}

    reset_login_rate(ip, req.username)

    fingerprint.record_login_safe(agent, ip, request.headers.get("user-agent", ""))
    token = create_token(agent.id, agent.role)
    return {
        "token": token,
        "agent": {
            "id": agent.id,
            "username": agent.username,
            "display_name": agent.display_name,
            "role": agent.role,
            "permissions": sorted(agent_permissions(agent)),
        }
    }


@router.post("/login/2fa")
def login_2fa(req: Login2FARequest, request: Request):
    ip = seclog.client_ip(request)
    agent_id = decode_pending_2fa_token(req.pending_token)
    agent = Agent.get_or_none(Agent.id == agent_id, Agent.is_active == True)
    if not agent or not agent.totp_enabled:
        raise HTTPException(status_code=401, detail="Invalid 2FA session, please log in again")

    # Reuse the same rate-limit keyspace as password attempts so brute-forcing
    # the 6-digit code is throttled exactly the same way.
    check_login_rate(ip, agent.username)

    ok = verify_totp_code(agent.totp_secret, req.code) or verify_and_consume_backup_code(agent, req.code)
    if not ok:
        record_login_failure(ip, agent.username)
        raise HTTPException(status_code=401, detail="Invalid authentication code")

    reset_login_rate(ip, agent.username)
    seclog.login_ok(ip, agent.username)
    fingerprint.record_login_safe(agent, ip, request.headers.get("user-agent", ""))
    token = create_token(agent.id, agent.role)
    return {
        "token": token,
        "agent": {
            "id": agent.id,
            "username": agent.username,
            "display_name": agent.display_name,
            "role": agent.role,
            "permissions": sorted(agent_permissions(agent)),
        }
    }


@router.get("/me")
def get_me(agent: Agent = Depends(get_current_agent)):
    return {
        "id": agent.id,
        "username": agent.username,
        "display_name": agent.display_name,
        "role": agent.role,
        "permissions": sorted(agent_permissions(agent)),
        "totp_enabled": agent.totp_enabled,
    }


@router.get("/permissions")
def list_permissions(agent: Agent = Depends(get_current_agent)):
    return PERMISSIONS


# ── Agents (CRUD) ─────────────────────────────────────────────────────────────

@router.get("/agents")
def list_agents(agent: Agent = Depends(get_current_agent)):
    agents = Agent.select().order_by(Agent.created_at)
    roles_by_id = {r.id: r.key for r in CustomRole.select()}
    return [
        {
            "id": a.id,
            "username": a.username,
            "display_name": a.display_name,
            "role": a.role,
            # This agent's OWN individually-granted permissions only — feeds
            # the per-agent toggle grid. Anything inherited from a CustomRole
            # is deliberately excluded here so unchecking a role-granted box
            # doesn't misleadingly suggest it revokes access the role still
            # provides — see effective_permissions for the real total.
            "permissions": sorted(json.loads(a.permissions or "[]")),
            "effective_permissions": sorted(agent_permissions(a)),
            "custom_role_key": roles_by_id.get(a.custom_role_id),
            "is_active": a.is_active,
            "is_online": a.id in manager.online_agents(),
            "created_at": a.created_at.isoformat(),
            "department_id": getattr(a, "department_id", None),
            "skill_tag_ids": sorted(agent_routing.agent_skill_ids(a.id)),
        }
        for a in agents
    ]


class AgentSkillsUpdate(BaseModel):
    tag_ids: List[int] = []


@router.put("/agents/{agent_id}/skills")
def set_agent_skills(agent_id: int, req: AgentSkillsUpdate,
                      admin: Agent = Depends(require_permission("manage_agents"))):
    """Replaces agent_id's whole skill-tag set — the routing signal
    automation's assign_by_skill action and assign_team's required_skill_ids
    filter both match against (see agent_routing.py). Reuses the existing Tag
    model so admins manage one set of named labels, not a separate "skills"
    list."""
    a = Agent.get_or_none(Agent.id == agent_id)
    if not a:
        raise HTTPException(404, "User not found")
    valid_ids = {t.id for t in Tag.select(Tag.id).where(Tag.id.in_(req.tag_ids))}
    agent_routing.set_agent_skills(agent_id, valid_ids)
    _audit(admin.display_name or admin.username, "update_agent_skills", "agent", agent_id, a.username)
    return {"ok": True, "skill_tag_ids": sorted(valid_ids)}


def _resolve_custom_role_id(custom_role_key: str | None):
    """"" (or None) clears the assigned role; a real key must resolve to an
    existing CustomRole or the request is rejected outright — silently
    ignoring a typo'd key would leave the admin believing a role was
    assigned when it wasn't."""
    if not custom_role_key:
        return None
    role = CustomRole.get_or_none(CustomRole.key == custom_role_key)
    if not role:
        raise HTTPException(400, f"No such role: {custom_role_key!r}")
    return role.id


def _forbid_self_escalation(caller: Agent, role: str | None, perms: list | None, custom_role_key: str | None = None) -> None:
    """manage_agents lets its holder edit any agent's role/permissions. Without
    this check, a non-admin agent who only has manage_agents could still grant
    the admin role (or the manage_agents permission itself, which amounts to
    the same thing) to themselves or anyone else. Only a real admin may do
    either of those two things — including via a CustomRole that itself
    carries manage_agents, which would otherwise be the exact same
    escalation one level removed."""
    if caller.role == "admin":
        return
    if role == "admin":
        raise HTTPException(403, "Only an administrator can grant the admin role")
    if perms and "manage_agents" in perms:
        raise HTTPException(403, "Only an administrator can grant the manage_agents permission")
    if custom_role_key:
        cr = CustomRole.get_or_none(CustomRole.key == custom_role_key)
        if cr:
            try:
                if "manage_agents" in (json.loads(cr.permissions_json or "[]") or []):
                    raise HTTPException(403, "Only an administrator can assign a role that carries the manage_agents permission")
            except HTTPException:
                raise
            except Exception:
                pass


@router.post("/agents")
def create_agent(req: AgentCreate, admin: Agent = Depends(require_permission("manage_agents"))):
    if Agent.get_or_none(Agent.username == req.username):
        raise HTTPException(400, "This username is already taken")
    pw_err = validate_password_strength(req.password)
    if pw_err:
        raise HTTPException(400, pw_err)
    role = req.role if req.role in ("admin", "agent") else "agent"
    perms = req.permissions or []
    _forbid_self_escalation(admin, role, perms, req.custom_role_key)
    custom_role_id = _resolve_custom_role_id(req.custom_role_key)
    a = Agent.create(
        username=req.username,
        password_hash=hash_password(req.password),
        display_name=req.display_name or req.username,
        role=role,
        permissions=json.dumps(perms),
        custom_role=custom_role_id,
    )
    _audit(admin.display_name or admin.username, "create_agent", "agent", a.id, req.username)
    return {"id": a.id, "username": a.username, "role": a.role}


@router.patch("/agents/{agent_id}")
def update_agent(agent_id: int, req: AgentUpdate, admin: Agent = Depends(require_permission("manage_agents"))):
    a = Agent.get_or_none(Agent.id == agent_id)
    if not a:
        raise HTTPException(404, "User not found")
    _forbid_self_escalation(admin, req.role, req.permissions, req.custom_role_key)
    updates = {}
    if req.display_name is not None:
        updates["display_name"] = req.display_name
    if req.role is not None and req.role in ("admin", "agent"):
        updates["role"] = req.role
    if req.is_active is not None:
        updates["is_active"] = req.is_active
    if req.password is not None:
        pw_err = validate_password_strength(req.password)
        if pw_err:
            raise HTTPException(400, pw_err)
        updates["password_hash"] = hash_password(req.password)
    if req.department_id is not None:
        updates["department_id"] = req.department_id if req.department_id > 0 else None
    if req.permissions is not None:
        updates["permissions"] = json.dumps(req.permissions)
    if req.custom_role_key is not None:
        updates["custom_role"] = _resolve_custom_role_id(req.custom_role_key)
    if updates:
        Agent.update(**updates).where(Agent.id == agent_id).execute()
    _audit(admin.display_name or admin.username, "update_agent", "agent", agent_id, a.username)
    return {"ok": True}


@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: int, admin: Agent = Depends(require_permission("manage_agents"))):
    if agent_id == admin.id:
        raise HTTPException(400, "You cannot delete your own account")
    # Reopen any conversations assigned to this agent before deleting them.
    # Without this, on_delete=SET NULL zeroes out assigned_to_id but leaves
    # status="assigned", making those conversations invisible — they don't
    # appear in the open list (wrong status) or in /mine (no longer assigned
    # to anyone) and can only be found via status=all.
    Conversation.update(
        status="open",
        assigned_to=None,
        updated_at=utcnow()
    ).where(
        Conversation.assigned_to == agent_id,
        Conversation.status == "assigned"
    ).execute()
    _audit(admin.display_name or admin.username, "delete_agent", "agent", agent_id)
    Agent.delete().where(Agent.id == agent_id).execute()
    return {"ok": True}


# ── Profile ───────────────────────────────────────────────────────────────────

@router.get("/profile")
def get_profile(agent: Agent = Depends(get_current_agent)):
    return {
        "id": agent.id,
        "username": agent.username,
        "display_name": agent.display_name,
        "role": agent.role,
        "avatar_color": getattr(agent, "avatar_color", "#6366f1"),
        "totp_enabled": agent.totp_enabled,
        "discord_user_id": agent.discord_user_id,
    }


@router.patch("/profile")
def update_profile(req: ProfileUpdate, agent: Agent = Depends(get_current_agent)):
    updates: dict = {}
    if req.display_name is not None:
        updates["display_name"] = req.display_name
    if req.password is not None:
        pw_err = validate_password_strength(req.password)
        if pw_err:
            raise HTTPException(400, pw_err)
        updates["password_hash"] = hash_password(req.password)
    if req.avatar_color is not None:
        updates["avatar_color"] = req.avatar_color
    if updates:
        Agent.update(**updates).where(Agent.id == agent.id).execute()
    return {"ok": True}


# ── Discord account linking ─────────────────────────────────────────────────
# Self-service: an agent generates a short-lived code here (proving they hold
# a valid panel session) and runs /link code:<code> in Discord to prove they
# also control that Discord account — see server/discord_link.py.

@router.post("/profile/discord-link/start")
def start_discord_link(agent: Agent = Depends(get_current_agent)):
    code = discord_link.generate_link_code(agent)
    return {"code": code, "expires_in_seconds": 600}


@router.delete("/profile/discord-link")
def remove_discord_link(agent: Agent = Depends(get_current_agent)):
    Agent.update(discord_user_id="").where(Agent.id == agent.id).execute()
    _audit(agent.display_name or agent.username, "discord_unlink", "agent", agent.id)
    return {"ok": True}


@router.delete("/agents/{agent_id}/discord-link")
def admin_remove_discord_link(agent_id: int, admin: Agent = Depends(require_permission("manage_agents"))):
    """Lets an admin force-unlink another agent's Discord account — e.g. the
    agent lost access to that Discord account or left the team."""
    target = Agent.get_or_none(Agent.id == agent_id)
    if not target:
        raise HTTPException(404, "Agent not found")
    Agent.update(discord_user_id="").where(Agent.id == agent_id).execute()
    _audit(admin.display_name or admin.username, "discord_unlink_admin", "agent", agent_id)
    return {"ok": True}


# ── Two-factor auth (TOTP) ─────────────────────────────────────────────────────
# Opt-in, per agent. Setup returns a freshly generated secret without saving
# it; the client must immediately prove possession of it (a valid code) at
# /profile/2fa/enable before it's persisted and totp_enabled flips on. This
# avoids ever storing an unconfirmed secret server-side.

@router.post("/profile/2fa/setup")
def setup_2fa(agent: Agent = Depends(get_current_agent)):
    if agent.totp_enabled:
        raise HTTPException(400, "Two-factor authentication is already enabled")
    secret = generate_totp_secret()
    return {"secret": secret, "uri": totp_uri(secret, agent.username)}


@router.post("/profile/2fa/enable")
def enable_2fa(req: TwoFAEnableRequest, agent: Agent = Depends(get_current_agent)):
    if agent.totp_enabled:
        raise HTTPException(400, "Two-factor authentication is already enabled")
    if not verify_totp_code(req.secret, req.code):
        raise HTTPException(400, "Invalid authentication code — check your app and try again")
    codes = generate_backup_codes()
    Agent.update(
        totp_secret=req.secret,
        totp_enabled=True,
        totp_backup_codes=hash_backup_codes(codes),
    ).where(Agent.id == agent.id).execute()
    _audit(agent.display_name or agent.username, "enable_2fa", "agent", agent.id)
    return {"ok": True, "backup_codes": codes}


@router.post("/profile/2fa/disable")
def disable_2fa(req: TwoFADisableRequest, agent: Agent = Depends(get_current_agent)):
    if not verify_password(req.password, agent.password_hash):
        raise HTTPException(401, "Incorrect password")
    Agent.update(totp_secret=None, totp_enabled=False, totp_backup_codes="[]").where(Agent.id == agent.id).execute()
    _audit(agent.display_name or agent.username, "disable_2fa", "agent", agent.id)
    return {"ok": True}


