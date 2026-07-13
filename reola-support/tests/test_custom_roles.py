"""Tests for Custom Roles: the CustomRole model, agent_permissions()'s
role-plus-own-permissions merge, the admin CRUD routes
(server/routes/admin/custom_roles.py), and the self-escalation guard when a
role itself carries manage_agents (server/routes/admin/auth.py)."""
import json

import pytest
from fastapi import HTTPException

from server import database as db
from server.auth import agent_permissions, require_permission, PERMISSION_KEYS
from server.routes.admin import custom_roles as custom_roles_routes
from server.routes.admin import auth as auth_routes
from server.routes.admin._schemas import AgentCreate, AgentUpdate


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    db.Agent.delete().execute()
    db.CustomRole.delete().execute()
    db.AuditLog.delete().execute()
    yield


def _make_role(key="support_lead", name="Support Lead", perms=None):
    return db.CustomRole.create(key=key, name=name, permissions_json=json.dumps(perms or []))


# ── Model / migration sanity ─────────────────────────────────────────────────

def test_custom_role_table_and_agent_fk_exist():
    role = _make_role(perms=["manage_tags"])
    agent = db.Agent.create(username="cr_sanity", password_hash="x", role="agent", custom_role=role)
    fresh = db.Agent.get(db.Agent.id == agent.id)
    assert fresh.custom_role_id == role.id


# ── agent_permissions() merge logic ──────────────────────────────────────────

def test_admin_bypasses_everything_regardless_of_custom_role():
    role = _make_role(perms=[])  # empty role, admin should still get all perms
    agent = db.Agent.create(username="cr_admin1", password_hash="x", role="admin", custom_role=role)
    assert agent_permissions(agent) == set(PERMISSION_KEYS)


def test_agent_with_only_custom_role_gets_role_perms():
    role = _make_role(perms=["manage_tags", "manage_webhooks"])
    agent = db.Agent.create(username="cr_role_only", password_hash="x", role="agent",
                             permissions="[]", custom_role=role)
    assert agent_permissions(agent) == {"manage_tags", "manage_webhooks"}


def test_agent_with_only_own_perms_gets_own_perms():
    agent = db.Agent.create(username="cr_own_only", password_hash="x", role="agent",
                             permissions=json.dumps(["manage_tags"]))
    assert agent_permissions(agent) == {"manage_tags"}


def test_agent_with_both_gets_union():
    role = _make_role(perms=["manage_webhooks"])
    agent = db.Agent.create(username="cr_union", password_hash="x", role="agent",
                             permissions=json.dumps(["manage_tags"]), custom_role=role)
    assert agent_permissions(agent) == {"manage_tags", "manage_webhooks"}


def test_agent_with_no_role_and_no_perms_gets_nothing():
    agent = db.Agent.create(username="cr_none", password_hash="x", role="agent", permissions="[]")
    assert agent_permissions(agent) == set()


def test_agent_permissions_ignores_unknown_permission_keys_in_role():
    role = _make_role(perms=["manage_tags", "not_a_real_permission"])
    agent = db.Agent.create(username="cr_bad_key", password_hash="x", role="agent", custom_role=role)
    assert agent_permissions(agent) == {"manage_tags"}


# ── CRUD routes ───────────────────────────────────────────────────────────────

def test_list_custom_roles_empty_then_after_create():
    admin = db.Agent.create(username="cr_list_admin", password_hash="x", role="admin")
    assert custom_roles_routes.list_custom_roles(admin=admin) == []
    custom_roles_routes.create_custom_role(
        custom_roles_routes.CustomRoleCreate(key="triage", name="Triage", permissions=["manage_tags"]),
        admin=admin,
    )
    listed = custom_roles_routes.list_custom_roles(admin=admin)
    assert len(listed) == 1
    assert listed[0]["key"] == "triage"
    assert listed[0]["permissions"] == ["manage_tags"]
    assert listed[0]["agent_count"] == 0


def test_create_custom_role_rejects_malformed_key():
    admin = db.Agent.create(username="cr_bad1", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.create_custom_role(
            custom_roles_routes.CustomRoleCreate(key="Bad Key!", name="X", permissions=[]), admin=admin,
        )
    assert exc.value.status_code == 400


def test_create_custom_role_rejects_duplicate_key():
    admin = db.Agent.create(username="cr_dup1", password_hash="x", role="admin")
    _make_role(key="dup", name="Dup")
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.create_custom_role(
            custom_roles_routes.CustomRoleCreate(key="dup", name="Another", permissions=[]), admin=admin,
        )
    assert exc.value.status_code == 409


def test_create_custom_role_filters_invalid_permission_keys():
    admin = db.Agent.create(username="cr_filter1", password_hash="x", role="admin")
    result = custom_roles_routes.create_custom_role(
        custom_roles_routes.CustomRoleCreate(
            key="filtered", name="Filtered", permissions=["manage_tags", "totally_made_up"],
        ),
        admin=admin,
    )
    assert result["permissions"] == ["manage_tags"]


def test_create_custom_role_blocks_manage_agents_for_non_admin_caller():
    caller = db.Agent.create(username="cr_esc1", password_hash="x", role="agent",
                              permissions=json.dumps(["manage_agents"]))
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.create_custom_role(
            custom_roles_routes.CustomRoleCreate(key="dangerous", name="Dangerous", permissions=["manage_agents"]),
            admin=caller,
        )
    assert exc.value.status_code == 403


def test_create_custom_role_allows_manage_agents_for_admin_caller():
    admin = db.Agent.create(username="cr_esc2", password_hash="x", role="admin")
    result = custom_roles_routes.create_custom_role(
        custom_roles_routes.CustomRoleCreate(key="poweruser", name="Power User", permissions=["manage_agents"]),
        admin=admin,
    )
    assert result["permissions"] == ["manage_agents"]


def test_update_custom_role_renames_and_changes_permissions():
    admin = db.Agent.create(username="cr_upd1", password_hash="x", role="admin")
    _make_role(key="upd", name="Original", perms=["manage_tags"])
    result = custom_roles_routes.update_custom_role(
        "upd", custom_roles_routes.CustomRoleUpdate(name="Renamed", permissions=["manage_webhooks"]),
        admin=admin,
    )
    assert result["name"] == "Renamed"
    assert result["permissions"] == ["manage_webhooks"]


def test_update_custom_role_404_for_unknown_key():
    admin = db.Agent.create(username="cr_upd2", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.update_custom_role(
            "does_not_exist", custom_roles_routes.CustomRoleUpdate(name="X"), admin=admin,
        )
    assert exc.value.status_code == 404


def test_update_custom_role_blocks_manage_agents_grant_for_non_admin_caller():
    caller = db.Agent.create(username="cr_esc3", password_hash="x", role="agent",
                              permissions=json.dumps(["manage_agents"]))
    _make_role(key="upd2", name="Role", perms=[])
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.update_custom_role(
            "upd2", custom_roles_routes.CustomRoleUpdate(permissions=["manage_agents"]), admin=caller,
        )
    assert exc.value.status_code == 403


def test_delete_custom_role_404_for_unknown_key():
    admin = db.Agent.create(username="cr_del1", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.delete_custom_role("nope", admin=admin)
    assert exc.value.status_code == 404


def test_delete_custom_role_blocked_when_in_use():
    admin = db.Agent.create(username="cr_del2", password_hash="x", role="admin")
    role = _make_role(key="inuse", name="In Use")
    db.Agent.create(username="cr_del2_holder", password_hash="x", role="agent", custom_role=role)
    with pytest.raises(HTTPException) as exc:
        custom_roles_routes.delete_custom_role("inuse", admin=admin)
    assert exc.value.status_code == 409


def test_delete_custom_role_succeeds_when_not_in_use():
    admin = db.Agent.create(username="cr_del3", password_hash="x", role="admin")
    _make_role(key="unused", name="Unused")
    result = custom_roles_routes.delete_custom_role("unused", admin=admin)
    assert result == {"ok": True}
    assert db.CustomRole.get_or_none(db.CustomRole.key == "unused") is None


def test_manage_agents_permission_required_for_custom_role_routes():
    agent = db.Agent.create(username="cr_perm1", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_agents")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


# ── create_agent / update_agent: custom_role_key wiring + self-escalation ────

def test_create_agent_assigns_custom_role():
    admin = db.Agent.create(username="cr_ca1", password_hash="x", role="admin")
    role = _make_role(key="assign_me", name="Assign Me", perms=["manage_tags"])
    result = auth_routes.create_agent(
        AgentCreate(username="new_agent1", password="StrongPass123!", role="agent", custom_role_key="assign_me"),
        admin=admin,
    )
    created = db.Agent.get(db.Agent.id == result["id"])
    assert created.custom_role_id == role.id


def test_create_agent_rejects_unknown_custom_role_key():
    admin = db.Agent.create(username="cr_ca2", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        auth_routes.create_agent(
            AgentCreate(username="new_agent2", password="StrongPass123!", role="agent", custom_role_key="ghost"),
            admin=admin,
        )
    assert exc.value.status_code == 400


def test_create_agent_blocks_role_carrying_manage_agents_for_non_admin_caller():
    caller = db.Agent.create(username="cr_ca3", password_hash="x", role="agent",
                              permissions=json.dumps(["manage_agents"]))
    _make_role(key="dangerous2", name="Dangerous", perms=["manage_agents"])
    with pytest.raises(HTTPException) as exc:
        auth_routes.create_agent(
            AgentCreate(username="new_agent3", password="StrongPass123!", role="agent", custom_role_key="dangerous2"),
            admin=caller,
        )
    assert exc.value.status_code == 403


def test_update_agent_clears_custom_role_with_empty_string():
    admin = db.Agent.create(username="cr_ua1", password_hash="x", role="admin")
    role = _make_role(key="to_clear", name="To Clear")
    target = db.Agent.create(username="cr_ua1_target", password_hash="x", role="agent", custom_role=role)
    auth_routes.update_agent(target.id, AgentUpdate(custom_role_key=""), admin=admin)
    refreshed = db.Agent.get(db.Agent.id == target.id)
    assert refreshed.custom_role_id is None


def test_update_agent_omitted_custom_role_key_leaves_it_untouched():
    admin = db.Agent.create(username="cr_ua2", password_hash="x", role="admin")
    role = _make_role(key="keep_me", name="Keep Me")
    target = db.Agent.create(username="cr_ua2_target", password_hash="x", role="agent", custom_role=role)
    auth_routes.update_agent(target.id, AgentUpdate(display_name="Renamed"), admin=admin)
    refreshed = db.Agent.get(db.Agent.id == target.id)
    assert refreshed.custom_role_id == role.id


def test_update_agent_blocks_role_carrying_manage_agents_for_non_admin_caller():
    caller = db.Agent.create(username="cr_ua3", password_hash="x", role="agent",
                              permissions=json.dumps(["manage_agents"]))
    _make_role(key="dangerous3", name="Dangerous", perms=["manage_agents"])
    target = db.Agent.create(username="cr_ua3_target", password_hash="x", role="agent")
    with pytest.raises(HTTPException) as exc:
        auth_routes.update_agent(target.id, AgentUpdate(custom_role_key="dangerous3"), admin=caller)
    assert exc.value.status_code == 403


def test_list_agents_includes_custom_role_key_and_effective_permissions():
    admin = db.Agent.create(username="cr_la1", password_hash="x", role="admin")
    role = _make_role(key="listed_role", name="Listed Role", perms=["manage_tags"])
    db.Agent.create(username="cr_la1_target", password_hash="x", role="agent",
                     permissions=json.dumps(["manage_webhooks"]), custom_role=role)
    listed = auth_routes.list_agents(agent=admin)
    row = next(a for a in listed if a["username"] == "cr_la1_target")
    assert row["custom_role_key"] == "listed_role"
    assert row["permissions"] == ["manage_webhooks"]
    assert row["effective_permissions"] == ["manage_tags", "manage_webhooks"]
