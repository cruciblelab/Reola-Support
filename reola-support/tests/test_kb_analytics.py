"""Tests for the Knowledge Base analytics layer (server/kb_analytics.py),
its admin dashboard route, the widget Home-tab/feedback config keys exposed
by server/main.py:public_config(), and the public KB endpoints
(server/routes/kb.py) that drive both.

KBArticle.view_count is left as a raw, undeduped hit counter on purpose —
these tests target the deduped layer on top of it (KBArticleView /
KBArticleFeedback), selected by the admin's kb_view_tracking_mode setting.
"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from server import database as db
from server import kb_analytics
from server import settings_cache
from server.clock import utcnow
from server.routes.admin import kb as kb_routes


class _FakeRequest:
    """Just enough of a Request for seclog.client_ip(): a .client.host and
    a .headers mapping. Real Request/TestClient plumbing is exercised
    separately via the HTTP-level tests below."""
    def __init__(self, ip="203.0.113.5"):
        self.client = type("C", (), {"host": ip})()
        self.headers = {}


def _clear_tables():
    db.KBArticleFeedback.delete().execute()
    db.KBArticleView.delete().execute()
    db.KBArticle.delete().execute()
    db.KBCategory.delete().execute()
    db.Setting.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    settings_cache.invalidate()
    yield
    _clear_tables()
    settings_cache.invalidate()


def _admin():
    return db.Agent.create(username="kb_admin", password_hash="x", role="admin")


def _article(title="How to reset password", published=True, order=0):
    return db.KBArticle.create(title=title, body="body text", is_published=published, order=order)


def _set_setting(key, value):
    db.Setting.create(key=key, value=value)
    settings_cache.invalidate()


# ── tracking_mode() ──────────────────────────────────────────────────────────

def test_tracking_mode_defaults_to_ip():
    assert kb_analytics.tracking_mode() == "ip"


def test_tracking_mode_reads_identity_setting():
    _set_setting("kb_view_tracking_mode", "identity")
    assert kb_analytics.tracking_mode() == "identity"


def test_tracking_mode_rejects_unknown_value_as_ip():
    _set_setting("kb_view_tracking_mode", "bogus")
    assert kb_analytics.tracking_mode() == "ip"


# ── record_view(): IP-mode dedup ─────────────────────────────────────────────

def test_record_view_first_hit_returns_true_and_inserts_row():
    a = _article()
    assert kb_analytics.record_view(a.id, _FakeRequest("1.1.1.1")) is True
    assert db.KBArticleView.select().where(db.KBArticleView.article == a.id).count() == 1


def test_record_view_repeat_from_same_ip_is_deduped():
    a = _article()
    req = _FakeRequest("1.1.1.1")
    assert kb_analytics.record_view(a.id, req) is True
    assert kb_analytics.record_view(a.id, req) is False
    assert db.KBArticleView.select().where(db.KBArticleView.article == a.id).count() == 1


def test_record_view_different_ip_counts_as_a_second_unique_view():
    a = _article()
    kb_analytics.record_view(a.id, _FakeRequest("1.1.1.1"))
    kb_analytics.record_view(a.id, _FakeRequest("2.2.2.2"))
    assert kb_analytics.article_stats(a.id)["unique_views"] == 2


# ── record_view(): identity-mode dedup ───────────────────────────────────────

def test_record_view_identity_mode_dedups_by_email_regardless_of_ip():
    _set_setting("kb_view_tracking_mode", "identity")
    a = _article()
    assert kb_analytics.record_view(a.id, _FakeRequest("1.1.1.1"), "user@example.com") is True
    assert kb_analytics.record_view(a.id, _FakeRequest("9.9.9.9"), "USER@example.com") is False
    assert kb_analytics.article_stats(a.id)["unique_views"] == 1


def test_record_view_identity_mode_falls_back_to_ip_when_no_email():
    _set_setting("kb_view_tracking_mode", "identity")
    a = _article()
    same_ip = _FakeRequest("5.5.5.5")
    assert kb_analytics.record_view(a.id, same_ip) is True
    assert kb_analytics.record_view(a.id, same_ip) is False  # same fallback IP key
    assert kb_analytics.record_view(a.id, _FakeRequest("6.6.6.6")) is True  # different fallback key
    assert kb_analytics.article_stats(a.id)["unique_views"] == 2


# ── record_feedback() ─────────────────────────────────────────────────────────

def test_record_feedback_inserts_and_returns_counts():
    a = _article()
    result = kb_analytics.record_feedback(a.id, _FakeRequest("1.1.1.1"), True)
    assert result["helpful_count"] == 1
    assert result["not_helpful_count"] == 0
    assert result["your_vote"] is True
    assert db.KBArticleFeedback.select().where(db.KBArticleFeedback.article == a.id).count() == 1


def test_record_feedback_second_vote_from_same_visitor_updates_not_inserts():
    a = _article()
    req = _FakeRequest("1.1.1.1")
    kb_analytics.record_feedback(a.id, req, True)
    result = kb_analytics.record_feedback(a.id, req, False)
    assert result["helpful_count"] == 0
    assert result["not_helpful_count"] == 1
    assert result["your_vote"] is False
    assert db.KBArticleFeedback.select().where(db.KBArticleFeedback.article == a.id).count() == 1


def test_record_feedback_distinct_visitors_both_count():
    a = _article()
    kb_analytics.record_feedback(a.id, _FakeRequest("1.1.1.1"), True)
    kb_analytics.record_feedback(a.id, _FakeRequest("2.2.2.2"), True)
    kb_analytics.record_feedback(a.id, _FakeRequest("3.3.3.3"), False)
    stats = kb_analytics.article_stats(a.id)
    assert stats["helpful_count"] == 2
    assert stats["not_helpful_count"] == 1


# ── dashboard_rows() ──────────────────────────────────────────────────────────

def test_dashboard_rows_includes_zero_stat_articles():
    a = _article("Untouched article")
    rows = kb_analytics.dashboard_rows()
    assert len(rows) == 1
    assert rows[0]["id"] == a.id
    assert rows[0]["unique_views"] == 0
    assert rows[0]["helpful_count"] == 0
    assert rows[0]["not_helpful_count"] == 0


def test_dashboard_rows_aggregates_per_article_independently():
    a1 = _article("Article one", order=0)
    a2 = _article("Article two", order=1)
    kb_analytics.record_view(a1.id, _FakeRequest("1.1.1.1"))
    kb_analytics.record_view(a1.id, _FakeRequest("2.2.2.2"))
    kb_analytics.record_view(a2.id, _FakeRequest("3.3.3.3"))
    kb_analytics.record_feedback(a1.id, _FakeRequest("1.1.1.1"), True)
    kb_analytics.record_feedback(a2.id, _FakeRequest("3.3.3.3"), False)

    rows = {r["id"]: r for r in kb_analytics.dashboard_rows()}
    assert rows[a1.id]["unique_views"] == 2
    assert rows[a1.id]["helpful_count"] == 1
    assert rows[a1.id]["not_helpful_count"] == 0
    assert rows[a2.id]["unique_views"] == 1
    assert rows[a2.id]["helpful_count"] == 0
    assert rows[a2.id]["not_helpful_count"] == 1


def test_dashboard_rows_ordered_by_admin_order_then_id():
    a2 = _article("Second", order=1)
    a1 = _article("First", order=0)
    rows = kb_analytics.dashboard_rows()
    assert [r["id"] for r in rows] == [a1.id, a2.id]


def test_dashboard_rows_raw_view_count_independent_of_unique_views():
    a = _article()
    req = _FakeRequest("1.1.1.1")
    kb_analytics.record_view(a.id, req)
    kb_analytics.record_view(a.id, req)  # deduped, but doesn't touch raw counter here
    db.KBArticle.update(view_count=db.KBArticle.view_count + 2).where(db.KBArticle.id == a.id).execute()
    rows = kb_analytics.dashboard_rows()
    assert rows[0]["raw_view_count"] == 2
    assert rows[0]["unique_views"] == 1


# ── admin /kb/dashboard route (server/routes/admin/kb.py) ───────────────────

def test_admin_kb_dashboard_reports_tracking_mode_and_articles():
    admin = _admin()
    _article("Doc A")
    result = kb_routes.admin_kb_dashboard(admin=admin)
    assert result["tracking_mode"] == "ip"
    assert len(result["articles"]) == 1


def test_admin_kb_dashboard_reflects_identity_tracking_mode():
    admin = _admin()
    _set_setting("kb_view_tracking_mode", "identity")
    result = kb_routes.admin_kb_dashboard(admin=admin)
    assert result["tracking_mode"] == "identity"


# ── server/main.py: public_config() Home/feedback keys ───────────────────────

def test_public_config_kb_enabled_false_with_no_published_articles():
    import server.main as m
    _article("Draft only", published=False)
    assert m.public_config()["kb_enabled"] is False


def test_public_config_kb_enabled_true_with_a_published_article():
    import server.main as m
    _article("Live article", published=True)
    assert m.public_config()["kb_enabled"] is True


def test_public_config_home_and_feedback_defaults():
    import server.main as m
    cfg = m.public_config()
    assert cfg["home_tab_enabled"] is True
    assert cfg["home_articles_count"] == 5
    assert cfg["kb_feedback_enabled"] is True
    assert cfg["kb_feedback_position"] == "bottom"


def test_public_config_home_settings_respect_overrides():
    import server.main as m
    _set_setting("home_tab_enabled", "false")
    _set_setting("home_articles_count", "8")
    _set_setting("kb_feedback_enabled", "false")
    _set_setting("kb_feedback_position", "top")
    cfg = m.public_config()
    assert cfg["home_tab_enabled"] is False
    assert cfg["home_articles_count"] == 8
    assert cfg["kb_feedback_enabled"] is False
    assert cfg["kb_feedback_position"] == "top"


def test_public_config_home_articles_count_falls_back_on_bad_value():
    import server.main as m
    _set_setting("home_articles_count", "not-a-number")
    assert m.public_config()["home_articles_count"] == 5


# ── public KB HTTP routes (server/routes/kb.py) ──────────────────────────────

@pytest.fixture
def client():
    import server.main as m
    from server import ratelimit
    ratelimit._store.clear()
    yield TestClient(m.app)
    ratelimit._store.clear()


def test_latest_endpoint_orders_by_recency_and_excludes_drafts(client):
    older = _article("Older news")
    db.KBArticle.update(created_at=utcnow() - timedelta(hours=1)).where(db.KBArticle.id == older.id).execute()
    newer = _article("Newer news")
    _article("Draft news", published=False)

    r = client.get("/api/kb/latest?limit=5")
    assert r.status_code == 200
    ids = [a["id"] for a in r.json()]
    assert newer.id in ids
    assert older.id in ids
    assert all(a["title"] != "Draft news" for a in r.json())
    assert ids.index(newer.id) < ids.index(older.id)


def test_latest_endpoint_clamps_limit():
    import server.main as m
    for i in range(3):
        _article(f"Article {i}")
    c = TestClient(m.app)
    r = c.get("/api/kb/latest?limit=999")
    assert len(r.json()) <= 20


def test_get_article_increments_raw_count_and_dedups_unique_view(client):
    a = _article()
    r1 = client.get(f"/api/kb/articles/{a.id}")
    r2 = client.get(f"/api/kb/articles/{a.id}")
    assert r1.status_code == 200 and r2.status_code == 200
    fresh = db.KBArticle.get(db.KBArticle.id == a.id)
    assert fresh.view_count == 2
    # TestClient always uses the same client IP, so ip-mode dedup collapses
    # both hits into a single unique view.
    assert kb_analytics.article_stats(a.id)["unique_views"] == 1


def test_get_article_response_includes_feedback_counts(client):
    a = _article()
    kb_analytics.record_feedback(a.id, _FakeRequest("9.9.9.9"), True)
    r = client.get(f"/api/kb/articles/{a.id}")
    body = r.json()
    assert body["helpful_count"] == 1
    assert body["not_helpful_count"] == 0


def test_get_unpublished_article_404s(client):
    a = _article(published=False)
    r = client.get(f"/api/kb/articles/{a.id}")
    assert r.status_code == 404


def test_feedback_endpoint_records_vote(client):
    a = _article()
    r = client.post(f"/api/kb/articles/{a.id}/feedback", json={"is_helpful": True, "visitor_email": ""})
    assert r.status_code == 200
    body = r.json()
    assert body["helpful_count"] == 1
    assert body["your_vote"] is True


def test_feedback_endpoint_unpublished_article_404s(client):
    a = _article(published=False)
    r = client.post(f"/api/kb/articles/{a.id}/feedback", json={"is_helpful": True})
    assert r.status_code == 404


def test_feedback_endpoint_unknown_article_404s(client):
    r = client.post("/api/kb/articles/999999/feedback", json={"is_helpful": True})
    assert r.status_code == 404
