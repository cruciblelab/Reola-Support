"""Tests for the caching/batching work in ref_cache.py, department_cache.py,
sla.py's policy cache, agent_lookup.py, and the batched serializers in
routes/admin/_base.py (_conv_summaries_batch, _msg_dicts_batch).

Two things are being proven here that a normal correctness test wouldn't
catch on its own:
  1. Query count actually stays flat as row count grows (the whole point of
     batching) — via _count_queries(), a context manager around
     db.database.execute_sql.
  2. The batched output attributes the right last_message/unread_count/tags/
     assigned_to/department to the right conversation — a grouping or zip
     bug here would silently cross-wire two rows' data while still "running
     without errors".
"""
from __future__ import annotations
from contextlib import contextmanager

import pytest

from server import database as db
from server import department_cache, sla
from server.routes.admin._base import _conv_summaries_batch, _msg_dicts_batch, _dept_dict


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    # Children before parents, per the foreign_keys=ON pragma (see test_sla.py).
    # AuditLog is cleared both before and after (see test_audit_chain.py) since
    # the route-level tests below go through create_department/delete_department,
    # which write real AuditLog rows via _audit() — test_security.py's audit-log
    # test assumes that table starts empty, so leftovers here would break it.
    db.AuditLog.delete().execute()
    db.ConversationTag.delete().execute()
    db.Tag.delete().execute()
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.SLAPolicy.delete().execute()
    db.Agent.delete().execute()
    db.Department.delete().execute()
    yield
    db.AuditLog.delete().execute()


@contextmanager
def _count_queries():
    """Counts real SQL round-trips made inside the `with` block.

    Wraps db.database.execute_sql, the single choke point every peewee
    query/insert/update goes through (Database.execute() calls
    self.execute_sql(sql, params) — see peewee.py), so this counts actual
    round-trips regardless of which query-building API was used to get there.
    """
    count = 0
    original = db.database.execute_sql

    def _wrapped(*args, **kwargs):
        nonlocal count
        count += 1
        return original(*args, **kwargs)

    db.database.execute_sql = _wrapped
    try:
        yield lambda: count
    finally:
        db.database.execute_sql = original


# ── _conv_summaries_batch: query count stays flat as row count grows ────────

def _make_conv(visitor_id, **kw):
    return db.Conversation.create(visitor_id=visitor_id, **kw)


def test_conv_summaries_batch_query_count_does_not_grow_with_row_count():
    one = [_make_conv("v_flat_1")]
    five = [_make_conv(f"v_flat_{i}") for i in range(2, 7)]

    # Warm the department/sla caches first so a one-time cold-cache fetch
    # inside compute_sla_status doesn't make the first measured call look
    # one query heavier than the second — that's a caching artifact, not
    # something _conv_summaries_batch itself does per call.
    sla.policies_configured()
    department_cache.get_all()

    with _count_queries() as n:
        _conv_summaries_batch(one)
    count_for_one = n()

    with _count_queries() as n:
        _conv_summaries_batch(five)
    count_for_five = n()

    assert count_for_one == count_for_five
    # Sanity: this isn't trivially true because both happen to be 0 — the
    # batch helper does issue queries (last message, unread, tags), just a
    # fixed number of them regardless of how many conversations are passed.
    assert count_for_one > 0


def test_conv_summaries_batch_query_count_flat_even_with_messages_tags_agents():
    """Same flatness check, but with enough related rows per conversation
    that an N+1 implementation would visibly scale: messages, an assigned
    agent, and a tag on every conversation."""
    agent = db.Agent.create(username="batch_agent", password_hash="x", display_name="Batch Agent")
    tag = db.Tag.create(name="batch-tag")

    def _conv_with_extras(vid):
        c = db.Conversation.create(visitor_id=vid, assigned_to_id=agent.id)
        db.Message.create(conversation=c, sender_type="visitor", sender_id="v", content="hi")
        db.Message.create(conversation=c, sender_type="agent", sender_id=str(agent.id), content="hello")
        db.ConversationTag.create(conversation=c, tag=tag)
        return c

    one = [_conv_with_extras("v_extra_1")]
    five = [_conv_with_extras(f"v_extra_{i}") for i in range(2, 7)]

    sla.policies_configured()
    department_cache.get_all()

    with _count_queries() as n:
        _conv_summaries_batch(one)
    count_for_one = n()

    with _count_queries() as n:
        _conv_summaries_batch(five)
    count_for_five = n()

    assert count_for_one == count_for_five


# ── _conv_summaries_batch: correctness — right data on the right row ────────

def test_conv_summaries_batch_attributes_data_to_correct_conversation():
    dept1 = db.Department.create(name="Sales")
    dept2 = db.Department.create(name="Support")
    agent1 = db.Agent.create(username="agent_a", password_hash="x", display_name="Agent A")
    agent2 = db.Agent.create(username="agent_b", password_hash="x", display_name="Agent B")
    vip = db.Tag.create(name="vip")

    conv_a = db.Conversation.create(
        visitor_id="v_a", assigned_to_id=agent1.id, department_id=dept1.id,
    )
    db.Message.create(conversation=conv_a, sender_type="visitor", sender_id="v", content="unread 1", is_read=False)
    db.Message.create(conversation=conv_a, sender_type="visitor", sender_id="v", content="unread 2 (latest)", is_read=False)
    db.ConversationTag.create(conversation=conv_a, tag=vip)

    conv_b = db.Conversation.create(
        visitor_id="v_b", assigned_to_id=agent2.id, department_id=dept2.id,
    )
    db.Message.create(conversation=conv_b, sender_type="visitor", sender_id="v", content="already read", is_read=True)

    conv_c = db.Conversation.create(visitor_id="v_c")  # no messages, no agent, no department, no tags

    out = _conv_summaries_batch([conv_a, conv_b, conv_c])
    by_id = {row["id"]: row for row in out}

    a = by_id[conv_a.id]
    assert a["unread_count"] == 2
    assert a["last_message"]["content"] == "unread 2 (latest)"
    assert a["assigned_to"]["id"] == agent1.id
    assert a["department"]["name"] == "Sales"
    assert [t["name"] for t in a["tags"]] == ["vip"]

    b = by_id[conv_b.id]
    assert b["unread_count"] == 0
    assert b["last_message"]["content"] == "already read"
    assert b["assigned_to"]["id"] == agent2.id
    assert b["department"]["name"] == "Support"
    assert b["tags"] == []

    c = by_id[conv_c.id]
    assert c["unread_count"] == 0
    assert c["last_message"] is None
    assert c["assigned_to"] is None
    assert c["department"] is None
    assert c["tags"] == []


def test_conv_summaries_batch_empty_list_returns_empty_list():
    assert _conv_summaries_batch([]) == []


# ── _msg_dicts_batch: correctness across multiple agents/departments ────────

def test_msg_dicts_batch_resolves_avatar_and_department_per_sender():
    dept = db.Department.create(name="Eng")
    agent_in_dept = db.Agent.create(
        username="msg_agent_dept", password_hash="x", avatar_color="#111111", department_id=dept.id,
    )
    agent_no_dept = db.Agent.create(
        username="msg_agent_nodept", password_hash="x", avatar_color="#222222",
    )
    conv = db.Conversation.create(visitor_id="v_msgbatch")
    m_visitor = db.Message.create(conversation=conv, sender_type="visitor", sender_id="v", content="hi")
    m_agent_dept = db.Message.create(
        conversation=conv, sender_type="agent", sender_id=str(agent_in_dept.id), content="reply 1",
    )
    m_agent_nodept = db.Message.create(
        conversation=conv, sender_type="agent", sender_id=str(agent_no_dept.id), content="reply 2",
    )

    out = _msg_dicts_batch([m_visitor, m_agent_dept, m_agent_nodept])
    by_id = {row["id"]: row for row in out}

    assert by_id[m_visitor.id]["_avatar_color"] is None
    assert by_id[m_visitor.id]["_department_name"] is None

    assert by_id[m_agent_dept.id]["_avatar_color"] == "#111111"
    assert by_id[m_agent_dept.id]["_department_name"] == "Eng"

    assert by_id[m_agent_nodept.id]["_avatar_color"] == "#222222"
    assert by_id[m_agent_nodept.id]["_department_name"] is None


def test_msg_dicts_batch_single_agent_query_regardless_of_message_count():
    agent = db.Agent.create(username="msg_agent_many", password_hash="x")
    conv = db.Conversation.create(visitor_id="v_msgcount")
    msgs = [
        db.Message.create(conversation=conv, sender_type="agent", sender_id=str(agent.id), content=f"m{i}")
        for i in range(10)
    ]
    with _count_queries() as n:
        _msg_dicts_batch(msgs)
    assert n() == 1  # one Agent.select().where(id.in_(...)) — no department lookup, agent has none


# ── department_cache: TTL staleness + invalidate() ───────────────────────────

def test_department_cache_reflects_writes_after_invalidate():
    d = db.Department.create(name="Cache Dept", color="#000000")
    assert department_cache.get(d.id).color == "#000000"

    # Mutate the row directly via the ORM, bypassing the route layer that
    # would normally call department_cache.invalidate() — the cache should
    # keep serving the stale value until told otherwise.
    db.Department.update(color="#ffffff").where(db.Department.id == d.id).execute()
    assert department_cache.get(d.id).color == "#000000"

    department_cache.invalidate()
    assert department_cache.get(d.id).color == "#ffffff"


def test_department_cache_get_returns_none_for_falsy_or_unknown_id():
    assert department_cache.get(None) is None
    assert department_cache.get(0) is None
    assert department_cache.get(999999) is None


def test_dept_dict_uses_cache_and_returns_none_without_department():
    conv_no_dept = db.Conversation.create(visitor_id="v_nodept")
    assert _dept_dict(conv_no_dept) is None

    d = db.Department.create(name="Dict Dept", icon="🎯")
    conv = db.Conversation.create(visitor_id="v_dept", department_id=d.id)
    out = _dept_dict(conv)
    assert out == {"id": d.id, "name": "Dict Dept", "color": d.color, "icon": "🎯"}


# ── sla policy cache: TTL staleness + invalidate() ──────────────────────────

def test_sla_policy_cache_reflects_writes_after_invalidate():
    p = db.SLAPolicy.create(name="Cache Policy", first_response_minutes=30)
    assert sla.policies_configured() is True
    assert sla.match_policy(None, "normal").first_response_minutes == 30

    db.SLAPolicy.update(first_response_minutes=99).where(db.SLAPolicy.id == p.id).execute()
    # Stale cache still reports the old target.
    assert sla.match_policy(None, "normal").first_response_minutes == 30

    sla.invalidate_policy_cache()
    assert sla.match_policy(None, "normal").first_response_minutes == 99


def test_sla_policies_configured_false_when_table_empty():
    assert sla.policies_configured() is False


# ── End-to-end: admin routes actually invalidate the caches they write to ───

def test_department_route_writes_are_visible_without_manual_invalidate():
    """Exercises the actual create/update/delete department endpoints (not
    department_cache directly) to prove the invalidate() calls wired into
    routes/admin/departments_manage.py this round actually take effect —
    the route handler's own invalidate() call, not a test calling it."""
    from server.routes.admin import departments_manage as dm
    from server.routes.admin._schemas import DepartmentCreate, DepartmentUpdate

    admin = db.Agent.create(username="dept_route_admin", password_hash="x", role="admin")

    created = dm.create_department(
        DepartmentCreate(name="Route Dept", description="", color="#abcdef", icon="📦"),
        admin=admin,
    )
    dept_id = created["id"]
    assert department_cache.get(dept_id).color == "#abcdef"

    dm.update_department(dept_id, DepartmentUpdate(color="#fedcba"), admin=admin)
    # No manual department_cache.invalidate() call here — if the route's own
    # invalidation didn't run, this would still read "#abcdef".
    assert department_cache.get(dept_id).color == "#fedcba"

    dm.delete_department(dept_id, admin=admin)
    assert department_cache.get(dept_id) is None


def test_sla_policy_route_writes_are_visible_without_manual_invalidate():
    """Same proof for routes/admin/sla.py's invalidate_policy_cache() calls."""
    from server.routes.admin import sla as sla_routes
    from server.routes.admin._schemas import SLAPolicyCreate, SLAPolicyUpdate

    created = sla_routes.create_sla_policy(
        SLAPolicyCreate(name="Route Policy", first_response_minutes=15),
        agent=None,
    )
    assert sla.match_policy(None, "normal").first_response_minutes == 15

    sla_routes.update_sla_policy(
        created["id"], SLAPolicyUpdate(first_response_minutes=45), agent=None,
    )
    assert sla.match_policy(None, "normal").first_response_minutes == 45

    sla_routes.delete_sla_policy(created["id"], agent=None)
    assert sla.match_policy(None, "normal") is None
