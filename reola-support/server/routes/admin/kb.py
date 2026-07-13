from __future__ import annotations
from fastapi import HTTPException, Depends
from typing import Optional, Dict, Any

from ...database import KBCategory, KBArticle, Agent
from ...auth import require_permission
from ...clock import utcnow
from ... import kb_analytics, kb_slugs

from ._base import router, _audit, _was_set
from ._schemas import *  # noqa: F401,F403  (request models)


def _kb_category_summary(c: KBCategory) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "icon": c.icon,
        "order": c.order,
        "article_count": KBArticle.select().where(KBArticle.category_id == c.id).count(),
    }


def _kb_article_summary(a: KBArticle) -> dict:
    return {
        "id": a.id,
        "title": a.title,
        "category_id": getattr(a, "category_id", None),
        "is_published": a.is_published,
        "order": a.order,
        "view_count": a.view_count,
        "slug": a.slug,
        "updated_at": a.updated_at.isoformat(),
    }


def _kb_article_full(a: KBArticle) -> dict:
    d = _kb_article_summary(a)
    d["body"] = a.body
    d["meta_title"] = a.meta_title
    d["meta_description"] = a.meta_description
    d["noindex"] = a.noindex
    return d


@router.get("/kb/categories")
def admin_list_kb_categories(admin: Agent = Depends(require_permission("manage_kb"))):
    return [_kb_category_summary(c) for c in KBCategory.select().order_by(KBCategory.order, KBCategory.id)]


@router.post("/kb/categories")
def admin_create_kb_category(req: KBCategoryCreate, admin: Agent = Depends(require_permission("manage_kb"))):
    max_order = KBCategory.select().count()
    c = KBCategory.create(name=req.name, icon=req.icon or "📁", order=max_order)
    _audit(admin.display_name or admin.username, "kb_category_create", "kb_category", c.id, req.name)
    return {"id": c.id, "name": c.name}


@router.patch("/kb/categories/{category_id}")
def admin_update_kb_category(category_id: int, req: KBCategoryUpdate, admin: Agent = Depends(require_permission("manage_kb"))):
    c = KBCategory.get_or_none(KBCategory.id == category_id)
    if not c:
        raise HTTPException(404, "Category not found")
    updates: Dict[str, Any] = {}
    if req.name is not None: updates["name"] = req.name
    if req.icon is not None: updates["icon"] = req.icon
    if req.order is not None: updates["order"] = req.order
    if updates:
        KBCategory.update(**updates).where(KBCategory.id == category_id).execute()
    return {"ok": True}


@router.delete("/kb/categories/{category_id}")
def admin_delete_kb_category(category_id: int, admin: Agent = Depends(require_permission("manage_kb"))):
    KBArticle.update(category_id=None).where(KBArticle.category_id == category_id).execute()
    KBCategory.delete().where(KBCategory.id == category_id).execute()
    _audit(admin.display_name or admin.username, "kb_category_delete", "kb_category", category_id)
    return {"ok": True}


@router.get("/kb/articles")
def admin_list_kb_articles(admin: Agent = Depends(require_permission("manage_kb"))):
    return [_kb_article_summary(a) for a in KBArticle.select().order_by(KBArticle.order, KBArticle.id)]


@router.get("/kb/articles/{article_id}")
def admin_get_kb_article(article_id: int, admin: Agent = Depends(require_permission("manage_kb"))):
    a = KBArticle.get_or_none(KBArticle.id == article_id)
    if not a:
        raise HTTPException(404, "Article not found")
    return _kb_article_full(a)


@router.post("/kb/articles")
def admin_create_kb_article(req: KBArticleCreate, admin: Agent = Depends(require_permission("manage_kb"))):
    max_order = KBArticle.select().where(KBArticle.category_id == req.category_id).count()
    a = KBArticle.create(
        title=req.title,
        body=req.body,
        category_id=req.category_id,
        is_published=req.is_published,
        order=max_order,
        meta_title=req.meta_title,
        meta_description=req.meta_description,
        noindex=req.noindex,
    )
    a.slug = kb_slugs.unique_slug(req.title, exclude_id=a.id) or f"article-{a.id}"
    a.save()
    _audit(admin.display_name or admin.username, "kb_article_create", "kb_article", a.id, req.title)
    return {"id": a.id, "title": a.title, "slug": a.slug}


@router.patch("/kb/articles/{article_id}")
def admin_update_kb_article(article_id: int, req: KBArticleUpdate, admin: Agent = Depends(require_permission("manage_kb"))):
    a = KBArticle.get_or_none(KBArticle.id == article_id)
    if not a:
        raise HTTPException(404, "Article not found")
    updates: Dict[str, Any] = {}
    if req.title is not None: updates["title"] = req.title
    if req.body is not None: updates["body"] = req.body
    # category_id's "uncategorized" state is represented as null, so it must
    # be applied even when explicitly cleared back to null.
    if _was_set(req, "category_id"): updates["category_id"] = req.category_id
    if req.is_published is not None: updates["is_published"] = req.is_published
    if req.order is not None: updates["order"] = req.order
    if req.meta_title is not None: updates["meta_title"] = req.meta_title
    if req.meta_description is not None: updates["meta_description"] = req.meta_description
    if req.noindex is not None: updates["noindex"] = req.noindex
    # Defensive backfill only — a slug is never regenerated once it exists,
    # even if the title changes later, so a live /kb/{slug} URL stays stable.
    if not a.slug:
        title_for_slug = updates.get("title", a.title)
        updates["slug"] = kb_slugs.unique_slug(title_for_slug, exclude_id=a.id) or f"article-{a.id}"
    if updates:
        updates["updated_at"] = utcnow()
        KBArticle.update(**updates).where(KBArticle.id == article_id).execute()
    return {"ok": True}


@router.delete("/kb/articles/{article_id}")
def admin_delete_kb_article(article_id: int, admin: Agent = Depends(require_permission("manage_kb"))):
    KBArticle.delete().where(KBArticle.id == article_id).execute()
    _audit(admin.display_name or admin.username, "kb_article_delete", "kb_article", article_id)
    return {"ok": True}


@router.get("/kb/dashboard")
def admin_kb_dashboard(admin: Agent = Depends(require_permission("manage_kb"))):
    return {
        "tracking_mode": kb_analytics.tracking_mode(),
        "articles": kb_analytics.dashboard_rows(),
    }
