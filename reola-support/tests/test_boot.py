"""
Boot / route-registration smoke tests.

This is the regression net for the exact failure that slipped through before:
a missing import in routes/admin/_base.py left the app raising
`NameError: _bearer` at startup — it couldn't boot at all, and nothing caught
it because py_compile only checks syntax, not name resolution. These tests
import the whole app and force full route resolution via the OpenAPI schema, so
any unresolved reference or un-registered sub-router fails CI immediately.
"""


def test_app_imports():
    import server.main as m
    assert m.app is not None


def test_all_routes_resolve_and_key_endpoints_present():
    import server.main as m
    schema = m.app.openapi()  # forces resolution of every included router
    paths = set(schema["paths"].keys())

    required = [
        "/api/admin/login",
        "/api/config",
        "/api/offline-message",
        "/api/form/submit",
    ]
    for r in required:
        assert r in paths, f"missing endpoint: {r} (a router may have failed to register)"

    # /health is intentionally excluded from the OpenAPI schema, so check it
    # against the raw route table instead.
    raw_paths = {getattr(rt, "path", "") for rt in m.app.routes}
    assert "/health" in raw_paths, "health endpoint missing"

    # Templated paths keep their param names in the schema.
    assert any(p.startswith("/api/rating/") for p in paths), "rating endpoint missing"

    # The admin sub-routers (conversations, content, bots, cookies, forms, ...)
    # all attach to one shared router; if any failed to import, the count drops.
    admin = [p for p in paths if p.startswith("/api/admin")]
    assert len(admin) >= 50, f"too few admin endpoints ({len(admin)}) — a sub-router may have failed to register"


def test_admin_global_auth_guard_wired():
    # The guard whose missing imports caused the boot failure.
    import server.routes.admin._base as base
    assert callable(base._global_auth)
    assert base._bearer is not None
    assert callable(base.decode_token)


def test_admin_pwa_manifest_route_registered_before_catchall():
    # /admin/manifest.json must be registered ahead of the /admin/{path:path}
    # catch-all (serve_admin) or Starlette's first-match-wins routing would
    # swallow it and it would silently 404-fall-through to index.html instead
    # of returning a real manifest.
    from fastapi.testclient import TestClient
    from server import database as db
    import server.main as m

    db.init_db()
    client = TestClient(m.app)
    r = client.get("/admin/manifest.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    body = r.json()
    assert body["start_url"] == "/admin"
    assert body["scope"] == "/admin/"
    assert body["name"].endswith("Admin")
    assert len(body["icons"]) >= 2

    # The bundled default icons and the service worker must be reachable
    # (served as plain static files through the same admin catch-all).
    for icon_path in ("/admin/icon-192.png", "/admin/icon-512.png", "/admin/sw.js"):
        r2 = client.get(icon_path)
        assert r2.status_code == 200, icon_path


def test_admin_pwa_manifest_reflects_site_branding():
    from fastapi.testclient import TestClient
    from server import database as db, settings_cache
    import server.main as m

    db.init_db()
    db.Setting.delete().where(db.Setting.key.in_(["site_name", "seo_theme_color"])).execute()
    db.Setting.create(key="site_name", value="Acme Support")
    db.Setting.create(key="seo_theme_color", value="#ff00aa")
    settings_cache.invalidate()
    client = TestClient(m.app)
    body = client.get("/admin/manifest.json").json()
    assert body["name"] == "Acme Support Admin"
    assert body["theme_color"] == "#ff00aa"
    db.Setting.delete().where(db.Setting.key.in_(["site_name", "seo_theme_color"])).execute()
    settings_cache.invalidate()
    db.Setting.delete().where(db.Setting.key.in_(["site_name", "seo_theme_color"])).execute()
    settings_cache.invalidate()
