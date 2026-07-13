"""Tests for the public support portal (server/routes/portal.py): slug
generation (server/kb_slugs.py, server/database.py's backfill), the
markdown port (server/kb_render.py), and the portal's HTTP routes (/kb,
/kb/{slug}, /sitemap.xml, /robots.txt) including the kb_portal_enabled
setting toggle.
"""
import pytest
from fastapi.testclient import TestClient

from server import database as db
from server import kb_render, kb_slugs, settings_cache
from server.clock import utcnow


def _clear():
    db.KBArticle.delete().execute()
    db.KBCategory.delete().execute()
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
    settings_cache.invalidate()


def _article(title="How to reset your password", body="Line one.", published=True, category_id=None, slug=""):
    a = db.KBArticle.create(title=title, body=body, is_published=published, category_id=category_id, slug=slug)
    if not slug:
        a.slug = kb_slugs.unique_slug(title, exclude_id=a.id) or f"article-{a.id}"
        a.save()
    return a


# ── kb_slugs ──────────────────────────────────────────────────────────────────

def test_slugify_transliterates_turkish_chars():
    assert kb_slugs.slugify("Şifremi Değiştir") == "sifremi-degistir"


def test_slugify_empty_for_no_usable_chars():
    assert kb_slugs.slugify("🎉🎉🎉") == ""


def test_unique_slug_suffixes_on_collision():
    db.KBArticle.create(title="X", body="", slug="reset-password")
    slug = kb_slugs.unique_slug("Reset Password")
    assert slug == "reset-password-2"


def test_unique_slug_excludes_own_id():
    a = db.KBArticle.create(title="X", body="", slug="reset-password")
    slug = kb_slugs.unique_slug("Reset Password", exclude_id=a.id)
    assert slug == "reset-password"


# ── database.py backfill ─────────────────────────────────────────────────────

def test_backfill_assigns_slugs_to_blank_rows():
    a1 = db.KBArticle.create(title="First article", body="", slug="")
    a2 = db.KBArticle.create(title="First article", body="", slug="")  # same title -> collision
    db._backfill_kb_article_slugs()
    a1 = db.KBArticle.get_by_id(a1.id)
    a2 = db.KBArticle.get_by_id(a2.id)
    assert a1.slug == "first-article"
    assert a2.slug == "first-article-2"


def test_backfill_falls_back_to_article_id_for_unusable_title():
    a = db.KBArticle.create(title="🎉🎉🎉", body="", slug="")
    db._backfill_kb_article_slugs()
    a = db.KBArticle.get_by_id(a.id)
    assert a.slug == f"article-{a.id}"


def test_backfill_is_idempotent_and_never_touches_existing_slug():
    a = db.KBArticle.create(title="Something", body="", slug="custom-slug")
    db._backfill_kb_article_slugs()
    assert db.KBArticle.get_by_id(a.id).slug == "custom-slug"


# ── kb_render ─────────────────────────────────────────────────────────────────

def test_render_matches_widget_markdown_subset():
    html = kb_render.render("# Title\nSome **bold** and *italic* and `code`.")
    assert '<h1 id="st-h-title">Title</h1>' in html
    assert "<strong>bold</strong>" in html
    assert "<em>italic</em>" in html
    assert "code" in html and "<code" in html


def test_render_escapes_html_in_plain_text():
    html = kb_render.render("<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_render_dedupes_heading_ids():
    html = kb_render.render("# Same\nbody\n# Same")
    assert 'id="st-h-same"' in html
    assert 'id="st-h-same-2"' in html


def test_plain_excerpt_strips_markdown_and_truncates():
    excerpt = kb_render.plain_excerpt("# Heading\n**bold** text " + "x" * 300, limit=50)
    assert "#" not in excerpt
    assert "**" not in excerpt
    assert len(excerpt) <= 50


# ── HTTP: admin create/update auto-generates + preserves slug ────────────────

def test_admin_create_article_auto_generates_slug():
    from server.routes.admin import kb as kb_routes
    from server.routes.admin._schemas import KBArticleCreate
    admin = db.Agent.create(username="kb_admin", password_hash="x", role="admin")
    result = kb_routes.admin_create_kb_article(
        KBArticleCreate(title="Getting Started Guide", body="hello", category_id=None, is_published=True),
        admin=admin,
    )
    a = db.KBArticle.get_by_id(result["id"])
    assert a.slug == "getting-started-guide"
    assert result["slug"] == "getting-started-guide"


def test_admin_update_never_regenerates_existing_slug():
    from server.routes.admin import kb as kb_routes
    from server.routes.admin._schemas import KBArticleUpdate
    admin = db.Agent.create(username="kb_admin2", password_hash="x", role="admin")
    a = _article(title="Original Title", slug="original-title")
    kb_routes.admin_update_kb_article(a.id, KBArticleUpdate(title="Totally Different Title"), admin=admin)
    assert db.KBArticle.get_by_id(a.id).slug == "original-title"


# ── HTTP: portal routes ───────────────────────────────────────────────────────

def test_kb_index_lists_categories_with_published_articles(client):
    cat = db.KBCategory.create(name="Billing", icon="💳")
    _article("Invoice question", category_id=cat.id)
    empty_cat = db.KBCategory.create(name="Empty", icon="📁")  # no published articles -> hidden
    r = client.get("/kb")
    assert r.status_code == 200
    assert "Billing" in r.text
    assert "Empty" not in r.text


def test_kb_index_excludes_unpublished_articles(client):
    _article("Published one", published=True)
    _article("Draft one", published=False)
    r = client.get("/kb")
    assert "Published one" in r.text
    assert "Draft one" not in r.text


def test_kb_article_page_renders_body_and_title(client):
    a = _article("How to reset your password", body="# Steps\nDo **this**.")
    r = client.get(f"/kb/{a.slug}")
    assert r.status_code == 200
    assert "How to reset your password" in r.text
    assert "<strong>this</strong>" in r.text
    assert 'id="st-h-steps"' in r.text


def test_kb_article_unpublished_404s(client):
    a = _article("Hidden", published=False)
    r = client.get(f"/kb/{a.slug}")
    assert r.status_code == 404


def test_kb_unknown_slug_404s(client):
    r = client.get("/kb/does-not-exist")
    assert r.status_code == 404


def test_kb_portal_disabled_via_setting_404s(client):
    db.Setting.insert(key="kb_portal_enabled", value="false", updated_at=utcnow()).execute()
    settings_cache.invalidate()
    a = _article()
    assert client.get("/kb").status_code == 404
    assert client.get(f"/kb/{a.slug}").status_code == 404


def test_sitemap_includes_published_articles_only(client):
    a = _article("Visible", published=True)
    _article("Hidden", published=False)
    r = client.get("/sitemap.xml")
    assert r.status_code == 200
    assert f"/kb/{a.slug}" in r.text
    assert "Hidden" not in r.text


def test_robots_txt_is_not_blocked_by_sensitive_extension_middleware(client):
    """Regression: server/middleware.py's block_sensitive_paths blocks any
    path ending in .txt (requirements.txt etc.) — /robots.txt must be
    explicitly whitelisted or every crawler request 404s before ever
    reaching this router."""
    r = client.get("/robots.txt")
    assert r.status_code == 200
    assert "User-agent: *" in r.text
    assert "Sitemap:" in r.text


def test_canonical_url_has_no_doubled_scheme(client, monkeypatch):
    """Regression: config.yml's own shipped example for site.domain already
    includes a scheme ("https://yoursite.com"); _public_origin must not
    double it into "http://https://...")."""
    from server.config import config
    monkeypatch.setattr(config.site, "domain", "https://yoursite.com")
    a = _article()
    r = client.get(f"/kb/{a.slug}")
    assert "http://https://" not in r.text
    assert 'href="https://yoursite.com/kb/' in r.text


# ── SEO admin settings (server/routes/admin/seo.py) ──────────────────────────

def test_seo_settings_get_returns_all_keys_blank_by_default():
    from server.routes.admin import seo as seo_routes
    admin = db.Agent.create(username="seo_admin1", password_hash="x", role="admin")
    result = seo_routes.get_seo_settings(admin=admin)
    assert result["seo_site_description"] == ""
    assert result["seo_twitter_card"] == ""


def test_seo_settings_update_persists_and_returns():
    from server.routes.admin import seo as seo_routes
    from server.routes.admin._schemas import SeoSettingsUpdate
    admin = db.Agent.create(username="seo_admin2", password_hash="x", role="admin")
    result = seo_routes.update_seo_settings(
        SeoSettingsUpdate(seo_site_description="Our help center", seo_twitter_card="summary_large_image"),
        admin=admin,
    )
    assert result["seo_site_description"] == "Our help center"
    assert result["seo_twitter_card"] == "summary_large_image"
    fetched = seo_routes.get_seo_settings(admin=admin)
    assert fetched["seo_site_description"] == "Our help center"


def test_seo_settings_rejects_bad_og_image_scheme():
    from server.routes.admin import seo as seo_routes
    from server.routes.admin._schemas import SeoSettingsUpdate
    from fastapi import HTTPException
    admin = db.Agent.create(username="seo_admin3", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        seo_routes.update_seo_settings(SeoSettingsUpdate(seo_og_image_url="javascript:alert(1)"), admin=admin)
    assert exc.value.status_code == 400


def test_seo_identity_fields_are_saveable():
    from server.routes.admin import seo as seo_routes
    from server.routes.admin._schemas import SeoSettingsUpdate
    admin = db.Agent.create(username="seo_admin5", password_hash="x", role="admin")
    result = seo_routes.update_seo_settings(SeoSettingsUpdate(seo_theme_color="#123456"), admin=admin)
    assert result["seo_theme_color"] == "#123456"


def test_seo_settings_requires_manage_settings_permission():
    from server.auth import require_permission
    from fastapi import HTTPException
    agent = db.Agent.create(username="seo_no_perm", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_settings")
    with pytest.raises(HTTPException):
        dep(agent=agent)


# ── Portal SEO wiring (server/routes/portal.py) ──────────────────────────────

def test_article_meta_overrides_used_when_set(client):
    a = _article("Original Title", body="Original body text.")
    from server.routes.admin import kb as kb_routes
    from server.routes.admin._schemas import KBArticleUpdate
    admin = db.Agent.create(username="seo_kb_admin", password_hash="x", role="admin")
    kb_routes.admin_update_kb_article(
        a.id, KBArticleUpdate(meta_title="Custom SEO Title", meta_description="Custom SEO description"),
        admin=admin,
    )
    r = client.get(f"/kb/{a.slug}")
    assert "Custom SEO Title" in r.text
    assert 'content="Custom SEO description"' in r.text


def test_noindex_article_gets_robots_meta_and_excluded_from_sitemap(client):
    a = _article("Private draft note")
    from server.routes.admin import kb as kb_routes
    from server.routes.admin._schemas import KBArticleUpdate
    admin = db.Agent.create(username="seo_kb_admin2", password_hash="x", role="admin")
    kb_routes.admin_update_kb_article(a.id, KBArticleUpdate(noindex=True), admin=admin)

    r = client.get(f"/kb/{a.slug}")
    assert 'name="robots" content="noindex, nofollow"' in r.text

    sm = client.get("/sitemap.xml")
    assert f"/kb/{a.slug}" not in sm.text


def test_custom_robots_txt_override_used_verbatim(client):
    from server.routes.admin import seo as seo_routes
    from server.routes.admin._schemas import SeoSettingsUpdate
    admin = db.Agent.create(username="seo_robots_admin", password_hash="x", role="admin")
    seo_routes.update_seo_settings(
        SeoSettingsUpdate(seo_robots_txt_custom="User-agent: *\nDisallow: /kb/secret\n"), admin=admin,
    )
    r = client.get("/robots.txt")
    assert r.text == "User-agent: *\nDisallow: /kb/secret\n"


def test_manifest_json_reflects_site_identity(client):
    from server.routes.admin import seo as seo_routes
    from server.routes.admin._schemas import SeoSettingsUpdate
    admin = db.Agent.create(username="seo_manifest_admin", password_hash="x", role="admin")
    seo_routes.update_seo_settings(SeoSettingsUpdate(seo_theme_color="#ff0000"), admin=admin)
    r = client.get("/manifest.json")
    assert r.status_code == 200
    body = r.json()
    assert body["theme_color"] == "#ff0000"
    assert body["start_url"] == "/kb"


def test_organization_and_article_json_ld_present(client):
    a = _article("Schema test article")
    r1 = client.get("/kb")
    assert '"@type": "Organization"' in r1.text
    r2 = client.get(f"/kb/{a.slug}")
    assert '"@type": "Article"' in r2.text
    assert '"headline": "Schema test article"' in r2.text


# ── Phase 4: TOC, breadcrumb, related articles, auto-links, RSS ─────────────

def test_extract_headings_returns_level_text_id():
    headings = kb_render.extract_headings("# Title\nbody\n## Sub\nmore")
    assert headings == [
        {"level": 1, "text": "Title", "id": "st-h-title"},
        {"level": 2, "text": "Sub", "id": "st-h-sub"},
    ]


def test_auto_link_titles_links_first_occurrence_only():
    html = kb_render.render(
        "See Reset Password Guide and also Reset Password Guide again.",
        auto_link_titles={"Reset Password Guide": "/kb/reset"},
    )
    assert html.count('<a href="/kb/reset">') == 1


def test_auto_link_skips_short_titles():
    html = kb_render.render("See FAQ for details.", auto_link_titles={"FAQ": "/kb/faq"})
    assert "<a href" not in html


def test_auto_link_skips_lines_with_backtick():
    html = kb_render.render("Run `Reset Password` in the console.", auto_link_titles={"Reset Password": "/kb/reset"})
    assert "<a href" not in html


def test_toc_appears_for_multiple_headings(client):
    a = _article("Guide", body="# First\nbody\n# Second\nmore")
    r = client.get(f"/kb/{a.slug}")
    assert "On this page" in r.text
    assert 'href="#st-h-first"' in r.text
    assert 'href="#st-h-second"' in r.text


def test_toc_absent_for_single_heading(client):
    a = _article("Guide", body="# Only heading\nbody")
    r = client.get(f"/kb/{a.slug}")
    assert "On this page" not in r.text


def test_breadcrumb_includes_category_and_article(client):
    cat = db.KBCategory.create(name="Billing", icon="💳")
    a = _article("Invoice question", category_id=cat.id)
    r = client.get(f"/kb/{a.slug}")
    assert "Help Center" in r.text
    assert "Billing" in r.text
    assert '"@type": "BreadcrumbList"' in r.text


def test_related_articles_same_category_excludes_self(client):
    cat = db.KBCategory.create(name="Billing", icon="💳")
    a1 = _article("Invoice question", category_id=cat.id)
    a2 = _article("Refund policy", category_id=cat.id)
    _article("Unrelated topic", category_id=None)
    r = client.get(f"/kb/{a1.slug}")
    assert "Related articles" in r.text
    assert "Refund policy" in r.text
    assert "Unrelated topic" not in r.text
    assert f">Invoice question<" not in r.text.split("Related articles")[1]


def test_no_related_section_without_category(client):
    a = _article("Standalone article", category_id=None)
    r = client.get(f"/kb/{a.slug}")
    assert "Related articles" not in r.text


def test_article_body_auto_links_other_article_titles(client):
    a1 = _article("Password Reset Guide", body="Full instructions here.")
    a2 = _article("Follow-up", body="See Password Reset Guide for details.")
    r = client.get(f"/kb/{a2.slug}")
    assert f'<a href="/kb/{a1.slug}">Password Reset Guide</a>' in r.text


def test_feed_xml_lists_published_articles(client):
    a = _article("Feed test article")
    _article("Hidden one", published=False)
    r = client.get("/kb/feed.xml")
    assert r.status_code == 200
    assert "Feed test article" in r.text
    assert "Hidden one" not in r.text
    assert r.headers["content-type"].startswith("application/rss+xml")


def test_feed_xml_excludes_noindex_articles(client):
    a = _article("Visible in feed")
    from server.routes.admin import kb as kb_routes
    from server.routes.admin._schemas import KBArticleUpdate
    hidden = _article("Noindex article")
    admin = db.Agent.create(username="feed_admin", password_hash="x", role="admin")
    kb_routes.admin_update_kb_article(hidden.id, KBArticleUpdate(noindex=True), admin=admin)
    r = client.get("/kb/feed.xml")
    assert "Visible in feed" in r.text
    assert "Noindex article" not in r.text


def test_rss_alternate_link_present_on_portal_pages(client):
    r = client.get("/kb")
    assert 'type="application/rss+xml"' in r.text
    assert 'href="/kb/feed.xml"' in r.text
