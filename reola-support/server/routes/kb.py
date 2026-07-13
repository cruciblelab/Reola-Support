from __future__ import annotations
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from typing import Optional

from ..database import KBCategory, KBArticle
from ..config import config
from .. import kb_analytics, ratelimit

router = APIRouter(prefix="/api")


def _public_category(c: KBCategory, article_count: int) -> dict:
    return {"id": c.id, "name": c.name, "icon": c.icon, "article_count": article_count}


def _public_article_summary(a: KBArticle) -> dict:
    return {"id": a.id, "title": a.title, "category_id": getattr(a, "category_id", None)}


def _public_article_full(a: KBArticle) -> dict:
    d = _public_article_summary(a)
    d["body"] = a.body
    d["view_count"] = a.view_count
    stats = kb_analytics.article_stats(a.id)
    d["helpful_count"] = stats["helpful_count"]
    d["not_helpful_count"] = stats["not_helpful_count"]
    return d


@router.get("/kb/categories")
def list_kb_categories():
    """Only categories with at least one published article are visitor-facing —
    an empty category is an admin-in-progress state, not something to show."""
    cats = []
    for c in KBCategory.select().order_by(KBCategory.order, KBCategory.id):
        count = (KBArticle.select()
                 .where(KBArticle.category_id == c.id, KBArticle.is_published == True)
                 .count())
        if count > 0:
            cats.append(_public_category(c, count))
    return cats


@router.get("/kb/articles")
def list_kb_articles(category_id: int = None):
    q = KBArticle.select().where(KBArticle.is_published == True)
    if category_id is not None:
        q = q.where(KBArticle.category_id == category_id)
    q = q.order_by(KBArticle.order, KBArticle.id)
    return [_public_article_summary(a) for a in q]


@router.get("/kb/articles/{article_id}")
def get_kb_article(article_id: int, request: Request, visitor_email: str = ""):
    a = KBArticle.get_or_none(KBArticle.id == article_id, KBArticle.is_published == True)
    if not a:
        raise HTTPException(404, "Article not found")
    KBArticle.update(view_count=KBArticle.view_count + 1).where(KBArticle.id == article_id).execute()
    kb_analytics.record_view(article_id, request, visitor_email)
    return _public_article_full(a)


@router.get("/kb/latest")
def latest_kb_articles(limit: int = 5):
    """Most recently published articles/news, for the widget's Home tab feed
    — recency-ordered, unlike /kb/articles which uses the admin-curated
    category order."""
    limit = max(1, min(limit, 20))
    articles = (KBArticle.select()
                .where(KBArticle.is_published == True)
                .order_by(KBArticle.created_at.desc())
                .limit(limit))
    return [_public_article_summary(a) for a in articles]


class KBFeedbackRequest(BaseModel):
    is_helpful: bool
    visitor_email: Optional[str] = Field(default="", max_length=255)


@router.post("/kb/articles/{article_id}/feedback")
def submit_kb_feedback(article_id: int, req: KBFeedbackRequest, request: Request):
    from .. import seclog
    a = KBArticle.get_or_none(KBArticle.id == article_id, KBArticle.is_published == True)
    if not a:
        raise HTTPException(404, "Article not found")
    if not ratelimit.allow(
        f"kb-feedback:{seclog.client_ip(request)}",
        max_count=config.rate_limits.kb_feedback_max,
        window_seconds=config.rate_limits.kb_feedback_window_seconds,
    ):
        raise HTTPException(429, "Too many votes — please try again later.")
    return kb_analytics.record_feedback(article_id, request, req.is_helpful, req.visitor_email or "")


@router.get("/kb/search")
def search_kb_articles(q: str = ""):
    q = (q or "").strip()[:200]
    if not q:
        return []
    articles = (KBArticle.select()
                .where(KBArticle.is_published == True,
                       (KBArticle.title.contains(q) | KBArticle.body.contains(q)))
                .order_by(KBArticle.order, KBArticle.id)
                .limit(30))
    return [_public_article_summary(a) for a in articles]
