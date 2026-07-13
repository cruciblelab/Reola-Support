"""
Knowledge Base view/feedback analytics.

KBArticle.view_count (server/database.py) is left untouched as a raw,
undeduped hit counter — every fetch increments it, same as before this
module existed. This module adds a second, deduped layer on top:

  • KBArticleView — one row per (article, visitor) unique view, for the
    admin dashboard's "unique views" number.
  • KBArticleFeedback — one row per (article, visitor) helpful/not-helpful
    vote; a second vote from the same visitor updates the row instead of
    inserting a new one.

"Visitor" is resolved to a dedup key by tracking_mode(), an admin-chosen
Setting ("ip" or "identity"):
  • ip       — hash of server.seclog.client_ip(request).
  • identity — hash of the visitor's email, when the widget has one
    (from the pre-chat form or the Home tab's name/email capture).
    Falls back to IP for any hit where no email is known yet, so a
    visitor who hasn't identified themselves is still counted once.

Either way the dedup key is a truncated SHA-256 hash, never the raw
IP/email — mirrors server/fingerprint.py's hash-don't-store-raw convention.
"""
from __future__ import annotations
import hashlib
from typing import List

from peewee import IntegrityError, fn

from .clock import utcnow
from .database import database, KBArticle, KBArticleView, KBArticleFeedback
from . import seclog


def tracking_mode() -> str:
    from .settings_cache import get_settings
    mode = get_settings().get("kb_view_tracking_mode", "ip")
    return "identity" if mode == "identity" else "ip"


def _dedup_key(request, visitor_email: str, mode: str) -> str:
    email = (visitor_email or "").strip().lower()
    if mode == "identity" and email:
        raw = "kb_identity:" + email
    else:
        raw = "kb_ip:" + seclog.client_ip(request)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def record_view(article_id: int, request, visitor_email: str = "") -> bool:
    """Record a unique view. Returns True the first time this visitor has
    viewed this article, False on a repeat view (no row inserted)."""
    key = _dedup_key(request, visitor_email, tracking_mode())
    try:
        with database.atomic():
            KBArticleView.create(article=article_id, dedup_key=key)
        return True
    except IntegrityError:
        return False


def record_feedback(article_id: int, request, is_helpful: bool, visitor_email: str = "") -> dict:
    """Record or update a helpful/not-helpful vote, then return the
    article's updated feedback counts plus this visitor's resulting vote."""
    key = _dedup_key(request, visitor_email, tracking_mode())
    now = utcnow()
    (KBArticleFeedback.insert(article=article_id, dedup_key=key, is_helpful=is_helpful,
                               created_at=now, updated_at=now)
     .on_conflict(conflict_target=[KBArticleFeedback.article, KBArticleFeedback.dedup_key],
                  update={KBArticleFeedback.is_helpful: is_helpful, KBArticleFeedback.updated_at: now})
     .execute())
    stats = article_stats(article_id)
    stats["your_vote"] = is_helpful
    return stats


def article_stats(article_id: int) -> dict:
    helpful = (KBArticleFeedback.select()
               .where(KBArticleFeedback.article == article_id, KBArticleFeedback.is_helpful == True)
               .count())
    not_helpful = (KBArticleFeedback.select()
                   .where(KBArticleFeedback.article == article_id, KBArticleFeedback.is_helpful == False)
                   .count())
    unique_views = KBArticleView.select().where(KBArticleView.article == article_id).count()
    return {"unique_views": unique_views, "helpful_count": helpful, "not_helpful_count": not_helpful}


def dashboard_rows() -> List[dict]:
    """Per-article stats for the admin dashboard, batched (one grouped query
    per table, not one query per article)."""
    view_counts = {
        row.article_id: row.cnt
        for row in (KBArticleView
                    .select(KBArticleView.article, fn.COUNT(KBArticleView.id).alias("cnt"))
                    .group_by(KBArticleView.article))
    }
    helpful_counts: dict = {}
    not_helpful_counts: dict = {}
    for row in (KBArticleFeedback
                .select(KBArticleFeedback.article, KBArticleFeedback.is_helpful,
                        fn.COUNT(KBArticleFeedback.id).alias("cnt"))
                .group_by(KBArticleFeedback.article, KBArticleFeedback.is_helpful)):
        (helpful_counts if row.is_helpful else not_helpful_counts)[row.article_id] = row.cnt

    rows = []
    for a in KBArticle.select().order_by(KBArticle.order, KBArticle.id):
        rows.append({
            "id": a.id,
            "title": a.title,
            "category_id": getattr(a, "category_id", None),
            "is_published": a.is_published,
            "raw_view_count": a.view_count,
            "unique_views": view_counts.get(a.id, 0),
            "helpful_count": helpful_counts.get(a.id, 0),
            "not_helpful_count": not_helpful_counts.get(a.id, 0),
        })
    return rows
