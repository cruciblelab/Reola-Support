"""Tests for the public REST API feature: key generation/hashing/auth
(server/api_keys.py), admin CRUD with reveal-once secrets
(server/routes/admin/api_keys.py), and the public /api/v1/* router itself
(server/routes/public_api.py) — header auth, scopes, rate-limit wiring, and
pagination.

Generic rate-limit window behaviour (allow() under repeated calls) is already
covered by tests/test_security.py; here we only confirm the public API's auth
dependency calls into it and reacts correctly to its result.
"""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import database as db
from server import api_keys
from server import ratelimit
from server.auth import require_permission
from server.routes.admin import api_keys as api_keys_routes
from server.routes.admin._schemas import ApiKeyCreate, ApiKeyUpdate


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    # Tests share one SQLite file for the session (see tests/test_sla.py).
    # IDs get reused after delete(), so any leftover rate-limit counters
    # keyed by api-key id from a previous test must be cleared too.
    db.Message.delete().execute()
    db.ConversationTag.delete().execute()
    db.Conversation.delete().execute()
    db.ContactIdentity.delete().execute()
    db.Contact.delete().execute()
    db.TeamMember.delete().execute()
    db.Team.delete().execute()
    db.Department.delete().execute()
    db.Tag.delete().execute()
    db.ApiKey.delete().execute()
    db.Agent.delete().execute()
    db.AuditLog.delete().execute()
    ratelimit._store.clear()
    yield


def _make_key(scopes=("read", "write"), enabled=True):
    full_secret, prefix, key_hash = api_keys.generate_key()
    k = db.ApiKey.create(
        name="Test Key", key_prefix=prefix, key_hash=key_hash,
        scopes=json.dumps(list(scopes)), is_enabled=enabled,
    )
    return k, full_secret


@pytest.fixture
def client():
    import server.main as m
    return TestClient(m.app)


# ── server/api_keys.py: generation, hashing, auth ────────────────────────────

def test_generate_key_has_prefix_and_unique_secret():
    s1, p1, h1 = api_keys.generate_key()
    s2, p2, h2 = api_keys.generate_key()
    assert s1.startswith("stk_")
    assert s1 != s2
    assert h1 != h2
    assert p1 == s1[:12]


def test_authenticate_roundtrip_valid_key():
    k, secret = _make_key()
    found = api_keys.authenticate(secret)
    assert found is not None
    assert found.id == k.id
    refreshed = db.ApiKey.get(db.ApiKey.id == k.id)
    assert refreshed.last_used_at is not None


def test_authenticate_rejects_unknown_secret():
    assert api_keys.authenticate("stk_not-a-real-key") is None


def test_authenticate_rejects_empty_string():
    assert api_keys.authenticate("") is None


def test_authenticate_rejects_disabled_key():
    _, secret = _make_key(enabled=False)
    assert api_keys.authenticate(secret) is None


def test_has_scope():
    k, _ = _make_key(scopes=("read",))
    assert api_keys.has_scope(k, "read") is True
    assert api_keys.has_scope(k, "write") is False


def test_has_scope_handles_corrupt_json():
    k, _ = _make_key()
    k.scopes = "not json"
    assert api_keys.has_scope(k, "read") is False


# ── manage_api_keys permission gating ────────────────────────────────────────

def test_manage_api_keys_denied_without_permission():
    agent = db.Agent.create(username="ak_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_api_keys")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_api_keys_allowed_for_admin_role():
    agent = db.Agent.create(username="ak_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_api_keys")
    assert dep(agent=agent) is agent


def test_manage_api_keys_allowed_with_explicit_permission():
    agent = db.Agent.create(
        username="ak_perm_explicit", password_hash="x", role="agent",
        permissions=json.dumps(["manage_api_keys"]),
    )
    dep = require_permission("manage_api_keys")
    assert dep(agent=agent) is agent


# ── Admin CRUD: secret revealed exactly once ─────────────────────────────────

def test_create_api_key_returns_secret_once_list_never_does():
    admin = db.Agent.create(username="ak_admin1", password_hash="x", role="admin")
    created = api_keys_routes.create_api_key(
        ApiKeyCreate(name="Zendesk sync", scopes=["read"]), admin=admin
    )
    assert created["secret"].startswith("stk_")
    assert created["key_prefix"] == created["secret"][:12]

    listed = api_keys_routes.list_api_keys(admin=admin)
    assert len(listed) == 1
    assert "secret" not in listed[0]
    assert "key_hash" not in listed[0]
    assert listed[0]["key_prefix"] == created["key_prefix"]


def test_create_api_key_rejects_invalid_scope():
    admin = db.Agent.create(username="ak_admin2", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        api_keys_routes.create_api_key(
            ApiKeyCreate(name="Bad", scopes=["delete-everything"]), admin=admin
        )
    assert exc.value.status_code == 400


def test_update_api_key_toggle_enabled_and_rename():
    admin = db.Agent.create(username="ak_admin3", password_hash="x", role="admin")
    created = api_keys_routes.create_api_key(
        ApiKeyCreate(name="Original", scopes=["read"]), admin=admin
    )
    api_keys_routes.update_api_key(
        created["id"], ApiKeyUpdate(name="Renamed", is_enabled=False), admin=admin
    )
    updated = db.ApiKey.get(db.ApiKey.id == created["id"])
    assert updated.name == "Renamed"
    assert updated.is_enabled is False


def test_update_api_key_can_change_scopes():
    admin = db.Agent.create(username="ak_admin4", password_hash="x", role="admin")
    created = api_keys_routes.create_api_key(
        ApiKeyCreate(name="K", scopes=["read"]), admin=admin
    )
    api_keys_routes.update_api_key(
        created["id"], ApiKeyUpdate(scopes=["read", "write"]), admin=admin
    )
    updated = db.ApiKey.get(db.ApiKey.id == created["id"])
    assert sorted(json.loads(updated.scopes)) == ["read", "write"]


def test_update_api_key_404_for_unknown_id():
    admin = db.Agent.create(username="ak_admin5", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        api_keys_routes.update_api_key(999999, ApiKeyUpdate(name="x"), admin=admin)
    assert exc.value.status_code == 404


def test_delete_api_key_removes_row_and_audits():
    admin = db.Agent.create(username="ak_admin6", password_hash="x", role="admin")
    created = api_keys_routes.create_api_key(
        ApiKeyCreate(name="ToDelete", scopes=["read"]), admin=admin
    )
    api_keys_routes.delete_api_key(created["id"], admin=admin)
    assert db.ApiKey.get_or_none(db.ApiKey.id == created["id"]) is None
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "api_key_delete"


def test_delete_api_key_404_for_unknown_id():
    admin = db.Agent.create(username="ak_admin7", password_hash="x", role="admin")
    with pytest.raises(HTTPException) as exc:
        api_keys_routes.delete_api_key(999999, admin=admin)
    assert exc.value.status_code == 404


# ── Public API (/api/v1/*) — exercised via TestClient for real header auth ──

def test_me_requires_a_key(client):
    r = client.get("/api/v1/me")
    assert r.status_code == 401


def test_me_rejects_invalid_key(client):
    r = client.get("/api/v1/me", headers={"Authorization": "Bearer stk_bogus"})
    assert r.status_code == 401


def test_me_accepts_bearer_header(client):
    k, secret = _make_key(scopes=("read", "write"))
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {secret}"})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == k.id
    assert sorted(body["scopes"]) == ["read", "write"]


def test_me_accepts_x_api_key_header(client):
    k, secret = _make_key(scopes=("read",))
    r = client.get("/api/v1/me", headers={"X-API-Key": secret})
    assert r.status_code == 200
    assert r.json()["id"] == k.id


def test_disabled_key_is_rejected(client):
    _, secret = _make_key(enabled=False)
    r = client.get("/api/v1/me", headers={"X-API-Key": secret})
    assert r.status_code == 401


def test_read_scope_cannot_send_message(client):
    conv = db.Conversation.create(visitor_id="v_pub_1", status="open")
    _, secret = _make_key(scopes=("read",))
    r = client.post(
        f"/api/v1/conversations/{conv.id}/messages", json={"content": "hi"},
        headers={"X-API-Key": secret},
    )
    assert r.status_code == 403


def test_write_scope_can_send_message_and_sets_first_response_at(client):
    conv = db.Conversation.create(visitor_id="v_pub_2", status="open")
    assert conv.first_response_at is None
    _, secret = _make_key(scopes=("write",))

    r = client.post(
        f"/api/v1/conversations/{conv.id}/messages", json={"content": "hello there"},
        headers={"X-API-Key": secret},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["content"] == "hello there"
    assert body["sender_type"] == "agent"

    refreshed = db.Conversation.get(db.Conversation.id == conv.id)
    assert refreshed.first_response_at is not None

    first_ts = refreshed.first_response_at
    client.post(
        f"/api/v1/conversations/{conv.id}/messages", json={"content": "second"},
        headers={"X-API-Key": secret},
    )
    refreshed2 = db.Conversation.get(db.Conversation.id == conv.id)
    assert refreshed2.first_response_at == first_ts


def test_send_message_404_for_unknown_conversation(client):
    _, secret = _make_key(scopes=("write",))
    r = client.post(
        "/api/v1/conversations/999999/messages", json={"content": "hi"},
        headers={"X-API-Key": secret},
    )
    assert r.status_code == 404


def test_send_message_rejects_empty_content(client):
    conv = db.Conversation.create(visitor_id="v_pub_3", status="open")
    _, secret = _make_key(scopes=("write",))
    r = client.post(
        f"/api/v1/conversations/{conv.id}/messages", json={"content": "   "},
        headers={"X-API-Key": secret},
    )
    assert r.status_code == 400


def test_close_conversation(client):
    conv = db.Conversation.create(visitor_id="v_pub_4", status="open")
    _, secret = _make_key(scopes=("write",))
    r = client.post(f"/api/v1/conversations/{conv.id}/close", headers={"X-API-Key": secret})
    assert r.status_code == 200
    refreshed = db.Conversation.get(db.Conversation.id == conv.id)
    assert refreshed.status == "closed"
    assert refreshed.closed_at is not None


def test_read_scope_cannot_close_conversation(client):
    conv = db.Conversation.create(visitor_id="v_pub_5", status="open")
    _, secret = _make_key(scopes=("read",))
    r = client.post(f"/api/v1/conversations/{conv.id}/close", headers={"X-API-Key": secret})
    assert r.status_code == 403


def test_get_conversation_detail_includes_messages(client):
    conv = db.Conversation.create(visitor_id="v_pub_6", status="open")
    db.Message.create(conversation=conv, sender_type="visitor", sender_name="Visitor", content="help please")
    _, secret = _make_key(scopes=("read",))
    r = client.get(f"/api/v1/conversations/{conv.id}", headers={"X-API-Key": secret})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == conv.id
    assert len(body["messages"]) == 1
    assert body["messages"][0]["content"] == "help please"


def test_get_conversation_404(client):
    _, secret = _make_key(scopes=("read",))
    r = client.get("/api/v1/conversations/999999", headers={"X-API-Key": secret})
    assert r.status_code == 404


def test_list_conversations_filters_by_status_and_paginates(client):
    for i in range(3):
        db.Conversation.create(visitor_id=f"v_list_open_{i}", status="open")
    db.Conversation.create(visitor_id="v_list_closed", status="closed")
    _, secret = _make_key(scopes=("read",))

    r = client.get("/api/v1/conversations", params={"status": "open"}, headers={"X-API-Key": secret})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert all(c["status"] == "open" for c in body["conversations"])

    r2 = client.get(
        "/api/v1/conversations", params={"page": 1, "page_size": 2}, headers={"X-API-Key": secret}
    )
    body2 = r2.json()
    assert body2["page_size"] == 2
    assert len(body2["conversations"]) == 2
    assert body2["total"] == 4


def test_list_conversations_page_size_capped(client):
    _, secret = _make_key(scopes=("read",))
    r = client.get("/api/v1/conversations", params={"page_size": 500}, headers={"X-API-Key": secret})
    assert r.status_code == 422


def test_rate_limit_exceeded_returns_429(client, monkeypatch):
    monkeypatch.setattr(ratelimit, "allow", lambda *a, **k: False)
    _, secret = _make_key()
    r = client.get("/api/v1/me", headers={"X-API-Key": secret})
    assert r.status_code == 429


# ── Public API v1 — contacts ──────────────────────────────────────────────────

def test_create_contact_is_idempotent_per_visitor_id(client):
    _, secret = _make_key(scopes=("write",))
    r1 = client.post("/api/v1/contacts", json={"visitor_id": "v_c1", "name": "Ada"},
                      headers={"X-API-Key": secret})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["name"] == "Ada"

    r2 = client.post("/api/v1/contacts", json={"visitor_id": "v_c1", "name": "Different"},
                      headers={"X-API-Key": secret})
    assert r2.status_code == 200
    assert r2.json()["id"] == body1["id"]
    assert r2.json()["name"] == "Ada"  # existing identity reused, not overwritten


def test_create_contact_rejects_blank_visitor_id(client):
    _, secret = _make_key(scopes=("write",))
    r = client.post("/api/v1/contacts", json={"visitor_id": "   "}, headers={"X-API-Key": secret})
    assert r.status_code == 400


def test_read_scope_cannot_create_contact(client):
    _, secret = _make_key(scopes=("read",))
    r = client.post("/api/v1/contacts", json={"visitor_id": "v_c2"}, headers={"X-API-Key": secret})
    assert r.status_code == 403


def test_get_contact_detail(client):
    _, secret = _make_key(scopes=("write", "read"))
    created = client.post("/api/v1/contacts", json={"visitor_id": "v_c3", "email": "a@b.com"},
                           headers={"X-API-Key": secret}).json()
    r = client.get(f"/api/v1/contacts/{created['id']}", headers={"X-API-Key": secret})
    assert r.status_code == 200
    assert r.json()["email"] == "a@b.com"
    assert r.json()["identities"][0]["visitor_id"] == "v_c3"


def test_get_contact_detail_404(client):
    _, secret = _make_key(scopes=("read",))
    r = client.get("/api/v1/contacts/999999", headers={"X-API-Key": secret})
    assert r.status_code == 404


def test_find_contact_by_visitor_id(client):
    _, secret = _make_key(scopes=("write", "read"))
    created = client.post("/api/v1/contacts", json={"visitor_id": "v_c4"},
                           headers={"X-API-Key": secret}).json()
    r = client.get("/api/v1/contacts", params={"visitor_id": "v_c4"}, headers={"X-API-Key": secret})
    assert r.status_code == 200
    assert [i["id"] for i in r.json()["items"]] == [created["id"]]


def test_find_contact_by_visitor_id_no_match(client):
    _, secret = _make_key(scopes=("read",))
    r = client.get("/api/v1/contacts", params={"visitor_id": "v_does_not_exist"}, headers={"X-API-Key": secret})
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_find_contact_by_email(client):
    _, secret = _make_key(scopes=("write", "read"))
    created = client.post("/api/v1/contacts", json={"visitor_id": "v_c5", "email": "Find.Me@Example.com"},
                           headers={"X-API-Key": secret}).json()
    r = client.get("/api/v1/contacts", params={"email": "find.me@example.com"}, headers={"X-API-Key": secret})
    assert r.status_code == 200
    assert [i["id"] for i in r.json()["items"]] == [created["id"]]


def test_find_contact_requires_a_filter(client):
    _, secret = _make_key(scopes=("read",))
    r = client.get("/api/v1/contacts", headers={"X-API-Key": secret})
    assert r.status_code == 400


def test_merge_contacts(client):
    _, secret = _make_key(scopes=("write", "read"))
    survivor = client.post("/api/v1/contacts", json={"visitor_id": "v_c6", "name": "Survivor"},
                            headers={"X-API-Key": secret}).json()
    loser = client.post("/api/v1/contacts", json={"visitor_id": "v_c7", "email": "loser@x.com"},
                         headers={"X-API-Key": secret}).json()

    r = client.post("/api/v1/contacts/merge",
                     json={"survivor_id": survivor["id"], "loser_id": loser["id"]},
                     headers={"X-API-Key": secret})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == survivor["id"]
    assert body["email"] == "loser@x.com"  # blank field filled from loser
    vids = {i["visitor_id"] for i in body["identities"]}
    assert vids == {"v_c6", "v_c7"}


def test_merge_contacts_rejects_self_merge(client):
    _, secret = _make_key(scopes=("write", "read"))
    c = client.post("/api/v1/contacts", json={"visitor_id": "v_c8"}, headers={"X-API-Key": secret}).json()
    r = client.post("/api/v1/contacts/merge", json={"survivor_id": c["id"], "loser_id": c["id"]},
                     headers={"X-API-Key": secret})
    assert r.status_code == 400


def test_read_scope_cannot_merge_contacts(client):
    _, secret = _make_key(scopes=("read",))
    r = client.post("/api/v1/contacts/merge", json={"survivor_id": 1, "loser_id": 2},
                     headers={"X-API-Key": secret})
    assert r.status_code == 403


# ── Public API v1 — conversation creation ────────────────────────────────────

def test_create_conversation_creates_contact_and_conversation(client):
    _, secret = _make_key(scopes=("write",))
    r = client.post("/api/v1/conversations",
                     json={"visitor_id": "v_conv1", "visitor_name": "Grace", "visitor_email": "g@x.com"},
                     headers={"X-API-Key": secret})
    assert r.status_code == 200
    body = r.json()
    assert body["created"] is True
    assert body["visitor_name"] == "Grace"
    assert body["channel"] == "api"

    conv = db.Conversation.get(db.Conversation.id == body["id"])
    assert conv.contact is not None
    assert conv.contact.email == "g@x.com"


def test_create_conversation_reuses_open_conversation_for_same_visitor(client):
    _, secret = _make_key(scopes=("write",))
    r1 = client.post("/api/v1/conversations", json={"visitor_id": "v_conv2"}, headers={"X-API-Key": secret})
    r2 = client.post("/api/v1/conversations", json={"visitor_id": "v_conv2"}, headers={"X-API-Key": secret})
    assert r1.json()["id"] == r2.json()["id"]
    assert r1.json()["created"] is True
    assert r2.json()["created"] is False


def test_create_conversation_with_initial_message_stores_it(client):
    _, secret = _make_key(scopes=("write", "read"))
    r = client.post("/api/v1/conversations",
                     json={"visitor_id": "v_conv3", "initial_message": "I need help"},
                     headers={"X-API-Key": secret})
    conv_id = r.json()["id"]
    detail = client.get(f"/api/v1/conversations/{conv_id}", headers={"X-API-Key": secret}).json()
    assert len(detail["messages"]) == 1
    assert detail["messages"][0]["content"] == "I need help"
    assert detail["messages"][0]["sender_type"] == "visitor"


def test_create_conversation_rejects_blank_visitor_id(client):
    _, secret = _make_key(scopes=("write",))
    r = client.post("/api/v1/conversations", json={"visitor_id": ""}, headers={"X-API-Key": secret})
    assert r.status_code == 400


def test_read_scope_cannot_create_conversation(client):
    _, secret = _make_key(scopes=("read",))
    r = client.post("/api/v1/conversations", json={"visitor_id": "v_conv4"}, headers={"X-API-Key": secret})
    assert r.status_code == 403


# ── Public API v1 — conversation metadata mutation ───────────────────────────

def test_update_metadata_sets_priority_department_team_agent_and_tags(client):
    conv = db.Conversation.create(visitor_id="v_meta1", status="open")
    dept = db.Department.create(name="Sales")
    team = db.Team.create(name="VIP Team")
    agent = db.Agent.create(username="meta_agent1", password_hash="x")
    tag = db.Tag.create(name="urgent")
    _, secret = _make_key(scopes=("write",))

    r = client.patch(f"/api/v1/conversations/{conv.id}/metadata", json={
        "priority": "high",
        "department_id": dept.id,
        "team_id": team.id,
        "assigned_agent_id": agent.id,
        "tag_ids": [tag.id],
    }, headers={"X-API-Key": secret})
    assert r.status_code == 200
    body = r.json()
    assert body["priority"] == "high"
    assert body["status"] == "assigned"

    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.department_id == dept.id
    assert fresh.team_id == team.id
    assert fresh.assigned_to_id == agent.id
    tags = list(db.ConversationTag.select().where(db.ConversationTag.conversation == fresh))
    assert len(tags) == 1 and tags[0].tag_id == tag.id


def test_update_metadata_can_explicitly_clear_department(client):
    dept = db.Department.create(name="Support")
    conv = db.Conversation.create(visitor_id="v_meta2", status="open", department=dept)
    _, secret = _make_key(scopes=("write",))

    r = client.patch(f"/api/v1/conversations/{conv.id}/metadata", json={"department_id": None},
                      headers={"X-API-Key": secret})
    assert r.status_code == 200
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.department_id is None


def test_update_metadata_omitted_fields_are_left_untouched(client):
    conv = db.Conversation.create(visitor_id="v_meta3", status="open", priority="high")
    _, secret = _make_key(scopes=("write",))
    r = client.patch(f"/api/v1/conversations/{conv.id}/metadata", json={}, headers={"X-API-Key": secret})
    assert r.status_code == 200
    fresh = db.Conversation.get(db.Conversation.id == conv.id)
    assert fresh.priority == "high"


def test_update_metadata_rejects_invalid_priority(client):
    conv = db.Conversation.create(visitor_id="v_meta4", status="open")
    _, secret = _make_key(scopes=("write",))
    r = client.patch(f"/api/v1/conversations/{conv.id}/metadata", json={"priority": "urgent!"},
                      headers={"X-API-Key": secret})
    assert r.status_code == 400


def test_update_metadata_404_for_unknown_department(client):
    conv = db.Conversation.create(visitor_id="v_meta5", status="open")
    _, secret = _make_key(scopes=("write",))
    r = client.patch(f"/api/v1/conversations/{conv.id}/metadata", json={"department_id": 999999},
                      headers={"X-API-Key": secret})
    assert r.status_code == 404


def test_update_metadata_404_for_unknown_conversation(client):
    _, secret = _make_key(scopes=("write",))
    r = client.patch("/api/v1/conversations/999999/metadata", json={"priority": "low"},
                      headers={"X-API-Key": secret})
    assert r.status_code == 404


def test_read_scope_cannot_update_metadata(client):
    conv = db.Conversation.create(visitor_id="v_meta6", status="open")
    _, secret = _make_key(scopes=("read",))
    r = client.patch(f"/api/v1/conversations/{conv.id}/metadata", json={"priority": "low"},
                      headers={"X-API-Key": secret})
    assert r.status_code == 403
