"""Documentation catalog: loads server/docs/manifest.json (metadata: title,
description, icon, category, image, which markdown file holds the body,
and which settings page it belongs to) and the referenced .md files.

Adding a new doc is purely a content change — append an entry to
manifest.json and drop the matching .md file next to it. Nothing here or
in the frontend needs to change; the Docs tab and each feature's own
"📖 Documentation" link are both driven entirely off this data.

image: "none" is a deliberate, explicit value (not just an absent key) —
it tells the frontend to render its own generated placeholder preview
(icon + title on a gradient) instead of an <img>, so a doc never looks
broken just because nobody supplied artwork yet.
"""
from __future__ import annotations
import json
from pathlib import Path

_DOCS_DIR = Path(__file__).parent / "docs"
_MANIFEST_PATH = _DOCS_DIR / "manifest.json"

_REQUIRED_FIELDS = {"key", "title", "description", "icon", "category", "image", "file"}


def _load_manifest() -> list[dict]:
    if not _MANIFEST_PATH.is_file():
        return []
    try:
        entries = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for e in entries:
        if not isinstance(e, dict) or not _REQUIRED_FIELDS.issubset(e.keys()):
            continue
        out.append(e)
    return out


def list_docs() -> list[dict]:
    """Metadata only (no markdown body) — cheap enough to call per-request,
    no caching layer needed for a file this small."""
    return [{k: v for k, v in e.items() if k != "file"} | {"has_content": True}
            for e in _load_manifest()]


def get_doc(key: str) -> dict | None:
    """Metadata + the markdown body for one entry, or None if the key isn't
    in the manifest or its file is missing (fails safe rather than 500ing
    on a manifest/file typo)."""
    for e in _load_manifest():
        if e["key"] != key:
            continue
        md_path = _DOCS_DIR / e["file"]
        if not md_path.is_file():
            return None
        # A doc file living outside server/docs/ would mean a manifest
        # entry escaping via "../.." — resolve and re-check the parent
        # directory rather than trusting the joined path.
        if _DOCS_DIR.resolve() not in md_path.resolve().parents:
            return None
        content = md_path.read_text(encoding="utf-8")
        return {**{k: v for k, v in e.items() if k != "file"}, "content": content}
    return None
