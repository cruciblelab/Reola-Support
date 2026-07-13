"""Custom static pages (Privacy Policy, Terms of Service, etc.) served at
/p/{slug} by server/routes/portal.py. Separate from KBArticle (routes/admin/
kb.py) since these aren't help-center content, but reuses its slug/SEO-field
shape and the same kb_slugs.slugify() transliteration.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field

from ...database import Agent, StaticPage
from ...auth import require_permission
from ...clock import utcnow
from ... import kb_slugs

from ._base import router, _audit

# Starter bodies an admin can pick from when creating a page — a skeleton to
# customize, not legal advice. Kept short/generic on purpose.
STATIC_PAGE_TEMPLATES: dict = {
    "blank": {"title": "", "body": ""},
    "privacy_policy": {
        "title": "Privacy Policy",
        "body": (
            "# Privacy Policy\n"
            "This page explains what information we collect when you use our support chat, "
            "how we use it, and the choices you have.\n\n"
            "## Information we collect\n"
            "When you contact us, we may collect your name, email address, and the contents "
            "of your messages.\n\n"
            "## How we use it\n"
            "We use this information to respond to your questions and improve our support.\n\n"
            "## Contact us\n"
            "If you have questions about this policy, contact us through the chat widget."
        ),
    },
    "terms_of_service": {
        "title": "Terms of Service",
        "body": (
            "# Terms of Service\n"
            "By using our support chat, you agree to the following terms.\n\n"
            "## Acceptable use\n"
            "Please don't use this chat for spam, abuse, or illegal activity.\n\n"
            "## Availability\n"
            "We aim to respond promptly but don't guarantee uninterrupted availability.\n\n"
            "## Changes\n"
            "We may update these terms from time to time."
        ),
    },
    "cookie_policy": {
        "title": "Cookie Policy",
        "body": (
            "# Cookie Policy\n"
            "This page explains how we use cookies on our support portal and chat widget.\n\n"
            "## What are cookies\n"
            "Cookies are small files stored on your device to remember your preferences.\n\n"
            "## How we use them\n"
            "We use cookies to keep your chat session and preferences across visits."
        ),
    },
    "about_us": {
        "title": "About Us",
        "body": (
            "# About Us\n"
            "Tell your visitors who you are and what you do.\n\n"
            "## Our mission\n"
            "Describe your company's mission here.\n\n"
            "## Get in touch\n"
            "Use the chat widget to reach our team."
        ),
    },
    "contact": {
        "title": "Contact Us",
        "body": (
            "# Contact Us\n"
            "We'd love to hear from you.\n\n"
            "## Chat with us\n"
            "Use the chat widget in the corner of any page to reach our support team.\n\n"
            "## Other ways to reach us\n"
            "Add your email address, phone number, or office hours here."
        ),
    },
    "refund_policy": {
        "title": "Refund Policy",
        "body": (
            "# Refund Policy\n"
            "Describe your refund and cancellation policy here.\n\n"
            "## Eligibility\n"
            "Explain which purchases are eligible for a refund and within what timeframe.\n\n"
            "## How to request a refund\n"
            "Explain how a customer should contact you to request a refund."
        ),
    },
}


def _page_summary(p: StaticPage) -> dict:
    return {
        "id": p.id, "slug": p.slug, "title": p.title,
        "is_published": p.is_published, "updated_at": p.updated_at.isoformat(),
    }


def _page_full(p: StaticPage) -> dict:
    d = _page_summary(p)
    d["body"] = p.body
    d["meta_title"] = p.meta_title
    d["meta_description"] = p.meta_description
    d["noindex"] = p.noindex
    return d


def _unique_static_page_slug(title: str, *, exclude_id: Optional[int] = None) -> str:
    base = kb_slugs.slugify(title)
    if not base:
        return ""
    slug = base
    n = 2
    while True:
        clash = StaticPage.get_or_none(StaticPage.slug == slug)
        if not clash or clash.id == exclude_id:
            return slug
        slug = f"{base}-{n}"[:80]
        n += 1


@router.get("/static-pages/templates")
def list_static_page_templates(admin: Agent = Depends(require_permission("manage_static_pages"))):
    return {key: {"title": t["title"]} for key, t in STATIC_PAGE_TEMPLATES.items()}


@router.get("/static-pages/templates/{key}")
def get_static_page_template(key: str, admin: Agent = Depends(require_permission("manage_static_pages"))):
    t = STATIC_PAGE_TEMPLATES.get(key)
    if not t:
        raise HTTPException(404, "Template not found")
    return t


@router.get("/static-pages")
def list_static_pages(admin: Agent = Depends(require_permission("manage_static_pages"))):
    return [_page_summary(p) for p in StaticPage.select().order_by(StaticPage.title)]


@router.get("/static-pages/{page_id}")
def get_static_page(page_id: int, admin: Agent = Depends(require_permission("manage_static_pages"))):
    p = StaticPage.get_or_none(StaticPage.id == page_id)
    if not p:
        raise HTTPException(404, "Page not found")
    return _page_full(p)


class StaticPageCreate(BaseModel):
    title: str = Field(max_length=200)
    body: str = Field(default="", max_length=100_000)
    is_published: bool = True
    meta_title: str = Field(default="", max_length=200)
    meta_description: str = Field(default="", max_length=300)
    noindex: bool = False


class StaticPageUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    body: Optional[str] = Field(default=None, max_length=100_000)
    is_published: Optional[bool] = None
    meta_title: Optional[str] = Field(default=None, max_length=200)
    meta_description: Optional[str] = Field(default=None, max_length=300)
    noindex: Optional[bool] = None


@router.post("/static-pages")
def create_static_page(req: StaticPageCreate, admin: Agent = Depends(require_permission("manage_static_pages"))):
    p = StaticPage.create(
        title=req.title, body=req.body, is_published=req.is_published,
        meta_title=req.meta_title, meta_description=req.meta_description, noindex=req.noindex,
    )
    p.slug = _unique_static_page_slug(req.title, exclude_id=p.id) or f"page-{p.id}"
    p.save()
    _audit(admin.display_name or admin.username, "static_page_create", "static_page", p.id, req.title)
    return {"id": p.id, "title": p.title, "slug": p.slug}


@router.patch("/static-pages/{page_id}")
def update_static_page(page_id: int, req: StaticPageUpdate, admin: Agent = Depends(require_permission("manage_static_pages"))):
    p = StaticPage.get_or_none(StaticPage.id == page_id)
    if not p:
        raise HTTPException(404, "Page not found")
    updates: Dict[str, Any] = {}
    if req.title is not None: updates["title"] = req.title
    if req.body is not None: updates["body"] = req.body
    if req.is_published is not None: updates["is_published"] = req.is_published
    if req.meta_title is not None: updates["meta_title"] = req.meta_title
    if req.meta_description is not None: updates["meta_description"] = req.meta_description
    if req.noindex is not None: updates["noindex"] = req.noindex
    # Defensive backfill only — never overwrite an existing slug, same
    # stable-URL invariant as KBArticle.
    if not p.slug:
        title_for_slug = updates.get("title", p.title)
        updates["slug"] = _unique_static_page_slug(title_for_slug, exclude_id=p.id) or f"page-{p.id}"
    if updates:
        updates["updated_at"] = utcnow()
        StaticPage.update(**updates).where(StaticPage.id == page_id).execute()
    _audit(admin.display_name or admin.username, "static_page_update", "static_page", page_id, "")
    return {"ok": True}


@router.delete("/static-pages/{page_id}")
def delete_static_page(page_id: int, admin: Agent = Depends(require_permission("manage_static_pages"))):
    StaticPage.delete().where(StaticPage.id == page_id).execute()
    _audit(admin.display_name or admin.username, "static_page_delete", "static_page", page_id, "")
    return {"ok": True}
