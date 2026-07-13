"""Tests for server/compliance.py: retention policy get/set (with the
30-day floor against a fat-fingered "0"), legal-hold CRUD, purge-eligibility
computation (cutoff + legal-hold exemption), the end-to-end purge, and the
read-only DSAR export."""
import pytest
from datetime import timedelta

from server import database as db
from server import compliance
from server.clock import utcnow


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.Conversation.delete().execute()
    db.VisitorPageView.delete().execute()
    db.OfflineMessage.delete().execute()
    db.LegalHold.delete().execute()
    db.DeletedVisitorArchive.delete().execute()
    db.Setting.delete().where(db.Setting.key.in_([
        compliance._ENABLED_KEY, compliance._DAYS_KEY,
        compliance._LAST_RUN_KEY, compliance._LAST_RUN_COUNT_KEY,
    ])).execute()
    from server.settings_cache import invalidate
    invalidate()
    yield
    db.Conversation.delete().execute()
    db.LegalHold.delete().execute()
    db.DeletedVisitorArchive.delete().execute()


def _old_conversation(visitor_id, days_old):
    conv = db.Conversation.create(visitor_id=visitor_id, status="closed")
    db.Conversation.update(updated_at=utcnow() - timedelta(days=days_old)).where(db.Conversation.id == conv.id).execute()
    return conv


# ── retention config ───────────────────────────────────────────────────────────

def test_default_config():
    cfg = compliance.get_retention_config()
    assert cfg["enabled"] is False
    assert cfg["days"] == compliance._DEFAULT_DAYS
    assert cfg["last_run_at"] == ""


def test_set_retention_config_updates_fields():
    cfg = compliance.set_retention_config(enabled=True, days=90)
    assert cfg["enabled"] is True
    assert cfg["days"] == 90


def test_set_retention_config_floors_days_at_minimum():
    cfg = compliance.set_retention_config(days=1)
    assert cfg["days"] == compliance._MIN_DAYS


def test_set_retention_config_partial_update_leaves_other_field_alone():
    compliance.set_retention_config(enabled=True, days=200)
    cfg = compliance.set_retention_config(days=45)
    assert cfg["enabled"] is True
    assert cfg["days"] == 45


# ── legal holds ────────────────────────────────────────────────────────────────

def test_place_and_check_and_remove_legal_hold():
    assert compliance.has_legal_hold("v1") is False
    compliance.place_legal_hold("v1", "dispute", "admin")
    assert compliance.has_legal_hold("v1") is True
    assert compliance.remove_legal_hold("v1") is True
    assert compliance.has_legal_hold("v1") is False


def test_remove_legal_hold_returns_false_when_absent():
    assert compliance.remove_legal_hold("no-such-hold") is False


def test_place_legal_hold_is_idempotent_updates_reason():
    compliance.place_legal_hold("v1", "reason A", "admin1")
    compliance.place_legal_hold("v1", "reason B", "admin2")
    assert db.LegalHold.select().where(db.LegalHold.visitor_id == "v1").count() == 1
    hold = db.LegalHold.get(db.LegalHold.visitor_id == "v1")
    assert hold.reason == "reason B"
    assert hold.created_by == "admin2"


# ── eligible_visitors_for_purge ────────────────────────────────────────────────

def test_eligible_excludes_recent_visitors():
    _old_conversation("v-recent", days_old=5)
    assert compliance.eligible_visitors_for_purge(days=30) == []


def test_eligible_includes_old_visitors():
    _old_conversation("v-old", days_old=40)
    assert compliance.eligible_visitors_for_purge(days=30) == ["v-old"]


def test_eligible_excludes_visitors_under_legal_hold():
    _old_conversation("v-held", days_old=40)
    compliance.place_legal_hold("v-held", "litigation", "admin")
    assert compliance.eligible_visitors_for_purge(days=30) == []


def test_eligible_uses_most_recent_of_multiple_signals():
    """A visitor whose conversation is old but who visited a page recently
    must NOT be purged -- last activity is the max across signals."""
    _old_conversation("v-mixed", days_old=90)
    db.VisitorPageView.create(visitor_id="v-mixed", url="https://x.test/", created_at=utcnow() - timedelta(days=1))
    assert compliance.eligible_visitors_for_purge(days=30) == []


# ── run_retention_purge ────────────────────────────────────────────────────────

def test_run_retention_purge_deletes_eligible_and_archives():
    _old_conversation("v-purge", days_old=400)
    compliance.set_retention_config(days=365)
    result = compliance.run_retention_purge()
    assert result["purged_visitors"] == 1
    assert db.Conversation.select().where(db.Conversation.visitor_id == "v-purge").count() == 0
    assert db.DeletedVisitorArchive.select().where(db.DeletedVisitorArchive.visitor_id == "v-purge").count() == 1
    cfg = compliance.get_retention_config()
    assert cfg["last_run_at"] != ""
    assert cfg["last_run_count"] == 1


def test_run_retention_purge_skips_legal_hold():
    _old_conversation("v-purge-held", days_old=400)
    compliance.place_legal_hold("v-purge-held", "hold", "admin")
    compliance.set_retention_config(days=365)
    result = compliance.run_retention_purge()
    assert result["purged_visitors"] == 0
    assert db.Conversation.select().where(db.Conversation.visitor_id == "v-purge-held").count() == 1


# ── DSAR export ────────────────────────────────────────────────────────────────

def test_export_visitor_data_is_read_only():
    _old_conversation("v-export", days_old=1)
    result = compliance.export_visitor_data("v-export")
    assert result["visitor_id"] == "v-export"
    assert result["item_count"] == 1
    # Confirm nothing was deleted by the export.
    assert db.Conversation.select().where(db.Conversation.visitor_id == "v-export").count() == 1
