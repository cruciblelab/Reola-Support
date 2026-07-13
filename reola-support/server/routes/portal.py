"""Public, server-rendered support portal — the foundation everything SEO
(sitemap.xml, robots.txt, meta tags, schema.org, site identity, a
static-page builder, etc.) sits on. Before this file existed, the entire KB
was JSON-only (server/routes/kb.py) consumed by widget.js's client-side
rendering inside the embedded chat widget — there was no crawlable page a
search engine could ever see.

Critical scope boundary (per the actual requirement this was built for):
this portal belongs to THIS deployment's own generated support site — each
self-hosted instance shows ITS OWN site_name/logo/SEO settings (from
Settings, the same values the chat widget already uses), never this
codebase's own "Reola Support" branding. It has nothing to do with the
customer's own separate website (the widget script tag is the only thing
this product ever injects there).

Registered in main.py; reola-support has no catch-all static route, so
there's no shadowing risk at any registration order.
"""
from __future__ import annotations
import html as _html
import json as _json
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from ..database import KBCategory, KBArticle, StaticPage
from ..config import config
from .. import kb_render

router = APIRouter()

_SAFE_ORIGIN_PREFIXES = ("http://", "https://")


def _public_origin(request: Request) -> str:
    """This instance's own public base URL. Same precedence used elsewhere
    in this codebase (routes/admin/email.py:_admin_origin and friends):
    config.site.domain, then request headers — duplicated locally rather
    than shared since each call site is a few lines tied to its own
    router."""
    if config.site.domain:
        domain = config.site.domain.rstrip("/")
        # config.yml's own documented example ("https://yoursite.com") already
        # includes a scheme, but this field is elsewhere treated as a bare
        # hostname — accept either so a deployment following the shipped
        # example doesn't end up with a doubled "http://https://" origin.
        if domain.startswith(_SAFE_ORIGIN_PREFIXES):
            return domain
        scheme = "https" if request.url.scheme == "https" else "http"
        return f"{scheme}://{domain}"
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    origin = f"{proto}://{host}".rstrip("/")
    return origin if origin.startswith(_SAFE_ORIGIN_PREFIXES) else ""


def _portal_settings() -> dict:
    from ..settings_cache import get_settings
    overrides = get_settings()
    site_name = overrides.get("site_name") or config.site.name
    return {
        "site_name": site_name,
        "logo_url": overrides.get("widget_logo_url", ""),
        "color": overrides.get("widget_color", "#6366f1"),
        "portal_enabled": overrides.get("kb_portal_enabled", "true") != "false",
        "site_description": overrides.get("seo_site_description", ""),
        "og_image_url": overrides.get("seo_og_image_url", ""),
        "twitter_card": overrides.get("seo_twitter_card") or "summary",
        "org_name": overrides.get("seo_org_name") or site_name,
        "google_verification": overrides.get("seo_google_verification", ""),
        "bing_verification": overrides.get("seo_bing_verification", ""),
        "analytics_code": overrides.get("seo_analytics_code", ""),
        "robots_txt_custom": overrides.get("seo_robots_txt_custom", ""),
        "favicon_url": overrides.get("seo_favicon_url", ""),
        "apple_touch_icon_url": overrides.get("seo_apple_touch_icon_url", ""),
        "theme_color": overrides.get("seo_theme_color", ""),
        # Rich search-preview meta — only when the optional SEO Tools feature is
        # on AND its rich-preview knob is on (both default to the good setup).
        "rich_preview": (overrides.get("seo_tools_enabled", "") == "1"
                         and overrides.get("seo_rich_preview", "1") == "1"),
    }


def _portal_page(title: str, description: str, inner_html: str, *, canonical: str = "",
                  settings: dict, og_type: str = "website", noindex: bool = False,
                  json_ld: dict = None) -> str:
    site_name = settings["site_name"]
    safe_title = _html.escape(title)
    safe_desc = _html.escape(description)
    safe_site = _html.escape(site_name or "Support")
    head = [
        f'<meta property="og:title" content="{safe_title}">',
        f'<meta property="og:description" content="{safe_desc}">',
        f'<meta property="og:site_name" content="{safe_site}">',
        f'<meta property="og:type" content="{_html.escape(og_type)}">',
        f'<meta name="twitter:card" content="{_html.escape(settings["twitter_card"])}">',
    ]
    if canonical:
        safe_canon = _html.escape(canonical)
        head.append(f'<link rel="canonical" href="{safe_canon}">')
        head.append(f'<meta property="og:url" content="{safe_canon}">')
    og_image = settings.get("og_image_url", "")
    if og_image:
        safe_img = _html.escape(og_image)
        head.append(f'<meta property="og:image" content="{safe_img}">')
        head.append(f'<meta name="twitter:image" content="{safe_img}">')
    if noindex:
        head.append('<meta name="robots" content="noindex, nofollow">')
    elif settings.get("rich_preview"):
        # Let search engines show full-size image previews and untruncated
        # snippets — richer results for an indexable page.
        head.append('<meta name="robots" content="max-image-preview:large, max-snippet:-1, max-video-preview:-1">')
    if settings.get("google_verification"):
        head.append(f'<meta name="google-site-verification" content="{_html.escape(settings["google_verification"])}">')
    if settings.get("bing_verification"):
        head.append(f'<meta name="msvalidate.01" content="{_html.escape(settings["bing_verification"])}">')
    if settings.get("favicon_url"):
        head.append(f'<link rel="icon" href="{_html.escape(settings["favicon_url"])}">')
    if settings.get("apple_touch_icon_url"):
        head.append(f'<link rel="apple-touch-icon" href="{_html.escape(settings["apple_touch_icon_url"])}">')
    if settings.get("theme_color"):
        head.append(f'<meta name="theme-color" content="{_html.escape(settings["theme_color"])}">')
    head.append('<link rel="manifest" href="/manifest.json">')
    head.append(f'<link rel="alternate" type="application/rss+xml" title="{safe_site} Help Center" href="/kb/feed.xml">')
    if json_ld:
        ld_json = _json.dumps(json_ld).replace("<", "\\u003c")
        head.append(f'<script type="application/ld+json">{ld_json}</script>')
    # seo_analytics_code is raw, admin-authored HTML/script — same trust
    # model as widget custom-CSS import: an admin-only field for the admin's
    # own tracking snippet, not visitor input, so it's injected verbatim.
    if settings.get("analytics_code"):
        head.append(settings["analytics_code"])

    logo_url = settings.get("logo_url", "")
    brand_html = (
        f'<img src="{_html.escape(logo_url)}" alt="{safe_site}">' if logo_url
        else f'<span class="st-portal-brand-text">{safe_site}</span>'
    )
    color = settings.get("color", "#6366f1")
    safe_color = color if color.startswith("#") and len(color) in (4, 7) else "#6366f1"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{safe_title} — {safe_site}</title>
<meta name="description" content="{safe_desc}">
{chr(10).join(head)}
<style>
:root{{--st-portal-color:{safe_color}}}
*{{box-sizing:border-box}}
body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f8fafc;color:#1e293b;line-height:1.6}}
a{{color:var(--st-portal-color)}}
.st-portal-topbar{{display:flex;align-items:center;padding:16px 24px;background:#fff;border-bottom:1px solid #e2e8f0}}
.st-portal-brand{{display:flex;align-items:center;gap:8px;font-weight:700;font-size:16px;color:#1e293b;text-decoration:none}}
.st-portal-brand img{{height:28px;max-width:140px;object-fit:contain}}
.st-portal-main{{max-width:760px;margin:0 auto;padding:32px 24px 60px}}
.st-portal-header{{margin-bottom:28px}}
.st-portal-header h1{{font-size:26px;margin:0 0 8px;color:#0f172a}}
.st-portal-header p{{color:#64748b;margin:0}}
.st-portal-cat-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:14px;margin-bottom:32px}}
.st-portal-cat-card{{display:block;background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px;text-decoration:none;color:inherit}}
.st-portal-cat-card:hover{{border-color:var(--st-portal-color)}}
.st-portal-cat-card .icon{{font-size:20px;margin-bottom:6px}}
.st-portal-cat-card h3{{font-size:14px;margin:0 0 4px;color:#0f172a}}
.st-portal-cat-card .count{{font-size:12px;color:#94a3b8}}
.st-portal-article-list{{list-style:none;margin:0;padding:0}}
.st-portal-article-list li{{border-bottom:1px solid #e2e8f0}}
.st-portal-article-list a{{display:block;padding:14px 4px;text-decoration:none;color:#0f172a;font-size:15px;font-weight:600}}
.st-portal-article-list a:hover{{color:var(--st-portal-color)}}
.st-portal-back{{display:inline-block;margin-bottom:16px;font-size:13px;font-weight:600;text-decoration:none}}
.st-portal-breadcrumb{{margin-bottom:16px;font-size:13px;color:#94a3b8}}
.st-portal-breadcrumb a{{font-weight:600;text-decoration:none}}
.st-portal-breadcrumb span{{color:#475569;font-weight:600}}
.st-portal-article h1{{font-size:24px;margin:0 0 18px;color:#0f172a}}
.st-portal-toc{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:14px 18px;margin-bottom:22px}}
.st-portal-toc .st-toc-title{{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:#94a3b8;margin-bottom:8px}}
.st-portal-toc ul{{list-style:none;margin:0;padding:0}}
.st-portal-toc li{{margin:4px 0}}
.st-portal-toc a{{font-size:13px;text-decoration:none}}
.st-portal-toc .st-toc-lvl2{{padding-left:14px}}
.st-portal-toc .st-toc-lvl3{{padding-left:28px}}
.st-portal-article-body{{font-size:15px}}
.st-portal-article-body h1,.st-portal-article-body h2,.st-portal-article-body h3{{color:#0f172a;scroll-margin-top:16px}}
.st-portal-article-body a{{font-weight:600}}
.st-portal-related{{margin-top:36px;padding-top:20px;border-top:1px solid #e2e8f0}}
.st-portal-related h2{{font-size:16px;margin:0 0 8px;color:#0f172a}}
.st-portal-empty{{color:#94a3b8;padding:24px 0}}
.st-portal-footer{{text-align:center;padding:24px;color:#94a3b8;font-size:12px}}
</style>
</head>
<body>
<div class="st-portal-topbar">
  <a class="st-portal-brand" href="/kb">{brand_html}</a>
</div>
<main class="st-portal-main">
{inner_html}
</main>
<div class="st-portal-footer">© <span id="st-portal-year">2026</span> {safe_site} · Powered by <a href="https://github.com/cruciblelab/Reola-Support" target="_blank" rel="noopener">Reola Support</a></div>
<script>document.getElementById("st-portal-year").textContent = new Date().getFullYear();</script>
</body>
</html>"""


def _published_categories_with_counts():
    cats = []
    for c in KBCategory.select().order_by(KBCategory.order, KBCategory.id):
        count = (KBArticle.select()
                 .where(KBArticle.category_id == c.id, KBArticle.is_published == True)
                 .count())
        if count > 0:
            cats.append((c, count))
    return cats


def _portal_available() -> bool:
    return _portal_settings()["portal_enabled"]


@router.get("/kb", include_in_schema=False)
def kb_portal_index(request: Request, category: int = None):
    if not _portal_available():
        raise HTTPException(404, "Not found")
    settings = _portal_settings()
    articles_q = KBArticle.select().where(KBArticle.is_published == True)
    if category is not None:
        articles_q = articles_q.where(KBArticle.category_id == category)
    articles = list(articles_q.order_by(KBArticle.order, KBArticle.id))

    if category is None:
        cats = _published_categories_with_counts()
        cat_html = "".join(
            f'<a class="st-portal-cat-card" href="/kb?category={c.id}">'
            f'<div class="icon">{_html.escape(c.icon)}</div>'
            f'<h3>{_html.escape(c.name)}</h3>'
            f'<div class="count">{n} article{"" if n == 1 else "s"}</div></a>'
            for c, n in cats
        )
        cat_section = f'<div class="st-portal-cat-grid">{cat_html}</div>' if cat_html else ""
    else:
        cat_section = '<a class="st-portal-back" href="/kb">← All categories</a>'

    if articles:
        list_html = "".join(
            f'<li><a href="/kb/{_html.escape(a.slug)}">{_html.escape(a.title)}</a></li>'
            for a in articles
        )
        body = cat_section + f'<ul class="st-portal-article-list">{list_html}</ul>'
    else:
        body = cat_section + '<p class="st-portal-empty">No articles published yet.</p>'

    inner = (
        '<div class="st-portal-header"><h1>Help Center</h1>'
        '<p>Browse articles and find answers.</p></div>' + body
    )
    origin = _public_origin(request)
    canonical = f"{origin}/kb" if origin else ""
    description = settings["site_description"] or "Browse help articles and find answers."
    json_ld = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "name": settings["org_name"],
        "url": origin or None,
    }
    if settings["logo_url"]:
        json_ld["logo"] = settings["logo_url"]
    return Response(
        content=_portal_page(
            "Help Center", description, inner, canonical=canonical, settings=settings,
            json_ld={k: v for k, v in json_ld.items() if v},
        ),
        media_type="text/html",
    )


def _other_published_titles(exclude_id: int) -> dict:
    """{title: url} for every other published article — the auto-link
    candidate set for kb_render.render()."""
    return {
        a.title: f"/kb/{a.slug}"
        for a in KBArticle.select(KBArticle.title, KBArticle.slug).where(
            KBArticle.is_published == True, KBArticle.id != exclude_id
        )
    }


def _related_articles(a: KBArticle, limit: int = 3) -> list:
    """Other published articles in the same category, most-recently-updated
    first. Empty when the article has no category (nothing to relate it by)."""
    if not a.category_id:
        return []
    return list(
        KBArticle.select()
        .where(
            KBArticle.category_id == a.category_id,
            KBArticle.is_published == True,
            KBArticle.id != a.id,
        )
        .order_by(KBArticle.updated_at.desc())
        .limit(limit)
    )


def _toc_html(headings: list) -> str:
    """A simple flat Table of Contents — skipped entirely for 0 or 1
    headings, where a TOC has nothing useful to summarize."""
    if len(headings) < 2:
        return ""
    items = "".join(
        f'<li class="st-toc-lvl{h["level"]}"><a href="#{h["id"]}">{_html.escape(h["text"])}</a></li>'
        for h in headings
    )
    return f'<nav class="st-portal-toc"><div class="st-toc-title">On this page</div><ul>{items}</ul></nav>'


@router.get("/kb/feed.xml", include_in_schema=False)
def portal_feed(request: Request):
    # Registered BEFORE /kb/{slug} — that wildcard route would otherwise
    # swallow this literal path as slug="feed.xml" (Starlette matches
    # routes in registration order, first match wins).
    if not _portal_available():
        raise HTTPException(404, "Not found")
    settings = _portal_settings()
    origin = _public_origin(request) or ""
    items = []
    for a in (KBArticle.select()
              .where(KBArticle.is_published == True, KBArticle.noindex == False)
              .order_by(KBArticle.updated_at.desc()).limit(30)):
        link = f"{origin}/kb/{a.slug}"
        desc = a.meta_description or kb_render.plain_excerpt(a.body)
        pub = a.created_at.strftime("%a, %d %b %Y %H:%M:%S +0000") if a.created_at else ""
        items.append(
            "<item>"
            f"<title>{_html.escape(a.title)}</title>"
            f"<link>{_html.escape(link)}</link>"
            f"<guid isPermaLink=\"true\">{_html.escape(link)}</guid>"
            f"<pubDate>{pub}</pubDate>"
            f"<description>{_html.escape(desc)}</description>"
            "</item>"
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        f"<title>{_html.escape(settings['site_name'])} Help Center</title>"
        f"<link>{_html.escape(origin + '/kb')}</link>"
        f"<description>{_html.escape(settings['site_description'] or 'Help center articles')}</description>"
        + "".join(items)
        + "</channel></rss>"
    )
    return Response(content=xml, media_type="application/rss+xml")


@router.get("/kb/{slug}", include_in_schema=False)
def kb_portal_article(slug: str, request: Request):
    if not _portal_available():
        raise HTTPException(404, "Not found")
    a = KBArticle.get_or_none(KBArticle.slug == slug, KBArticle.is_published == True)
    if not a:
        raise HTTPException(404, "Article not found")
    settings = _portal_settings()
    origin = _public_origin(request)

    cat = KBCategory.get_or_none(KBCategory.id == a.category_id) if a.category_id else None
    crumbs = [("Help Center", "/kb")]
    if cat:
        crumbs.append((cat.name, f"/kb?category={cat.id}"))
    crumbs.append((a.title, None))
    breadcrumb_html = '<nav class="st-portal-breadcrumb">' + " / ".join(
        f'<a href="{_html.escape(url)}">{_html.escape(text)}</a>' if url else f'<span>{_html.escape(text)}</span>'
        for text, url in crumbs
    ) + "</nav>"

    auto_links = _other_published_titles(a.id)
    rendered = kb_render.render(a.body, auto_link_titles=auto_links)
    toc_html = _toc_html(kb_render.extract_headings(a.body))

    related = _related_articles(a)
    related_html = ""
    if related:
        related_html = (
            '<section class="st-portal-related"><h2>Related articles</h2><ul class="st-portal-article-list">'
            + "".join(f'<li><a href="/kb/{_html.escape(r.slug)}">{_html.escape(r.title)}</a></li>' for r in related)
            + "</ul></section>"
        )

    inner = (
        '<article class="st-portal-article">'
        + breadcrumb_html
        + f'<h1>{_html.escape(a.title)}</h1>'
        + toc_html
        + f'<div class="st-portal-article-body">{rendered}</div>'
        + "</article>"
        + related_html
    )
    display_title = a.meta_title or a.title
    desc = a.meta_description or kb_render.plain_excerpt(a.body)
    canonical = f"{origin}/kb/{a.slug}" if origin else ""

    article_ld = {
        "@type": "Article",
        "headline": a.title,
        "description": desc,
        "datePublished": a.created_at.isoformat() if a.created_at else None,
        "dateModified": a.updated_at.isoformat() if a.updated_at else None,
        "publisher": {"@type": "Organization", "name": settings["org_name"]},
    }
    if canonical:
        article_ld["mainEntityOfPage"] = {"@type": "WebPage", "@id": canonical}
    breadcrumb_ld = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem", "position": i + 1, "name": text,
                "item": (origin + url) if (url and origin) else None,
            }
            for i, (text, url) in enumerate(crumbs)
        ],
    }
    json_ld = {
        "@context": "https://schema.org",
        "@graph": [
            {k: v for k, v in article_ld.items() if v},
            breadcrumb_ld,
        ],
    }
    return Response(
        content=_portal_page(
            display_title, desc, inner, canonical=canonical, settings=settings,
            og_type="article", noindex=a.noindex, json_ld=json_ld,
        ),
        media_type="text/html",
    )


@router.get("/p/{slug}", include_in_schema=False)
def static_page_view(slug: str, request: Request):
    p = StaticPage.get_or_none(StaticPage.slug == slug, StaticPage.is_published == True)
    if not p:
        raise HTTPException(404, "Page not found")
    settings = _portal_settings()
    rendered = kb_render.render(p.body)
    inner = (
        '<article class="st-portal-article">'
        '<a class="st-portal-back" href="/kb">← Help Center</a>'
        f'<h1>{_html.escape(p.title)}</h1>'
        f'<div class="st-portal-article-body">{rendered}</div>'
        "</article>"
    )
    display_title = p.meta_title or p.title
    desc = p.meta_description or kb_render.plain_excerpt(p.body)
    origin = _public_origin(request)
    canonical = f"{origin}/p/{p.slug}" if origin else ""
    json_ld = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": p.title,
        "description": desc,
    }
    return Response(
        content=_portal_page(
            display_title, desc, inner, canonical=canonical, settings=settings,
            noindex=p.noindex, json_ld={k: v for k, v in json_ld.items() if v},
        ),
        media_type="text/html",
    )


def _status_page_available() -> bool:
    return True


_STATUS_BADGE_CLASS = {
    "operational": "ok", "maintenance": "maint", "degraded": "warn",
    "partial_outage": "warn", "major_outage": "crit",
}
_INCIDENT_IMPACT_CLASS = {"minor": "warn", "major": "warn", "critical": "crit"}
_INCIDENT_STATUS_CLASS = {
    "investigating": "crit", "identified": "warn", "monitoring": "warn", "resolved": "ok",
}


@router.get("/status", include_in_schema=False)
def status_page_view(request: Request):
    if not _status_page_available():
        raise HTTPException(404, "Not found")
    from .. import status_page as sp
    settings = _portal_settings()
    components = list(sp.StatusComponent.select().order_by(sp.StatusComponent.order, sp.StatusComponent.id))
    overall = sp.overall_status(components)
    overall_label = sp.OVERALL_LABELS.get(overall, "Status unknown")
    overall_class = _STATUS_BADGE_CLASS.get(overall, "ok")

    comp_html = "".join(
        f'<li class="st-status-row"><span>{_html.escape(c.name)}</span>'
        f'<span class="st-status-badge {_STATUS_BADGE_CLASS.get(c.status, "ok")}">'
        f'{_html.escape(c.status.replace("_", " "))}</span></li>'
        for c in components
    )
    comp_section = (
        f'<ul class="st-status-list">{comp_html}</ul>' if components
        else '<p class="st-portal-empty">No components configured yet.</p>'
    )

    def _incident_html(i, updates) -> str:
        upd_html = "".join(
            f'<li><time>{u.created_at.strftime("%Y-%m-%d %H:%M UTC")}</time> '
            f'<span class="st-status-badge {_INCIDENT_STATUS_CLASS.get(u.status, "warn")}">{_html.escape(u.status.replace("_", " "))}</span>'
            f'<p>{_html.escape(u.body)}</p></li>'
            for u in updates
        )
        return (
            '<div class="st-incident">'
            f'<h3>{_html.escape(i.title)} '
            f'<span class="st-status-badge {_INCIDENT_IMPACT_CLASS.get(i.impact, "warn")}">{_html.escape(i.impact)}</span></h3>'
            f'<ul class="st-incident-updates">{upd_html}</ul>'
            '</div>'
        )

    active = sp.active_incidents()
    active_html = "".join(_incident_html(i, sp.incident_updates(i.id)) for i in active)
    active_section = (
        f'<section><h2>Active incidents</h2>{active_html}</section>' if active else ""
    )
    resolved = sp.recent_resolved_incidents()
    resolved_html = "".join(_incident_html(i, sp.incident_updates(i.id)) for i in resolved)
    resolved_section = (
        f'<section><h2>Recently resolved</h2>{resolved_html}</section>' if resolved else ""
    )

    inner = f"""
<div class="st-portal-header">
  <h1>System Status</h1>
  <div class="st-status-overall {overall_class}">{_html.escape(overall_label)}</div>
</div>
{comp_section}
{active_section}
{resolved_section}
<style>
.st-status-overall{{display:inline-block;padding:8px 16px;border-radius:8px;font-weight:700;margin-bottom:24px}}
.st-status-overall.ok{{background:#dcfce7;color:#166534}}
.st-status-overall.warn{{background:#fef3c7;color:#92400e}}
.st-status-overall.crit{{background:#fee2e2;color:#991b1b}}
.st-status-overall.maint{{background:#e0e7ff;color:#3730a3}}
.st-status-list{{list-style:none;margin:0 0 32px;padding:0}}
.st-status-row{{display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid #e2e8f0}}
.st-status-badge{{font-size:12px;font-weight:700;padding:3px 10px;border-radius:999px;text-transform:capitalize}}
.st-status-badge.ok{{background:#dcfce7;color:#166534}}
.st-status-badge.warn{{background:#fef3c7;color:#92400e}}
.st-status-badge.crit{{background:#fee2e2;color:#991b1b}}
.st-status-badge.maint{{background:#e0e7ff;color:#3730a3}}
.st-incident{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px 18px;margin-bottom:16px}}
.st-incident h3{{margin:0 0 10px;font-size:15px;color:#0f172a;display:flex;align-items:center;gap:8px}}
.st-incident-updates{{list-style:none;margin:0;padding:0}}
.st-incident-updates li{{padding:8px 0;border-top:1px solid #f1f5f9}}
.st-incident-updates li:first-child{{border-top:none}}
.st-incident-updates time{{font-size:11px;color:#94a3b8;display:block;margin-bottom:4px}}
.st-incident-updates p{{margin:4px 0 0;font-size:14px}}
</style>
"""
    origin = _public_origin(request)
    canonical = f"{origin}/status" if origin else ""
    return Response(
        content=_portal_page(
            "System Status", overall_label, inner, canonical=canonical, settings=settings, noindex=False,
        ),
        media_type="text/html",
    )


@router.get("/sitemap.xml", include_in_schema=False)
def portal_sitemap(request: Request):
    origin = _public_origin(request) or ""
    # When the optional SEO Tools feature is on, enrich each entry with a
    # <priority> and <changefreq> hint (the KB index leads, articles/pages
    # follow) — extra signal crawlers can use to pace and rank the site. Off by
    # default: a plain <loc>+<lastmod> sitemap, byte-identical to before.
    try:
        from .. import redirects_store
        enriched = redirects_store.enabled()
    except Exception:
        enriched = False

    def _entry(u: str, lastmod, *, priority: str, changefreq: str) -> str:
        lm = f"<lastmod>{lastmod.strftime('%Y-%m-%d')}</lastmod>" if lastmod else ""
        extra = f"<changefreq>{changefreq}</changefreq><priority>{priority}</priority>" if enriched else ""
        return f"<url><loc>{_html.escape(u)}</loc>{lm}{extra}</url>"

    entries = []
    if _portal_available():
        entries.append(_entry(origin + "/kb", None, priority="0.8", changefreq="daily"))
        for a in KBArticle.select().where(KBArticle.is_published == True, KBArticle.noindex == False):
            entries.append(_entry(f"{origin}/kb/{a.slug}", a.updated_at, priority="0.6", changefreq="weekly"))
    for p in StaticPage.select().where(StaticPage.is_published == True, StaticPage.noindex == False):
        entries.append(_entry(f"{origin}/p/{p.slug}", p.updated_at, priority="0.5", changefreq="monthly"))
    if _status_page_available():
        entries.append(_entry(origin + "/status", None, priority="0.3", changefreq="hourly"))
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(entries)
        + "</urlset>"
    )
    return Response(content=xml, media_type="application/xml")


@router.get("/robots.txt", include_in_schema=False)
def portal_robots(request: Request):
    settings = _portal_settings()
    if settings["robots_txt_custom"].strip():
        return Response(content=settings["robots_txt_custom"], media_type="text/plain")
    origin = _public_origin(request) or ""
    sitemap_line = f"Sitemap: {origin}/sitemap.xml\n" if origin else ""
    body = "User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api\n" + sitemap_line
    return Response(content=body, media_type="text/plain")


@router.get("/manifest.json", include_in_schema=False)
def portal_manifest(request: Request):
    settings = _portal_settings()
    icons = []
    if settings["apple_touch_icon_url"]:
        icons.append({"src": settings["apple_touch_icon_url"], "sizes": "180x180", "type": "image/png"})
    if settings["favicon_url"]:
        icons.append({"src": settings["favicon_url"], "sizes": "any", "type": "image/png"})
    manifest = {
        "name": settings["site_name"],
        "short_name": settings["site_name"],
        "start_url": "/kb",
        "display": "standalone",
        "background_color": "#f8fafc",
        "theme_color": settings["theme_color"] or "#6366f1",
        "icons": icons,
    }
    return Response(content=_json.dumps(manifest), media_type="application/manifest+json")
