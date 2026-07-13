"""
Tests for the Canned Response Packs routes in
server/routes/admin/canned_responses.py: each route's business behavior
against the built-in local pack catalog. Calls the route functions directly
with agent=..., the same convention used by tests/test_languages_admin.py /
tests/test_templates_admin.py.
"""
import asyncio

import pytest
from fastapi import HTTPException

from server import database as db
from server import canned_pack_manager as cpm
from server.routes.admin import canned_responses as canned_routes


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledCannedResponsePack.delete().execute()
    db.CannedResponse.delete().execute()
    db.Agent.delete().execute()
    yield
    db.InstalledCannedResponsePack.delete().execute()
    db.CannedResponse.delete().execute()


def _agent():
    return db.Agent.create(username=f"cpk_agent_{db.Agent.select().count()}", password_hash="x", role="agent")


# ── GET /canned includes pack_source ─────────────────────────────────────────

def test_list_canned_includes_pack_source_field():
    agent = _agent()
    db.CannedResponse.create(title="Manual", content="hi", shortcut="", pack_source="")
    db.CannedResponse.create(title="From pack", content="hi2", shortcut="", pack_source="ecommerce")
    result = canned_routes.list_canned(agent=agent)
    by_title = {r["title"]: r["pack_source"] for r in result}
    assert by_title["Manual"] == ""
    assert by_title["From pack"] == "ecommerce"


# ── GET /canned-packs/catalog ─────────────────────────────────────────────────

def test_catalog_route_returns_all_builtin_packs():
    agent = _agent()
    result = asyncio.run(canned_routes.canned_packs_catalog(agent=agent))
    assert len(result["packs"]) == 3
    assert {p["key"] for p in result["packs"]} == {"ecommerce", "saas_support", "real_estate"}


# ── GET /canned-packs/installed ───────────────────────────────────────────────

def test_installed_route_update_available_always_false():
    agent = _agent()
    db.InstalledCannedResponsePack.create(pack_key="ecommerce", name="E-commerce", version_sha256="old")
    result = canned_routes.canned_packs_installed(agent=agent)
    assert len(result) == 1
    assert result[0]["update_available"] is False


# ── POST /canned-packs/{key}/install ──────────────────────────────────────────

def test_install_route_success():
    agent = _agent()
    result = asyncio.run(canned_routes.install_canned_pack("ecommerce", agent=agent))
    assert result["pack_key"] == "ecommerce"
    assert db.CannedResponse.select().where(db.CannedResponse.pack_source == "ecommerce").count() == 5


def test_install_route_400_on_unknown_key():
    agent = _agent()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(canned_routes.install_canned_pack("does-not-exist", agent=agent))
    assert exc.value.status_code == 400


# ── DELETE /canned-packs/{key} ─────────────────────────────────────────────────

def test_uninstall_route_removes_pack():
    agent = _agent()
    asyncio.run(canned_routes.install_canned_pack("ecommerce", agent=agent))

    result = canned_routes.uninstall_canned_pack("ecommerce", agent=agent)
    assert result == {"ok": True}
    assert db.InstalledCannedResponsePack.select().count() == 0
    assert db.CannedResponse.select().where(db.CannedResponse.pack_source == "ecommerce").count() == 0
