"""Tests for the Docs system: server/docs_catalog.py's manifest+markdown
loader (including the path-traversal guard and missing-file fallback) and
the two read-only admin routes (server/routes/admin/docs.py)."""
import json

import pytest
from fastapi import HTTPException

from server import database as db
from server import docs_catalog
from server.routes.admin import docs as docs_routes


def _clear():
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _reset():
    db.init_db()
    _clear()
    yield
    _clear()


def _agent():
    return db.Agent.create(username=f"docs_agent_{db.Agent.select().count()}", password_hash="x", role="agent")


# ── docs_catalog.py: manifest loading ──────────────────────────────────────

def test_load_manifest_missing_file_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", tmp_path / "does-not-exist.json")
    assert docs_catalog._load_manifest() == []


def test_load_manifest_malformed_json_returns_empty(tmp_path, monkeypatch):
    bad = tmp_path / "manifest.json"
    bad.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", bad)
    assert docs_catalog._load_manifest() == []


def test_load_manifest_skips_entries_missing_required_fields(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([
        {"key": "complete", "title": "T", "description": "D", "icon": "x",
         "category": "C", "image": "none", "file": "complete.md"},
        {"key": "incomplete", "title": "Missing fields"},
        "not even a dict",
    ]), encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", manifest)
    entries = docs_catalog._load_manifest()
    assert [e["key"] for e in entries] == ["complete"]


# ── docs_catalog.py: list_docs() ────────────────────────────────────────────

def test_list_docs_strips_file_field_and_adds_has_content(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([
        {"key": "k1", "title": "T", "description": "D", "icon": "x",
         "category": "C", "image": "none", "file": "k1.md"},
    ]), encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_DOCS_DIR", tmp_path)
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", manifest)
    items = docs_catalog.list_docs()
    assert len(items) == 1
    assert "file" not in items[0]
    assert items[0]["has_content"] is True
    assert items[0]["key"] == "k1"


# ── docs_catalog.py: get_doc() ───────────────────────────────────────────────

def test_get_doc_returns_none_for_unknown_key(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_DOCS_DIR", tmp_path)
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", manifest)
    assert docs_catalog.get_doc("nope") is None


def test_get_doc_returns_none_when_referenced_file_is_missing(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([
        {"key": "ghost", "title": "T", "description": "D", "icon": "x",
         "category": "C", "image": "none", "file": "ghost.md"},
    ]), encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_DOCS_DIR", tmp_path)
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", manifest)
    # ghost.md deliberately never written to disk.
    assert docs_catalog.get_doc("ghost") is None


def test_get_doc_returns_content_when_file_exists(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([
        {"key": "real", "title": "T", "description": "D", "icon": "x",
         "category": "C", "image": "none", "file": "real.md"},
    ]), encoding="utf-8")
    (tmp_path / "real.md").write_text("# Hello\n\nBody text.", encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_DOCS_DIR", tmp_path)
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", manifest)
    doc = docs_catalog.get_doc("real")
    assert doc is not None
    assert doc["content"] == "# Hello\n\nBody text."
    assert "file" not in doc
    assert doc["title"] == "T"


def test_get_doc_blocks_path_traversal_outside_docs_dir(tmp_path, monkeypatch):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    secret = tmp_path / "secret.md"
    secret.write_text("should never be readable via the docs API", encoding="utf-8")
    manifest = docs_dir / "manifest.json"
    manifest.write_text(json.dumps([
        {"key": "escape", "title": "T", "description": "D", "icon": "x",
         "category": "C", "image": "none", "file": "../secret.md"},
    ]), encoding="utf-8")
    monkeypatch.setattr(docs_catalog, "_DOCS_DIR", docs_dir)
    monkeypatch.setattr(docs_catalog, "_MANIFEST_PATH", manifest)
    assert docs_catalog.get_doc("escape") is None


# ── routes/admin/docs.py ─────────────────────────────────────────────────────

def test_docs_list_route_open_to_any_authenticated_agent():
    agent = _agent()
    data = docs_routes.docs_list(agent=agent)
    assert isinstance(data["items"], list)


def test_docs_get_route_returns_404_for_unknown_key():
    agent = _agent()
    with pytest.raises(HTTPException) as exc:
        docs_routes.docs_get("not-a-real-key", agent=agent)
    assert exc.value.status_code == 404


def test_docs_get_route_returns_doc_for_known_key():
    agent = _agent()
    items = docs_routes.docs_list(agent=agent)["items"]
    assert items, "expected the real manifest to have at least one entry"
    first_key = items[0]["key"]
    doc = docs_routes.docs_get(first_key, agent=agent)
    assert doc["key"] == first_key
    assert "content" in doc


# ── Real manifest.json + docs/*.md integrity (the actual shipped content) ──

_REAL_MANIFEST = json.loads((docs_catalog._DOCS_DIR / "manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("entry", _REAL_MANIFEST, ids=[e["key"] for e in _REAL_MANIFEST])
def test_every_real_manifest_entry_resolves_to_real_content(entry):
    doc = docs_catalog.get_doc(entry["key"])
    assert doc is not None, f"{entry['key']}: manifest entry has no matching/loadable .md file"
    assert len(doc["content"]) > 200, f"{entry['key']}: doc content looks too thin to be real documentation"


def test_real_manifest_has_nine_entries():
    assert len(_REAL_MANIFEST) == 9


def test_real_manifest_keys_are_unique():
    keys = [e["key"] for e in _REAL_MANIFEST]
    assert len(keys) == len(set(keys))


def test_every_real_manifest_settings_page_link_exists_in_admin_index_html():
    html = (docs_catalog._DOCS_DIR.parent / "static" / "admin" / "index.html").read_text(encoding="utf-8")
    for e in _REAL_MANIFEST:
        assert f"openDocEntry('{e['key']}')" in html, (
            f"{e['key']}: no in-place \"📖 Docs\" link found in index.html wired to this manifest key"
        )
