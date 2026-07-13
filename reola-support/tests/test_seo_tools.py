"""Tests for the product-side SEO Tools feature: the redirect store
(server/redirects_store.py) with its enabled-gate, the admin route layer
(enable/disable steps, audit/links/redirects gated on the toggle), and the
public redirect middleware."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import database as db
from server import redirects_store, settings_cache, ssrf_guard
from server.routes.admin import seo_tools as st
from server.routes.admin.seo_tools import RedirectCreate, RedirectUpdate


def _clear():
    db.Redirect.delete().execute()
    db.KBArticle.delete().execute()
    db.StaticPage.delete().execute()
    db.Setting.delete().execute()
    db.SeoActivityLog.delete().execute()


@pytest.fixture(autouse=True)
def _reset():
    db.init_db()
    _clear()
    settings_cache.invalidate()
    redirects_store.invalidate()
    yield
    _clear()
    settings_cache.invalidate()
    redirects_store.invalidate()


def _admin():
    return db.Agent.create(username=f"seo_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


def _enable():
    st.seo_tools_enable(admin=_admin())
    settings_cache.invalidate()


# ── redirects_store: enabled gate ─────────────────────────────────────────────

def test_resolve_returns_none_when_feature_off():
    redirects_store.create_redirect(from_path="/kb/old", to_path="/kb/new")
    settings_cache.invalidate()
    assert not redirects_store.enabled()
    assert redirects_store.resolve("/kb/old") is None


def test_resolve_works_when_feature_on():
    redirects_store.create_redirect(from_path="/kb/old", to_path="/kb/new")
    _enable()
    assert redirects_store.enabled()
    assert redirects_store.resolve("/kb/old/") == ("/kb/new", 301)


def test_create_rejects_self_loop():
    with pytest.raises(redirects_store.RedirectError):
        redirects_store.create_redirect(from_path="/kb/x", to_path="/kb/x")


def test_slug_change_creates_301():
    redirects_store.record_slug_change("old", "new", prefix="/kb")
    _enable()
    assert redirects_store.resolve("/kb/old") == ("/kb/new", 301)


# ── admin routes: toggle ──────────────────────────────────────────────────────

def test_status_enable_disable_cycle():
    admin = _admin()
    assert st.seo_tools_status(admin=admin) == {"enabled": False}
    en = st.seo_tools_enable(admin=admin)
    assert en["enabled"] is True and len(en["steps"]) >= 3
    settings_cache.invalidate()
    assert st.seo_tools_status(admin=admin) == {"enabled": True}
    dis = st.seo_tools_disable(admin=admin)
    assert dis["enabled"] is False and len(dis["steps"]) >= 2
    settings_cache.invalidate()
    assert st.seo_tools_status(admin=admin) == {"enabled": False}


def test_tools_409_when_disabled():
    admin = _admin()
    for call in (lambda: st.seo_tools_audit(admin=admin),
                 lambda: st.list_redirects(admin=admin),
                 lambda: st.seo_tools_links(admin=admin)):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 409


# ── admin routes: audit + links + redirects (feature on) ──────────────────────

def test_audit_and_detail():
    admin = _admin()
    a = db.KBArticle.create(title="A decent help article title here", slug="help-1",
                            body="## Section\n\n" + "word " * 60, is_published=True)
    _enable()
    summ = st.seo_tools_audit(admin=admin)
    assert summ["count"] == 1 and summ["items"][0]["id"] == a.id
    det = st.seo_tools_audit_detail("article", a.id, admin=admin)
    assert "score" in det and det["checks"]


def test_links_reports_dangling_redirect():
    admin = _admin()
    db.KBArticle.create(title="Live", slug="live", body="hi", is_published=True)
    # A redirect pointing at a slug that doesn't exist → dangling.
    redirects_store.create_redirect(from_path="/kb/foo", to_path="/kb/does-not-exist")
    _enable()
    res = st.seo_tools_links(admin=admin)
    assert any(d["to_path"] == "/kb/does-not-exist" for d in res["dangling_redirects"])


# ── check-external: SSRF guard must be the IP-pinning one, not the bare check ─

def test_check_external_blocks_private_address():
    """Integration-level (no mocking): a loopback literal must resolve to
    'blocked' via the real ssrf_guard.build_safe_target — same outcome the
    old url_is_safe-only code produced, but through the pinning path."""
    import asyncio
    admin = _admin()
    _enable()
    result = asyncio.run(st.seo_tools_check_external(
        st.ExternalCheckReq(urls=["http://127.0.0.1:9/internal"]), admin=admin))
    assert result["results"][0]["status"] == "blocked"


def test_check_external_uses_build_safe_target_not_bare_url_is_safe(monkeypatch):
    """Pins the actual fix: the endpoint must call build_safe_target (which
    pins the connection to a validated IP) rather than url_is_safe (which
    only validates once and lets httpx re-resolve independently — the exact
    DNS-rebinding gap this endpoint used to have)."""
    import asyncio
    admin = _admin()
    _enable()

    calls = {"url_is_safe": 0, "build_safe_target": 0}

    async def _fake_url_is_safe(url):
        calls["url_is_safe"] += 1
        return True

    async def _fake_build_safe_target(url):
        calls["build_safe_target"] += 1
        return ssrf_guard.SafeTarget(url="http://93.184.216.34/ok", host_header="example.com", sni_hostname="example.com")

    monkeypatch.setattr(ssrf_guard, "url_is_safe", _fake_url_is_safe)
    monkeypatch.setattr(ssrf_guard, "build_safe_target", _fake_build_safe_target)

    class _FakeResp:
        status_code = 200

    class _FakeClient:
        def __init__(self, *a, **kw):
            self._kw = kw
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def head(self, url, headers=None, extensions=None):
            assert url == "http://93.184.216.34/ok"  # pinned URL, not the original
            assert headers.get("Host") == "example.com"
            assert extensions.get("sni_hostname") == "example.com"
            return _FakeResp()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _FakeClient(**kw))

    result = asyncio.run(st.seo_tools_check_external(
        st.ExternalCheckReq(urls=["https://example.com/ok"]), admin=admin))
    assert calls["build_safe_target"] == 1
    assert calls["url_is_safe"] == 0  # the weaker check is no longer used here
    assert result["results"][0]["status"] == "ok"


def test_check_external_does_not_follow_redirects(monkeypatch):
    """follow_redirects=True on the underlying client would let a validated
    host redirect the request to an unvalidated internal target after the
    guard already ran — the fix leaves httpx's safe default (no follow)."""
    import asyncio
    admin = _admin()
    _enable()

    async def _fake_build_safe_target(url):
        return ssrf_guard.SafeTarget(url=url, host_header=None, sni_hostname=None)
    monkeypatch.setattr(ssrf_guard, "build_safe_target", _fake_build_safe_target)

    seen_kwargs = {}

    class _FakeResp:
        status_code = 200

    class _FakeClient:
        def __init__(self, **kw):
            seen_kwargs.update(kw)
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def head(self, url, headers=None, extensions=None):
            return _FakeResp()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _FakeClient(**kw))

    asyncio.run(st.seo_tools_check_external(
        st.ExternalCheckReq(urls=["https://example.com/ok"]), admin=admin))
    assert seen_kwargs.get("follow_redirects") is not True


def test_redirect_crud():
    admin = _admin()
    _enable()
    created = st.create_redirect(RedirectCreate(from_path="/kb/old", to_path="/kb/new"), admin=admin)
    rid = created["id"]
    patched = st.update_redirect(rid, RedirectUpdate(to_path="/kb/newer"), admin=admin)
    assert patched["to_path"] == "/kb/newer"
    assert st.delete_redirect(rid, admin=admin) == {"ok": True}
    with pytest.raises(HTTPException) as exc:
        st.delete_redirect(rid, admin=admin)
    assert exc.value.status_code == 404


def test_redirect_create_rejects_self_loop_400():
    admin = _admin()
    _enable()
    with pytest.raises(HTTPException) as exc:
        st.create_redirect(RedirectCreate(from_path="/x", to_path="/x"), admin=admin)
    assert exc.value.status_code == 400


# ── activity trail ────────────────────────────────────────────────────────────

def test_activity_records_enable_disable_and_redirect_events():
    admin = _admin()
    st.seo_tools_enable(admin=admin)
    settings_cache.invalidate()
    st.create_redirect(RedirectCreate(from_path="/kb/a", to_path="/kb/b"), admin=admin)
    st.seo_tools_disable(admin=admin)
    settings_cache.invalidate()
    acts = st.seo_tools_activity(admin=admin)
    actions = [a["action"] for a in acts]
    # Newest first: disabled, then redirect_created, then enabled.
    assert "enabled" in actions and "disabled" in actions and "redirect_created" in actions
    # The disable entry carries its steps in the detail body.
    dis = next(a for a in acts if a["action"] == "disabled")
    assert "Deactivating" in dis["detail"]


def test_activity_readable_while_feature_off():
    admin = _admin()
    st.seo_tools_enable(admin=admin); settings_cache.invalidate()
    st.seo_tools_disable(admin=admin); settings_cache.invalidate()
    # Activity endpoint is NOT gated on the toggle — history survives.
    acts = st.seo_tools_activity(admin=admin)
    assert any(a["action"] == "disabled" for a in acts)


def test_auto_redirect_on_slug_change_is_logged():
    redirects_store.record_slug_change("old", "new", prefix="/kb", created_by="tester")
    admin = _admin()
    acts = st.seo_tools_activity(admin=admin)
    assert any(a["action"] == "redirect_auto" for a in acts)


# ── automation config + auto-audit ────────────────────────────────────────────

def test_config_defaults_and_update():
    admin = _admin()
    _enable()
    cfg = st.seo_tools_get_config(admin=admin)
    assert cfg["auto_audit"] == "off" and cfg["audit_alerts"] is True and cfg["rich_preview"] is True
    from server.routes.admin.seo_tools import SeoConfigUpdate
    out = st.seo_tools_put_config(SeoConfigUpdate(auto_audit="daily", rich_preview=False), admin=admin)
    settings_cache.invalidate()
    assert out["auto_audit"] == "daily" and out["rich_preview"] is False
    # Config change is logged.
    assert any(a["action"] == "config_updated" for a in st.seo_tools_activity(admin=admin))


def test_config_rejects_bad_auto_audit():
    admin = _admin()
    _enable()
    from server.routes.admin.seo_tools import SeoConfigUpdate
    with pytest.raises(HTTPException) as exc:
        st.seo_tools_put_config(SeoConfigUpdate(auto_audit="weekly"), admin=admin)
    assert exc.value.status_code == 400


def test_manual_audit_refresh_snapshots_and_logs():
    admin = _admin()
    db.KBArticle.create(title="A help article about something", slug="a", body="## H\n\n" + "word " * 60,
                        is_published=True)
    _enable()
    summary = st.seo_tools_refresh_audit(admin=admin)
    settings_cache.invalidate()
    assert "average_score" in summary
    # A snapshot timestamp is persisted and surfaced by the audit endpoint.
    assert st.seo_tools_audit(admin=admin)["last_audit_at"]
    assert any(a["action"] == "audit_refresh" for a in st.seo_tools_activity(admin=admin))


def test_audit_alert_fires_on_score_regression():
    admin = _admin()
    _enable()
    # First pass: one healthy article → high average snapshot.
    db.KBArticle.create(
        title="A perfectly fine and rankable help article title",
        slug="good",
        meta_description="A healthy meta description of a decent length sitting inside the snippet band.",
        body="## H\n\n" + "word " * 300, is_published=True)
    st.run_auto_audit(source="auto")
    settings_cache.invalidate()
    # Second pass: add several weak items → average drops → alert fires.
    for i in range(5):
        db.KBArticle.create(title="", slug=f"weak{i}", body="x", is_published=True)
    st.run_auto_audit(source="auto")
    assert any(a["action"] == "audit_alert" for a in st.seo_tools_activity(admin=admin))


# ── public redirect middleware ────────────────────────────────────────────────

def test_middleware_serves_301_only_when_enabled():
    # Plain TestClient (no `with`) so the app's startup lifespan — which
    # requires ADMIN_PASSWORD — isn't triggered; the middleware stack is
    # present regardless, and db.init_db() already ran in the fixture.
    import server.main as m
    from server import ratelimit
    ratelimit._store.clear()
    client = TestClient(m.app)
    redirects_store.create_redirect(from_path="/kb/moved", to_path="/kb/here")
    # Feature off → no redirect (falls through to normal handling).
    settings_cache.invalidate(); redirects_store.invalidate()
    off = client.get("/kb/moved", follow_redirects=False)
    assert off.status_code != 301
    # Turn it on → 301.
    _enable(); redirects_store.invalidate()
    on = client.get("/kb/moved", follow_redirects=False)
    assert on.status_code == 301
    assert on.headers["location"] == "/kb/here"
    ratelimit._store.clear()
