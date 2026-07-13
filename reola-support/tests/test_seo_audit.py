"""Unit tests for the product-side SEO audit engine (server/seo_audit.py):
on-page scoring of KB articles / static pages against the portal's narrow
markdown renderer, and bare-external-URL extraction."""
import pytest

from server import database as db
from server import seo_audit


@pytest.fixture(autouse=True)
def _reset():
    db.init_db()
    db.KBArticle.delete().execute()
    yield
    db.KBArticle.delete().execute()


def _article(**kw):
    defaults = dict(title="A Title", body="", slug="a-slug", is_published=True,
                    meta_title="", meta_description="", noindex=False)
    defaults.update(kw)
    return db.KBArticle.create(**defaults)


def test_healthy_article_scores_high():
    a = _article(
        title="How to reset your account password from the dashboard",
        slug="reset-password",
        meta_description="A clear, complete walkthrough of resetting your account password from the "
                         "dashboard settings screen in a couple of minutes.",
        body="## Steps\n\nOpen settings. " + "Follow the steps carefully here for a while. " * 40,
    )
    r = seo_audit.audit_item(a, kind="article")
    assert r["score"] >= 85 and r["grade"] in ("A", "B")
    by = {c["id"]: c for c in r["checks"]}
    assert by["title"]["status"] == "pass"
    assert by["description"]["status"] == "pass"
    assert by["words"]["status"] == "pass"


def test_missing_title_and_description_fail():
    a = _article(title="", meta_description="", body="tiny")
    by = {c["id"]: c for c in seo_audit.audit_item(a, kind="article")["checks"]}
    assert by["title"]["status"] == "fail"
    assert by["description"]["status"] in ("fail", "warn")


def test_published_but_noindex_warns():
    a = _article(is_published=True, noindex=True, body="## H\n\n" + "word " * 300,
                 meta_description="x" * 90)
    by = {c["id"]: c for c in seo_audit.audit_item(a, kind="article")["checks"]}
    assert by["index"]["status"] == "warn"


def test_body_h1_flagged_as_competing():
    a = _article(body="# A top level heading\n\nsome text")
    by = {c["id"]: c for c in seo_audit.audit_item(a, kind="article")["checks"]}
    assert by["body_h1"]["status"] == "warn"


def test_thin_content_warns():
    a = _article(body="Just a handful of words.")
    by = {c["id"]: c for c in seo_audit.audit_item(a, kind="article")["checks"]}
    assert by["words"]["status"] == "warn"


def test_score_is_bounded():
    for i, body in enumerate(("", "# H\n\nshort", "## Good\n\n" + "word " * 400)):
        r = seo_audit.audit_item(_article(slug=f"s{i}", body=body), kind="article")
        assert 0 <= r["score"] <= 100


def test_audit_summary_orders_worst_first():
    _article(slug="good", title="A perfectly reasonable and rankable title here",
             meta_description="A description of a healthy length sitting nicely inside the snippet band.",
             body="## H\n\n" + "word " * 400)
    _article(slug="bad", title="", meta_description="", body="x")
    s = seo_audit.audit_summary([(a, "article") for a in db.KBArticle.select()])
    assert s["count"] == 2
    assert s["items"][0]["score"] <= s["items"][1]["score"]


def test_extract_external_urls():
    urls = seo_audit.extract_external_urls("See https://example.com/docs and http://foo.test/x, done.")
    assert "https://example.com/docs" in urls
    assert "http://foo.test/x" in urls
    # De-duped
    assert len(seo_audit.extract_external_urls("a https://x.test b https://x.test")) == 1
