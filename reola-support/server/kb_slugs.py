"""KB article slug generation. Mirrors reola_license_server/content.py's
slugify()/uniqueness-resolution logic (ported, not imported — reola-support
and reola_license_server are separate deployable services with no shared Python
path)."""
from __future__ import annotations
import re

_SLUG_MAX = 80

_TRANS = str.maketrans({
    "ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c",
    "â": "a", "î": "i", "û": "u", "é": "e", "è": "e", "ê": "e",
    "á": "a", "à": "a", "ñ": "n",
})


def slugify(text: str) -> str:
    """Best-effort slug from a title: lowercase, transliterated, ASCII
    alnum runs joined by single hyphens, trimmed. May return "" for input
    with no usable characters (e.g. emoji-only) — callers must handle that."""
    text = (text or "").lower().translate(_TRANS)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")[:_SLUG_MAX].strip("-")


def unique_slug(title: str, *, exclude_id=None) -> str:
    """Derive a slug from `title` and suffix -2, -3, … until it doesn't
    collide with any other KBArticle's slug. Returns "" if `title` had no
    usable characters — the caller decides the fallback (e.g. "article-{id}")."""
    from .database import KBArticle  # local import: avoid a circular import at module load time
    base = slugify(title)
    if not base:
        return ""
    slug = base
    n = 2
    while True:
        clash = KBArticle.get_or_none(KBArticle.slug == slug)
        if not clash or clash.id == exclude_id:
            return slug
        slug = f"{base}-{n}"[:_SLUG_MAX]
        n += 1
