"""Backfilled tests for server/visitor_data.py — extracted out of
routes/admin/bulk_data.py so the automated retention purge can share it, but
previously had zero coverage of its own. A full snapshot/delete/restore round
trip matters more here than for the old manual-only flow: an unattended purge
running on a schedule has no human double-checking each deletion."""
import json
import pytest

from server import database as db
from server import visitor_data


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.Conversation.delete().execute()
    db.DeletedVisitorArchive.delete().execute()
    db.VisitorField.delete().execute()
    db.VisitorPageView.delete().execute()
    db.OfflineMessage.delete().execute()
    db.FormSubmission.delete().execute()
    db.Form.delete().execute()
    db.Tag.delete().execute()
    yield
    db.Conversation.delete().execute()
    db.DeletedVisitorArchive.delete().execute()


def _build_visitor(visitor_id="v-full"):
    conv = db.Conversation.create(visitor_id=visitor_id, visitor_name="Alice", visitor_email="a@x.test", status="closed")
    db.Message.create(conversation=conv, sender_type="visitor", content="hi")
    db.Message.create(conversation=conv, sender_type="agent", content="hello")
    db.Note.create(conversation=conv, agent_name="Bob", content="internal note")
    db.Rating.create(conversation=conv, score=5, comment="great")
    tag = db.Tag.create(name=f"tag-{visitor_id}")
    db.ConversationTag.create(conversation=conv, tag=tag)
    form = db.Form.create(name="Contact")
    db.FormSubmission.create(form=form, conversation=conv, visitor_id=visitor_id, answers_json="{}")
    db.VisitorField.create(visitor_id=visitor_id, key="plan", value="pro")
    db.VisitorPageView.create(visitor_id=visitor_id, url="https://x.test/", title="Home")
    db.OfflineMessage.create(visitor_id=visitor_id, visitor_name="Alice", message="left offline msg")
    db.FormSubmission.create(form=form, conversation=None, visitor_id=visitor_id, answers_json="{}")
    return conv, form


# ── snapshot_visitor ───────────────────────────────────────────────────────────

def test_snapshot_visitor_counts_every_row():
    _build_visitor("v-snap")
    snapshot, count = visitor_data.snapshot_visitor("v-snap")
    # 1 conv + 2 messages + 1 note + 1 rating + 1 tag + 1 conv-form-sub
    # + 1 field + 1 pageview + 1 offline + 1 loose form-sub = 11
    assert count == 11
    assert len(snapshot["conversations"]) == 1
    assert len(snapshot["conversations"][0]["messages"]) == 2
    assert snapshot["conversations"][0]["rating"]["score"] == 5
    assert len(snapshot["fields"]) == 1
    assert len(snapshot["form_submissions"]) == 1


def test_snapshot_visitor_empty_for_unknown_id():
    snapshot, count = visitor_data.snapshot_visitor("no-such-visitor")
    assert count == 0
    assert snapshot["conversations"] == []


# ── delete_one_visitor ────────────────────────────────────────────────────────

def test_delete_one_visitor_wipes_every_row_and_archives():
    _build_visitor("v-del")
    count = visitor_data.delete_one_visitor("v-del", "tester")
    assert count == 11
    assert db.Conversation.select().where(db.Conversation.visitor_id == "v-del").count() == 0
    assert db.VisitorField.select().where(db.VisitorField.visitor_id == "v-del").count() == 0
    assert db.VisitorPageView.select().where(db.VisitorPageView.visitor_id == "v-del").count() == 0
    assert db.OfflineMessage.select().where(db.OfflineMessage.visitor_id == "v-del").count() == 0
    assert db.FormSubmission.select().where(db.FormSubmission.visitor_id == "v-del").count() == 0
    archive = db.DeletedVisitorArchive.get(db.DeletedVisitorArchive.visitor_id == "v-del")
    assert archive.item_count == 11
    assert archive.deleted_by == "tester"


def test_delete_one_visitor_with_no_rows_creates_no_archive():
    count = visitor_data.delete_one_visitor("v-nothing-here", "tester")
    assert count == 0
    assert db.DeletedVisitorArchive.select().where(db.DeletedVisitorArchive.visitor_id == "v-nothing-here").count() == 0


# ── restore_visitor ────────────────────────────────────────────────────────────

def test_restore_visitor_recreates_equivalent_data():
    _build_visitor("v-restore")
    snapshot, count = visitor_data.snapshot_visitor("v-restore")
    visitor_data.delete_one_visitor("v-restore", "tester")
    assert db.Conversation.select().where(db.Conversation.visitor_id == "v-restore").count() == 0

    visitor_data.restore_visitor("v-restore", snapshot)

    conv = db.Conversation.get(db.Conversation.visitor_id == "v-restore")
    assert conv.visitor_name == "Alice"
    assert conv.visitor_email == "a@x.test"
    msgs = list(db.Message.select().where(db.Message.conversation == conv))
    assert len(msgs) == 2
    assert db.Note.select().where(db.Note.conversation == conv).count() == 1
    assert db.Rating.get(db.Rating.conversation == conv).score == 5
    assert db.VisitorField.get(db.VisitorField.visitor_id == "v-restore", db.VisitorField.key == "plan").value == "pro"
    assert db.VisitorPageView.select().where(db.VisitorPageView.visitor_id == "v-restore").count() == 1
    assert db.OfflineMessage.select().where(db.OfflineMessage.visitor_id == "v-restore").count() == 1
    # Both the conversation-scoped and loose form submissions come back.
    assert db.FormSubmission.select().where(db.FormSubmission.visitor_id == "v-restore").count() == 2


def test_restore_visitor_drops_fk_to_deleted_department_and_agent():
    """A snapshot taken before a department/agent was itself deleted must
    restore without crashing — the dangling FK is dropped, not left invalid."""
    dept = db.Department.create(name="Sales")
    agent = db.Agent.create(username="restore_agent", password_hash="x", role="agent")
    conv = db.Conversation.create(visitor_id="v-fk", department=dept, assigned_to=agent)
    snapshot, count = visitor_data.snapshot_visitor("v-fk")
    assert snapshot["conversations"][0]["department_id"] == dept.id
    assert snapshot["conversations"][0]["assigned_to_id"] == agent.id
    conv.delete_instance()
    dept.delete_instance()
    agent.delete_instance()

    visitor_data.restore_visitor("v-fk", snapshot)
    restored = db.Conversation.get(db.Conversation.visitor_id == "v-fk")
    assert restored.department_id is None
    assert restored.assigned_to_id is None


# ── purge_expired_archives ─────────────────────────────────────────────────────

def test_purge_expired_archives_removes_only_old_rows():
    from server.clock import utcnow
    from datetime import timedelta
    fresh = db.DeletedVisitorArchive.create(visitor_id="v-fresh", payload_json="{}", item_count=0, deleted_by="t")
    stale = db.DeletedVisitorArchive.create(visitor_id="v-stale", payload_json="{}", item_count=0, deleted_by="t")
    stale.deleted_at = utcnow() - timedelta(days=db.ARCHIVE_RETENTION_DAYS + 1)
    stale.save()

    visitor_data.purge_expired_archives()

    assert db.DeletedVisitorArchive.get_or_none(db.DeletedVisitorArchive.id == fresh.id) is not None
    assert db.DeletedVisitorArchive.get_or_none(db.DeletedVisitorArchive.id == stale.id) is None
