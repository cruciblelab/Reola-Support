"""Tests for page/dwell-time proactive triggers: the pure URL glob matcher
and short-TTL cache (server/proactive.py), the admin CRUD surface
(server/routes/admin/proactive.py), and the public /api/config payload
(server/main.py:public_config) that the widget's client-side scheduler reads.

Client-side scheduling/delivery (widget.js) has no Python-testable surface;
url_matches() is the one piece shared between the two implementations, so
its test coverage here is what keeps the JS port honest.
"""
import pytest
from fastapi import HTTPException

from server import database as db
from server import proactive
from server.routes.admin import proactive as proactive_routes
from server.routes.admin._schemas import ProactiveTriggerCreate, ProactiveTriggerUpdate


def _clear_tables():
    db.ProactiveTrigger.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    proactive.invalidate()
    yield
    _clear_tables()
    proactive.invalidate()


def _admin():
    return db.Agent.create(username="pt_admin", password_hash="x", role="admin")


# ── server/proactive.py: url_matches() ───────────────────────────────────────

def test_url_matches_bare_wildcard_matches_anything():
    assert proactive.url_matches("*", "/anything/at/all") is True
    assert proactive.url_matches("*", "") is True


def test_url_matches_literal_pattern_requires_exact_match():
    assert proactive.url_matches("/pricing", "/pricing") is True
    assert proactive.url_matches("/pricing", "/pricing/plans") is False
    assert proactive.url_matches("/pricing", "/Pricing") is False


def test_url_matches_trailing_wildcard_matches_prefix():
    assert proactive.url_matches("/pricing*", "/pricing") is True
    assert proactive.url_matches("/pricing*", "/pricing/enterprise") is True
    assert proactive.url_matches("/pricing*", "/other") is False


def test_url_matches_wildcard_in_middle():
    assert proactive.url_matches("/docs/*/install", "/docs/python/install") is True
    assert proactive.url_matches("/docs/*/install", "/docs/python/usage") is False


def test_url_matches_blank_pattern_defaults_to_wildcard():
    assert proactive.url_matches("", "/whatever") is True
    assert proactive.url_matches("   ", "/whatever") is True


def test_url_matches_none_path_treated_as_empty_string():
    assert proactive.url_matches("*", None) is True
    assert proactive.url_matches("/pricing", None) is False


# ── server/proactive.py: enabled_triggers() cache ────────────────────────────

def test_enabled_triggers_returns_only_enabled_rows():
    db.ProactiveTrigger.create(name="On", url_pattern="*", message_text="hi", is_enabled=True)
    db.ProactiveTrigger.create(name="Off", url_pattern="*", message_text="bye", is_enabled=False)
    proactive.invalidate()
    names = {t["name"] for t in proactive.enabled_triggers()}
    assert names == {"On"}


def test_enabled_triggers_excludes_blank_message_text():
    db.ProactiveTrigger.create(name="Blank", url_pattern="*", message_text="   ", is_enabled=True)
    db.ProactiveTrigger.create(name="Real", url_pattern="*", message_text="hello there", is_enabled=True)
    proactive.invalidate()
    names = {t["name"] for t in proactive.enabled_triggers()}
    assert names == {"Real"}


def test_enabled_triggers_dict_shape_excludes_admin_only_fields():
    db.ProactiveTrigger.create(name="Shaped", url_pattern="/x*", time_on_page_seconds=15,
                                message_text="msg", sender_name="Ava", is_enabled=True)
    proactive.invalidate()
    [tr] = proactive.enabled_triggers()
    assert set(tr.keys()) == {"id", "name", "url_pattern", "time_on_page_seconds", "message_text", "sender_name"}
    assert "is_enabled" not in tr
    assert "created_at" not in tr


def test_enabled_triggers_caches_until_invalidate():
    db.ProactiveTrigger.create(name="Cached", url_pattern="*", message_text="hi", is_enabled=True)
    proactive.invalidate()
    assert len(proactive.enabled_triggers()) == 1

    db.ProactiveTrigger.create(name="AddedAfterWarm", url_pattern="*", message_text="hi2", is_enabled=True)
    assert len(proactive.enabled_triggers()) == 1  # stale cache, pre-invalidate

    proactive.invalidate()
    assert len(proactive.enabled_triggers()) == 2


# ── server/routes/admin/proactive.py: CRUD ──────────────────────────────────

def test_create_proactive_trigger_persists_and_audits():
    admin = _admin()
    req = ProactiveTriggerCreate(name="Pricing nudge", url_pattern="/pricing*",
                                  time_on_page_seconds=20, message_text="Need help choosing a plan?",
                                  sender_name="Ava", is_enabled=True)
    result = proactive_routes.create_proactive_trigger(req, admin=admin)

    assert result["name"] == "Pricing nudge"
    assert result["url_pattern"] == "/pricing*"
    assert result["time_on_page_seconds"] == 20
    stored = db.ProactiveTrigger.get(db.ProactiveTrigger.id == result["id"])
    assert stored.message_text == "Need help choosing a plan?"

    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "proactive_trigger_create"
    assert audit.target_id == result["id"]


def test_create_proactive_trigger_invalidates_cache():
    admin = _admin()
    assert proactive.enabled_triggers() == []  # warms an empty cache
    req = ProactiveTriggerCreate(name="New", url_pattern="*", time_on_page_seconds=5, message_text="hi")
    proactive_routes.create_proactive_trigger(req, admin=admin)
    assert len(proactive.enabled_triggers()) == 1  # not stale


def test_list_proactive_triggers_orders_newest_first():
    admin = _admin()
    first = proactive_routes.create_proactive_trigger(
        ProactiveTriggerCreate(name="First", url_pattern="*", time_on_page_seconds=5, message_text="a"),
        admin=admin)
    second = proactive_routes.create_proactive_trigger(
        ProactiveTriggerCreate(name="Second", url_pattern="*", time_on_page_seconds=5, message_text="b"),
        admin=admin)
    listed = proactive_routes.list_proactive_triggers(admin=admin)
    assert [t["id"] for t in listed] == [second["id"], first["id"]]


def test_update_proactive_trigger_partial_update_only_touches_given_fields():
    admin = _admin()
    created = proactive_routes.create_proactive_trigger(
        ProactiveTriggerCreate(name="Orig", url_pattern="/a*", time_on_page_seconds=10,
                                message_text="orig text", sender_name="Bot"),
        admin=admin)

    proactive_routes.update_proactive_trigger(
        created["id"], ProactiveTriggerUpdate(time_on_page_seconds=99), admin=admin)

    fresh = db.ProactiveTrigger.get(db.ProactiveTrigger.id == created["id"])
    assert fresh.time_on_page_seconds == 99
    assert fresh.name == "Orig"  # untouched
    assert fresh.url_pattern == "/a*"  # untouched
    assert fresh.message_text == "orig text"  # untouched


def test_update_proactive_trigger_can_disable():
    admin = _admin()
    created = proactive_routes.create_proactive_trigger(
        ProactiveTriggerCreate(name="ToDisable", url_pattern="*", time_on_page_seconds=5, message_text="hi"),
        admin=admin)
    proactive.invalidate()
    assert len(proactive.enabled_triggers()) == 1

    proactive_routes.update_proactive_trigger(
        created["id"], ProactiveTriggerUpdate(is_enabled=False), admin=admin)

    assert proactive.enabled_triggers() == []


def test_update_proactive_trigger_unknown_id_raises_404():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        proactive_routes.update_proactive_trigger(
            999999, ProactiveTriggerUpdate(name="x"), admin=admin)
    assert exc.value.status_code == 404


def test_delete_proactive_trigger_removes_row_and_invalidates_cache():
    admin = _admin()
    created = proactive_routes.create_proactive_trigger(
        ProactiveTriggerCreate(name="ToDelete", url_pattern="*", time_on_page_seconds=5, message_text="hi"),
        admin=admin)
    assert len(proactive.enabled_triggers()) == 1

    proactive_routes.delete_proactive_trigger(created["id"], admin=admin)

    assert db.ProactiveTrigger.get_or_none(db.ProactiveTrigger.id == created["id"]) is None
    assert proactive.enabled_triggers() == []


# ── server/main.py: public_config() wiring ──────────────────────────────────

def test_public_config_includes_enabled_triggers(monkeypatch):
    import server.main as m
    db.ProactiveTrigger.create(name="Live", url_pattern="/pricing*", time_on_page_seconds=12,
                                message_text="Got questions?", sender_name="Ava", is_enabled=True)
    proactive.invalidate()

    cfg = m.public_config()
    assert cfg["proactive_triggers"] == [{
        "id": db.ProactiveTrigger.get(db.ProactiveTrigger.name == "Live").id,
        "url_pattern": "/pricing*",
        "time_on_page_seconds": 12,
        "message_text": "Got questions?",
        "sender_name": "Ava",
    }]


def test_public_config_proactive_triggers_default_empty_with_no_rows(monkeypatch):
    import server.main as m
    cfg = m.public_config()
    assert cfg["proactive_triggers"] == []
