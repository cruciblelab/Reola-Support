"""Tests for server/contacts.py: cross-channel identity resolution, merge,
and the one-time conversation-backfill that runs inside database.init_db().
"""
import pytest

from server import database as db
from server import contacts


def _clear_tables():
    db.VisitorField.delete().execute()
    db.Conversation.delete().execute()
    db.ContactIdentity.delete().execute()
    db.Contact.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    yield
    _clear_tables()


# ── get_or_create_for_visitor ────────────────────────────────────────────────

def test_get_or_create_creates_a_new_contact_on_first_visit():
    c = contacts.get_or_create_for_visitor("v1", channel="website", name="Ada", email="ada@x.com")
    assert c.name == "Ada"
    assert c.email == "ada@x.com"
    identity = db.ContactIdentity.get(db.ContactIdentity.visitor_id == "v1")
    assert identity.contact_id == c.id
    assert identity.channel == "website"


def test_get_or_create_is_idempotent_and_does_not_overwrite():
    c1 = contacts.get_or_create_for_visitor("v2", name="Ada", email="ada@x.com")
    c2 = contacts.get_or_create_for_visitor("v2", name="Different Name", email="different@x.com")
    assert c1.id == c2.id
    assert c2.name == "Ada"
    assert c2.email == "ada@x.com"
    assert db.Contact.select().count() == 1


def test_get_or_create_distinct_visitor_ids_get_distinct_contacts():
    c1 = contacts.get_or_create_for_visitor("v3a")
    c2 = contacts.get_or_create_for_visitor("v3b")
    assert c1.id != c2.id


def test_get_or_create_returns_live_survivor_after_merge():
    c1 = contacts.get_or_create_for_visitor("v4a")
    c2 = contacts.get_or_create_for_visitor("v4b")
    survivor = contacts.merge(c2.id, c1.id)
    again = contacts.get_or_create_for_visitor("v4a")
    assert again.id == survivor.id


# ── resolve ───────────────────────────────────────────────────────────────────

def test_resolve_returns_self_when_not_merged():
    c = db.Contact.create(name="Solo")
    assert contacts.resolve(c).id == c.id


def test_resolve_follows_a_multi_hop_merge_chain():
    c1 = db.Contact.create(name="A")
    c2 = db.Contact.create(name="B")
    c3 = db.Contact.create(name="C")
    c1.merged_into = c2
    c1.save()
    c2.merged_into = c3
    c2.save()
    assert contacts.resolve(c1).id == c3.id


def test_resolve_is_cycle_safe():
    c1 = db.Contact.create(name="A")
    c2 = db.Contact.create(name="B")
    c1.merged_into = c2
    c1.save()
    c2.merged_into = c1
    c2.save()
    # Must terminate, not infinite-loop.
    result = contacts.resolve(c1)
    assert result.id in (c1.id, c2.id)


# ── identities_for ────────────────────────────────────────────────────────────

def test_identities_for_lists_all_visitor_ids_for_a_contact():
    contacts.get_or_create_for_visitor("v5a")
    survivor = contacts.get_or_create_for_visitor("v5b")
    contacts.merge(survivor.id, db.ContactIdentity.get(db.ContactIdentity.visitor_id == "v5a").contact_id)
    assert set(contacts.identities_for(survivor)) == {"v5a", "v5b"}


# ── merge ─────────────────────────────────────────────────────────────────────

def test_merge_repoints_identities_and_conversations():
    survivor = contacts.get_or_create_for_visitor("v6a", name="Survivor")
    loser = contacts.get_or_create_for_visitor("v6b", name="Loser")
    conv = db.Conversation.create(visitor_id="v6b", status="open")

    result = contacts.merge(survivor.id, loser.id)

    assert result.id == survivor.id
    refreshed_identity = db.ContactIdentity.get(db.ContactIdentity.visitor_id == "v6b")
    assert refreshed_identity.contact_id == survivor.id
    refreshed_conv = db.Conversation.get(db.Conversation.id == conv.id)
    assert refreshed_conv.contact_id == survivor.id
    refreshed_loser = db.Contact.get(db.Contact.id == loser.id)
    assert refreshed_loser.merged_into_id == survivor.id


def test_merge_fills_blank_survivor_fields_from_loser_without_overwriting_set_ones():
    survivor = contacts.get_or_create_for_visitor("v7a", name="Survivor")  # email blank
    loser = contacts.get_or_create_for_visitor("v7b", name="Loser Name", email="loser@x.com")

    result = contacts.merge(survivor.id, loser.id)

    assert result.name == "Survivor"  # already set, not overwritten
    assert result.email == "loser@x.com"  # blank, filled from loser


def test_merge_rejects_self_merge():
    c = contacts.get_or_create_for_visitor("v8")
    with pytest.raises(ValueError):
        contacts.merge(c.id, c.id)


def test_merge_rejects_unknown_ids():
    c = contacts.get_or_create_for_visitor("v9")
    with pytest.raises(ValueError):
        contacts.merge(c.id, 999999)
    with pytest.raises(ValueError):
        contacts.merge(999999, c.id)


def test_merge_of_an_already_merged_pair_is_rejected_as_self_merge():
    a = contacts.get_or_create_for_visitor("v10a")
    b = contacts.get_or_create_for_visitor("v10b")
    contacts.merge(a.id, b.id)
    # b now resolves to a; merging a/b again must be treated as self-merge.
    with pytest.raises(ValueError):
        contacts.merge(a.id, b.id)


# ── profile_dict ──────────────────────────────────────────────────────────────

def test_profile_dict_includes_identities_fields_and_conversation_count():
    c = contacts.get_or_create_for_visitor("v11", name="Grace", email="grace@x.com")
    db.VisitorField.create(visitor_id="v11", key="plan", value="enterprise")
    db.Conversation.create(visitor_id="v11", status="open")
    db.Conversation.create(visitor_id="v11", status="closed")

    profile = contacts.profile_dict(c)

    assert profile["name"] == "Grace"
    assert profile["email"] == "grace@x.com"
    assert [i["visitor_id"] for i in profile["identities"]] == ["v11"]
    assert profile["fields"]["v11"] == [{"key": "plan", "value": "enterprise"}]
    assert profile["conversation_count"] == 2


def test_profile_dict_after_merge_combines_both_visitors():
    survivor = contacts.get_or_create_for_visitor("v12a")
    loser = contacts.get_or_create_for_visitor("v12b")
    db.Conversation.create(visitor_id="v12a", status="open")
    db.Conversation.create(visitor_id="v12b", status="open")
    merged = contacts.merge(survivor.id, loser.id)

    profile = contacts.profile_dict(merged)

    vids = {i["visitor_id"] for i in profile["identities"]}
    assert vids == {"v12a", "v12b"}
    assert profile["conversation_count"] == 2


# ── one-time backfill (database.py: _backfill_contacts_from_conversations) ──

def test_backfill_creates_contacts_for_pre_existing_conversations():
    # Bypass contacts.py entirely to simulate a pre-Phase-1 conversation that
    # was never given a Contact at creation time.
    db.Conversation.create(visitor_id="legacy_v1", status="open", visitor_name="Legacy", visitor_email="legacy@x.com")
    assert db.ContactIdentity.get_or_none(db.ContactIdentity.visitor_id == "legacy_v1") is None

    db.init_db()  # re-run: triggers the backfill

    identity = db.ContactIdentity.get(db.ContactIdentity.visitor_id == "legacy_v1")
    assert identity.contact.email == "legacy@x.com"


def test_backfill_is_idempotent_across_repeated_init_db_calls():
    db.Conversation.create(visitor_id="legacy_v2", status="open")
    db.init_db()
    count_after_first = db.Contact.select().count()
    db.init_db()
    db.init_db()
    assert db.Contact.select().count() == count_after_first


def test_backfill_skips_visitor_ids_that_already_have_an_identity():
    c = contacts.get_or_create_for_visitor("v_already")
    db.Conversation.create(visitor_id="v_already", status="open")
    db.init_db()
    assert db.ContactIdentity.select().where(db.ContactIdentity.visitor_id == "v_already").count() == 1
    assert db.ContactIdentity.get(db.ContactIdentity.visitor_id == "v_already").contact_id == c.id
