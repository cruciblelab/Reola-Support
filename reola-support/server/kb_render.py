"""Server-side port of widget.js's renderMarkdown()/_inlineMd()/_escHelp()/
_slugifyMd() — kept behavior-identical so a KB article renders the same way
whether it's shown client-side inside the chat widget or server-side on the
public portal page (server/routes/portal.py). Small, deliberately narrow
markdown subset (headings + bold/italic/code, everything else escaped text
with <br> line breaks) — matches exactly what the widget supports, not a
general-purpose markdown renderer.

extract_headings() (for the portal's auto-Table-of-Contents) and the
auto_link_titles= option on render() (auto-linking other article titles
mentioned in the body) are portal-only additions with no widget.js
equivalent — the widget's own client-side renderer is untouched."""
from __future__ import annotations
import re

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*)$")

# Cap on how many distinct other-article titles get auto-linked in a single
# render() call — a long article mentioning many other titles shouldn't turn
# into a wall of links.
_MAX_AUTO_LINKS = 5


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _slugify_heading(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"[^a-z0-9\s-]", "", s).strip()
    return re.sub(r"\s+", "-", s)


def _inline(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
    s = re.sub(
        r"`(.+?)`",
        r"<code style='background:#f1f5f9;padding:1px 4px;border-radius:3px;font-size:12px'>\1</code>",
        s,
    )
    return s


def plain_excerpt(text: str, limit: int = 160) -> str:
    """Strip markdown syntax down to plain text for a meta description —
    heading markers, **/`` markers, and line breaks collapsed to spaces."""
    stripped = re.sub(r"^#{1,3}\s+", "", (text or ""), flags=re.MULTILINE)
    stripped = re.sub(r"[*`]", "", stripped)
    stripped = " ".join(stripped.split())
    return stripped[:limit].rsplit(" ", 1)[0] if len(stripped) > limit else stripped


def extract_headings(text: str) -> list[dict]:
    """Same heading scan/id-assignment render() does, exposed standalone so
    the portal can build a Table of Contents without re-rendering the body.
    Returns [{"level": int, "text": str, "id": str}, ...] in document order."""
    seen: dict = {}
    headings = []
    for line in (text or "").split("\n"):
        m = _HEADING_RE.match(line)
        if not m:
            continue
        level = len(m.group(1))
        heading_text = m.group(2)
        slug = _slugify_heading(heading_text) or "section"
        seen[slug] = seen.get(slug, 0) + 1
        hid = f"st-h-{slug}" + (f"-{seen[slug]}" if seen[slug] > 1 else "")
        headings.append({"level": level, "text": heading_text, "id": hid})
    return headings


def _auto_link_line(escaped_line: str, candidates: list[tuple[str, str]], used: set) -> str:
    """candidates is [(escaped_title, url), ...] sorted longest-title-first
    so a short title can't preempt a longer one that contains it. Links only
    the first occurrence of each title across the whole render() call (via
    the shared `used` set) and skips lines containing a backtick, so a title
    that happens to appear inside an inline code span is never rewritten."""
    if "`" in escaped_line:
        return escaped_line
    for title, url in candidates:
        if title in used or len(used) >= _MAX_AUTO_LINKS:
            continue
        pattern = re.compile(r"(?<!\w)(" + re.escape(title) + r")(?!\w)", re.IGNORECASE)
        new_line, count = pattern.subn(lambda m: f'<a href="{url}">{m.group(1)}</a>', escaped_line, count=1)
        if count:
            used.add(title)
            escaped_line = new_line
    return escaped_line


def render(text: str, *, auto_link_titles: dict | None = None) -> str:
    """Article body markdown -> HTML. #/##/### headings get stable, deduped
    ids (st-h-{slug}[-n]) for anchor links; everything else is escaped and
    joined with <br> between lines.

    auto_link_titles, when given, is {other_article_title: url} (excluding
    the current article) — the first plain-text mention of each title
    becomes a link to that article. Heading lines are never auto-linked."""
    lines = (text or "").split("\n")
    seen: dict = {}
    out = []
    candidates = []
    if auto_link_titles:
        # Longest title first so "How to reset your password" can't be
        # shadowed by a shorter overlapping title matching part of it first.
        for title in sorted(auto_link_titles, key=len, reverse=True):
            if len(title) < 4:
                continue  # too short/generic to auto-link safely
            candidates.append((_esc(title), auto_link_titles[title]))
    used: set = set()
    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            heading_text = m.group(2)
            slug = _slugify_heading(heading_text) or "section"
            seen[slug] = seen.get(slug, 0) + 1
            hid = f"st-h-{slug}" + (f"-{seen[slug]}" if seen[slug] > 1 else "")
            out.append(f'<h{level} id="{hid}">{_inline(_esc(heading_text))}</h{level}>')
        else:
            escaped = _esc(line)
            if candidates:
                escaped = _auto_link_line(escaped, candidates, used)
            out.append(_inline(escaped) + ("<br>" if i < len(lines) - 1 else ""))
    return "".join(out)
