"""Tests for the admin agent-skills endpoint
(server/routes/admin/auth.py:set_agent_skills) — the admin-facing surface
for tagging an agent with the skills server/agent_routing.py's routing
filters match against.
"""
import pytest
from fastapi import HTTPException

from server import database as db
from server.routes.admin import auth as auth_routes
from server.routes.admin.auth import AgentSkillsUpdate


def _clear_tables():
    db.AgentSkill.delete().execute()
    db.Tag.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


def _admin():
    return db.Agent.create(username="skills_admin", password_hash="x", role="admin")


def test_list_agents_includes_skill_tag_ids():
    admin = _admin()
    tag = db.Tag.create(name="billing")
    from server import agent_routing
    agent_routing.set_agent_skills(admin.id, [tag.id])

    listed = auth_routes.list_agents(agent=admin)
    [row] = [r for r in listed if r["id"] == admin.id]
    assert row["skill_tag_ids"] == [tag.id]


def test_set_agent_skills_replaces_whole_set():
    admin = _admin()
    target = db.Agent.create(username="skills_target", password_hash="x")
    t1, t2 = db.Tag.create(name="spanish"), db.Tag.create(name="vip")

    result = auth_routes.set_agent_skills(target.id, AgentSkillsUpdate(tag_ids=[t1.id]), admin=admin)
    assert result["skill_tag_ids"] == [t1.id]

    result2 = auth_routes.set_agent_skills(target.id, AgentSkillsUpdate(tag_ids=[t2.id]), admin=admin)
    assert result2["skill_tag_ids"] == [t2.id]  # t1 replaced, not merged


def test_set_agent_skills_ignores_unknown_tag_ids():
    admin = _admin()
    target = db.Agent.create(username="skills_target2", password_hash="x")
    result = auth_routes.set_agent_skills(target.id, AgentSkillsUpdate(tag_ids=[999999]), admin=admin)
    assert result["skill_tag_ids"] == []


def test_set_agent_skills_unknown_agent_404s():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        auth_routes.set_agent_skills(999999, AgentSkillsUpdate(tag_ids=[]), admin=admin)
    assert exc.value.status_code == 404
