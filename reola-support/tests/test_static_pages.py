"""Tests for the static page builder: admin CRUD (server/routes/admin/
static_pages.py), permission gating, and the public /p/{slug} route +
sitemap wiring (server/routes/portal.py).
"""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import database as db
from server import settings_cache
from server.auth import require_permission
from server.routes.admin import static_pages as sp_routes
from server.routes.admin.static_pages import StaticPageCreate, StaticPageUpdate, STATIC_PAGE_TEMPLATES


def _clear():
    db.StaticPage.delete().execute()
    db.Setting.delete().execute()


@pytest.fixture(autouse=True)
def _reset():
    db.init_db()
    _clear()
    yield
    _clear()


@pytest.fixture
def client():
    import server.main as m
    from server import ratelimit
    ratelimit._store.clear()
    settings_cache.invalidate()
    yield TestClient(m.app)
    ratelimit._store.clear()


def _admin():
    return db.Agent.create(username=f"sp_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


# ── permission gating ─────────────────────────────────────────────────────────

def test_manage_static_pages_denied_without_permission():
    agent = db.Agent.create(username="sp_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_static_pages")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_static_pages_allowed_for_admin_role():
    agent = db.Agent.create(username="sp_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_static_pages")
    assert dep(agent=agent) is agent


# ── templates ─────────────────────────────────────────────────────────────────

def test_list_templates_includes_expected_starter_pages():
    admin = _admin()
    result = sp_routes.list_static_page_templates(admin=admin)
    for key in ("blank", "privacy_policy", "terms_of_service", "cookie_policy", "about_us", "contact", "refund_policy"):
        assert key in result


def test_get_template_returns_title_and_body():
    admin = _admin()
    result = sp_routes.get_static_page_template("privacy_policy", admin=admin)
    assert result["title"] == "Privacy Policy"
    assert "# Privacy Policy" in result["body"]


def test_get_unknown_template_404s():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        sp_routes.get_static_page_template("does-not-exist", admin=admin)
    assert exc.value.status_code == 404


# ── CRUD ──────────────────────────────────────────────────────────────────────

def test_create_page_auto_generates_slug():
    admin = _admin()
    result = sp_routes.create_static_page(
        StaticPageCreate(title="Privacy Policy", body="# Privacy\nContent."), admin=admin,
    )
    p = db.StaticPage.get_by_id(result["id"])
    assert p.slug == "privacy-policy"
    assert result["slug"] == "privacy-policy"


def test_create_page_slug_collision_gets_suffixed():
    admin = _admin()
    sp_routes.create_static_page(StaticPageCreate(title="Terms"), admin=admin)
    result2 = sp_routes.create_static_page(StaticPageCreate(title="Terms"), admin=admin)
    assert result2["slug"] == "terms-2"


def test_update_never_regenerates_existing_slug():
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Original"), admin=admin)
    sp_routes.update_static_page(created["id"], StaticPageUpdate(title="Renamed"), admin=admin)
    assert db.StaticPage.get_by_id(created["id"]).slug == "original"


def test_get_page_full_includes_seo_fields():
    admin = _admin()
    created = sp_routes.create_static_page(
        StaticPageCreate(title="FAQ", body="content", meta_title="FAQ - Help", noindex=True),
        admin=admin,
    )
    result = sp_routes.get_static_page(created["id"], admin=admin)
    assert result["meta_title"] == "FAQ - Help"
    assert result["noindex"] is True


def test_list_pages_returns_summaries():
    admin = _admin()
    sp_routes.create_static_page(StaticPageCreate(title="Page A"), admin=admin)
    sp_routes.create_static_page(StaticPageCreate(title="Page B"), admin=admin)
    result = sp_routes.list_static_pages(admin=admin)
    assert {r["title"] for r in result} == {"Page A", "Page B"}


def test_delete_page_removes_it():
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Temp"), admin=admin)
    sp_routes.delete_static_page(created["id"], admin=admin)
    assert db.StaticPage.get_or_none(db.StaticPage.id == created["id"]) is None


def test_update_unpublishes_page():
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Live page"), admin=admin)
    sp_routes.update_static_page(created["id"], StaticPageUpdate(is_published=False), admin=admin)
    assert db.StaticPage.get_by_id(created["id"]).is_published is False


# ── public /p/{slug} route ────────────────────────────────────────────────────

def test_static_page_renders_at_public_url(client):
    admin = _admin()
    created = sp_routes.create_static_page(
        StaticPageCreate(title="Privacy Policy", body="# Privacy\nWe respect **your** data."),
        admin=admin,
    )
    r = client.get(f"/p/{created['slug']}")
    assert r.status_code == 200
    assert "Privacy Policy" in r.text
    assert "<strong>your</strong>" in r.text


def test_unpublished_static_page_404s(client):
    admin = _admin()
    created = sp_routes.create_static_page(
        StaticPageCreate(title="Draft page", is_published=False), admin=admin,
    )
    r = client.get(f"/p/{created['slug']}")
    assert r.status_code == 404


def test_unknown_static_page_slug_404s(client):
    r = client.get("/p/does-not-exist")
    assert r.status_code == 404


def test_static_page_meta_title_used_in_title_tag(client):
    admin = _admin()
    created = sp_routes.create_static_page(
        StaticPageCreate(title="Terms", meta_title="Terms of Service - Legal"), admin=admin,
    )
    r = client.get(f"/p/{created['slug']}")
    assert "Terms of Service - Legal" in r.text


def test_static_page_noindex_adds_robots_meta(client):
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Internal notes", noindex=True), admin=admin)
    r = client.get(f"/p/{created['slug']}")
    assert 'name="robots" content="noindex, nofollow"' in r.text


def test_static_page_included_in_sitemap(client):
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Privacy"), admin=admin)
    r = client.get("/sitemap.xml")
    assert f"/p/{created['slug']}" in r.text


def test_noindex_static_page_excluded_from_sitemap(client):
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Hidden", noindex=True), admin=admin)
    r = client.get("/sitemap.xml")
    assert f"/p/{created['slug']}" not in r.text


def test_unpublished_static_page_excluded_from_sitemap(client):
    admin = _admin()
    created = sp_routes.create_static_page(StaticPageCreate(title="Draft", is_published=False), admin=admin)
    r = client.get("/sitemap.xml")
    assert f"/p/{created['slug']}" not in r.text
