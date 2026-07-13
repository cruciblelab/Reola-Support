"""On-page SEO + accessibility auditor for the public support portal's
content — KB articles and standalone static pages.

Part of the optional SEO Tools feature (server/routes/admin/seo_tools.py). Given
a KBArticle or StaticPage, it renders exactly the HTML a visitor sees (through
kb_render.render, so the audit can never diverge from the live /kb/{slug} or
/p/{slug} page) and grades it against a fixed checklist: title length, meta
description length, a meta-title override for long titles, heading structure,
subheadings, content length, slug quality, and whether a published item is
accidentally hidden from search (noindex).

Adapted to the portal's DELIBERATELY NARROW markdown subset (see kb_render.py):
bodies can only contain #/##/### headings + bold/italic/code + escaped text —
no author images or arbitrary links — so this audit has no image-alt or
raw-link checks (there are none to have); the portal page itself renders the
item title as the page's single H1, so a body '#' heading is flagged as a
competing H1.

Deterministic, offline, stdlib + kb_render only — fast enough to grade every
item on one admin request, identical results every time. No headless browser.
"""
from __future__ import annotations

import re

from . import kb_render

# Same widely-cited on-page bands the license-server audit uses. Guidance, not
# hard rules — crossing one is a "warn" (points shaved), an absent/broken
# element is a "fail".
TITLE_MIN, TITLE_MAX = 30, 60
DESC_MIN, DESC_MAX = 70, 160
WORDS_MIN = 250   # a help article can be shorter than a blog post; softer floor


def _plain_text(body: str) -> str:
    """Rendered HTML → plain text, matching what a reader actually sees: render
    through kb_render (so it's exactly the portal output), strip tags, collapse
    whitespace."""
    html = kb_render.render(body or "")
    text = re.sub(r"<[^>]+>", " ", html)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", text).strip()


def _check(cid, label, status, detail, weight):
    return {"id": cid, "label": label, "status": status, "detail": detail, "weight": weight}


def audit_item(item, *, kind: str) -> dict:
    """Grade one KBArticle or StaticPage. kind is 'article' or 'page' (only
    affects wording + the public path shown). Returns
    {id, kind, slug, title, published, score, grade, checks, stats}."""
    title = (item.title or "").strip()
    meta_title = (getattr(item, "meta_title", "") or "").strip()
    meta_desc = (getattr(item, "meta_description", "") or "").strip()
    noindex = bool(getattr(item, "noindex", False))
    published = bool(getattr(item, "is_published", True))
    slug = getattr(item, "slug", "") or ""

    headings = kb_render.extract_headings(item.body or "")
    text = _plain_text(item.body or "")
    words = len(text.split()) if text else 0
    # The portal uses meta_description, or a body-derived excerpt, as the
    # page's <meta name="description"> — grade what actually ships.
    effective_desc = meta_desc or kb_render.plain_excerpt(item.body or "")

    checks = []

    # ── Title ────────────────────────────────────────────────────────────────
    tlen = len(title)
    if not title:
        checks.append(_check("title", "Title", "fail", "This item has no title.", 15))
    elif tlen < TITLE_MIN:
        checks.append(_check("title", "Title length", "warn",
            f"Title is {tlen} characters — under {TITLE_MIN}. A fuller title gives search "
            "engines more to rank on.", 15))
    elif tlen > TITLE_MAX and not meta_title:
        checks.append(_check("title", "Title length", "warn",
            f"Title is {tlen} characters — over {TITLE_MAX}, so it may be truncated in search "
            "results. Set a shorter SEO meta-title to control the snippet.", 15))
    else:
        checks.append(_check("title", "Title length", "pass",
            f"{tlen} characters" + (" (with a meta-title override)" if meta_title else "")
            + " — within the healthy range.", 15))

    # ── Meta description ──────────────────────────────────────────────────────
    dlen = len(effective_desc)
    if not effective_desc:
        checks.append(_check("description", "Meta description", "fail",
            "No description — search engines will invent a snippet from the page.", 15))
    elif not meta_desc:
        checks.append(_check("description", "Meta description", "warn",
            f"No custom description; the portal auto-generates one ({dlen} chars) from the body. "
            "Writing a purpose-built description controls the search snippet.", 15))
    elif dlen < DESC_MIN:
        checks.append(_check("description", "Meta description length", "warn",
            f"Description is {dlen} characters — under {DESC_MIN}. A fuller one uses more of the "
            "search snippet.", 15))
    elif dlen > DESC_MAX:
        checks.append(_check("description", "Meta description length", "warn",
            f"Description is {dlen} characters — over {DESC_MAX} and likely truncated. Tighten it.", 15))
    else:
        checks.append(_check("description", "Meta description length", "pass",
            f"{dlen} characters — within the {DESC_MIN}–{DESC_MAX} snippet band.", 15))

    # ── Search visibility (published + noindex is almost always a mistake). ───
    if published and noindex:
        checks.append(_check("index", "Search visibility", "warn",
            "This item is published but marked noindex — it's live for visitors yet hidden from "
            "search engines. Clear noindex unless that's intentional.", 12))
    else:
        checks.append(_check("index", "Search visibility", "pass",
            "Indexable by search engines." if published else "Draft — not public yet.", 12))

    # ── Body H1 (the portal page renders the title as the page's one H1). ─────
    body_h1s = [h for h in headings if h["level"] == 1]
    if body_h1s:
        checks.append(_check("body_h1", "Single H1", "warn",
            f"The body has {len(body_h1s)} top-level '#' heading(s). The item title is already "
            "the page's H1 — start body headings at '##'.", 10))
    else:
        checks.append(_check("body_h1", "Single H1", "pass",
            "No competing H1 in the body — the title is the sole H1.", 10))

    # ── Heading hierarchy + presence. ─────────────────────────────────────────
    skipped = None
    prev = 1  # the title is H1
    for h in headings:
        if h["level"] > prev + 1:
            skipped = (prev, h["level"]); break
        prev = h["level"]
    if not headings and words >= WORDS_MIN:
        checks.append(_check("headings", "Subheadings", "warn",
            "No subheadings — longer content scans and ranks better broken up with '##'/'###' "
            "sections.", 10))
    elif skipped:
        checks.append(_check("headings", "Heading hierarchy", "warn",
            f"Headings jump from H{skipped[0]} to H{skipped[1]}, skipping a level. Screen readers "
            "and outlines expect no gaps.", 10))
    else:
        checks.append(_check("headings", "Heading structure", "pass",
            f"{len(headings)} subheading(s), no skipped levels." if headings
            else "Short enough not to need subheadings.", 10))

    # ── Content length. ───────────────────────────────────────────────────────
    if words == 0:
        checks.append(_check("words", "Content length", "fail", "The body is empty.", 12))
    elif words < WORDS_MIN:
        checks.append(_check("words", "Content length", "warn",
            f"{words} words — under {WORDS_MIN}. Thin content is harder to rank; add depth where "
            "you can.", 12))
    else:
        checks.append(_check("words", "Content length", "pass",
            f"{words} words — enough substance to rank on.", 12))

    # ── Slug quality. ─────────────────────────────────────────────────────────
    slug_words = [w for w in slug.split("-") if w]
    if not slug:
        checks.append(_check("slug", "URL slug", "fail", "No slug — the page has no stable URL.", 9))
    elif len(slug) > 60 or len(slug_words) > 8:
        checks.append(_check("slug", "URL slug", "warn",
            f"Slug is long ({len(slug)} chars) — shorter, keyword-focused URLs read and share "
            "better.", 9))
    else:
        checks.append(_check("slug", "URL slug", "pass", f"“{slug}” — clean and concise.", 9))

    total = sum(c["weight"] for c in checks)
    earned = sum(c["weight"] if c["status"] == "pass" else c["weight"] / 2 if c["status"] == "warn" else 0
                 for c in checks)
    score = round(100 * earned / total) if total else 0

    return {
        "id": item.id, "kind": kind, "slug": slug, "title": item.title,
        "published": published, "noindex": noindex,
        "score": score, "grade": _grade(score), "checks": checks,
        "stats": {"words": words, "title_len": tlen, "desc_len": dlen,
                  "headings": len(headings)},
        "public_path": (f"/kb/{slug}" if kind == "article" else f"/p/{slug}"),
    }


def _grade(score: int) -> str:
    if score >= 90: return "A"
    if score >= 75: return "B"
    if score >= 60: return "C"
    if score >= 40: return "D"
    return "F"


def audit_summary(items) -> dict:
    """Per-item scores + aggregate, worst-first. items is a list of
    (obj, kind) tuples."""
    rows, total = [], 0
    for obj, kind in items:
        a = audit_item(obj, kind=kind)
        total += a["score"]
        rows.append({"id": a["id"], "kind": kind, "slug": a["slug"], "title": a["title"],
                     "published": a["published"], "score": a["score"], "grade": a["grade"],
                     "issues": sum(1 for c in a["checks"] if c["status"] != "pass")})
    rows.sort(key=lambda r: r["score"])
    avg = round(total / len(rows)) if rows else 0
    return {"average_score": avg, "count": len(rows), "items": rows}


# ── Link extraction (for the link-health scan) ────────────────────────────────

_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)


def extract_external_urls(body: str) -> list[str]:
    """Bare http(s) URLs an author pasted into a body as plain text. The
    portal renderer doesn't linkify these (narrow subset), but they're still
    real destinations worth verifying — and the only external links the link
    scanner can find, since the body can't contain <a href> markup."""
    seen, out = set(), []
    for m in _URL_RE.finditer(body or ""):
        u = m.group(0).rstrip(".,);]")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out
