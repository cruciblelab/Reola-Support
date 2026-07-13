"""Tests for News/Notifications "announcements" content: the in-process cache
(server/announcements.py), the admin CRUD surface
(server/routes/admin/announcements.py), and the public /api/config payload
(server/main.py:public_config) that the widget's Home tab + bubble scheduler
read.

This is a deliberately separate system from server/proactive.py (see that
module's docstring) — covered here independently rather than reusing its
test file.
"""
import pytest
from fastapi import HTTPException

from server import database as db
from server import announcements
from server.routes.admin import announcements as announcements_routes
from server.routes.admin._schemas import AnnouncementCreate, AnnouncementUpdate


def _clear_tables():
    db.Announcement.delete().execute()
    db.AuditLog.delete().execute()
    db.Agent.delete().execute()


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    _clear_tables()
    announcements.invalidate()
    yield
    _clear_tables()
    announcements.invalidate()


def _admin():
    return db.Agent.create(username="ann_admin", password_hash="x", role="admin")


# ── server/announcements.py: live_announcements() cache ─────────────────────

def test_live_announcements_returns_only_published_rows():
    db.Announcement.create(kind="news", title="Live", body="b", is_published=True)
    db.Announcement.create(kind="news", title="Draft", body="b", is_published=False)
    announcements.invalidate()
    titles = {a["title"] for a in announcements.live_announcements()}
    assert titles == {"Live"}


def test_live_announcements_excludes_outside_date_window():
    from datetime import timedelta
    from server.clock import utcnow
    now = utcnow()
    db.Announcement.create(kind="news", title="NotYetStarted", body="b",
                            is_published=True, starts_at=now + timedelta(days=1))
    db.Announcement.create(kind="news", title="AlreadyEnded", body="b",
                            is_published=True, ends_at=now - timedelta(days=1))
    db.Announcement.create(kind="news", title="InWindow", body="b",
                            is_published=True, starts_at=now - timedelta(days=1),
                            ends_at=now + timedelta(days=1))
    announcements.invalidate()
    titles = {a["title"] for a in announcements.live_announcements()}
    assert titles == {"InWindow"}


def test_live_announcements_dict_shape_excludes_admin_only_fields():
    db.Announcement.create(kind="notification", title="Shaped", body="msg",
                            icon_emoji="🔔", is_published=True, show_as_bubble=True,
                            url_pattern="/x*", time_on_page_seconds=15,
                            display_rule="once", throttle_hours=12, sort_order=2)
    announcements.invalidate()
    [a] = announcements.live_announcements()
    assert set(a.keys()) == {
        "id", "kind", "title", "body", "icon_emoji", "show_as_bubble",
        "url_pattern", "time_on_page_seconds", "display_rule", "throttle_hours",
    }
    assert "is_published" not in a
    assert "created_at" not in a
    assert "sort_order" not in a


def test_live_announcements_caches_until_invalidate():
    db.Announcement.create(kind="news", title="Cached", body="b", is_published=True)
    announcements.invalidate()
    assert len(announcements.live_announcements()) == 1

    db.Announcement.create(kind="news", title="AddedAfterWarm", body="b", is_published=True)
    assert len(announcements.live_announcements()) == 1  # stale cache, pre-invalidate

    announcements.invalidate()
    assert len(announcements.live_announcements()) == 2


def test_live_announcements_orders_by_sort_order_then_id_desc():
    a1 = db.Announcement.create(kind="news", title="A", body="b", is_published=True, sort_order=5)
    a2 = db.Announcement.create(kind="news", title="B", body="b", is_published=True, sort_order=1)
    a3 = db.Announcement.create(kind="news", title="C", body="b", is_published=True, sort_order=1)
    announcements.invalidate()
    ids = [a["id"] for a in announcements.live_announcements()]
    assert ids == [a3.id, a2.id, a1.id]


# ── server/routes/admin/announcements.py: CRUD ───────────────────────────────

def test_create_announcement_persists_and_audits():
    admin = _admin()
    req = AnnouncementCreate(kind="notification", title="Maintenance window",
                              body="We'll be down briefly tonight.", icon_emoji="🔧")
    result = announcements_routes.create_announcement(req, admin=admin)

    assert result["title"] == "Maintenance window"
    assert result["kind"] == "notification"
    stored = db.Announcement.get(db.Announcement.id == result["id"])
    assert stored.body == "We'll be down briefly tonight."

    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "announcement_create"
    assert audit.target_id == result["id"]


def test_create_announcement_rejects_invalid_kind():
    admin = _admin()
    req = AnnouncementCreate(kind="bogus", title="Bad")
    with pytest.raises(HTTPException) as exc:
        announcements_routes.create_announcement(req, admin=admin)
    assert exc.value.status_code == 400


def test_create_announcement_rejects_invalid_display_rule():
    admin = _admin()
    req = AnnouncementCreate(kind="news", title="Bad", display_rule="bogus")
    with pytest.raises(HTTPException) as exc:
        announcements_routes.create_announcement(req, admin=admin)
    assert exc.value.status_code == 400


def test_create_announcement_invalidates_cache():
    admin = _admin()
    assert announcements.live_announcements() == []  # warms an empty cache
    req = AnnouncementCreate(kind="news", title="New")
    announcements_routes.create_announcement(req, admin=admin)
    assert len(announcements.live_announcements()) == 1  # not stale


def test_list_announcements_orders_newest_first_within_sort_order():
    admin = _admin()
    first = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="First"), admin=admin)
    second = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="Second"), admin=admin)
    listed = announcements_routes.list_announcements(admin=admin)
    assert [a["id"] for a in listed] == [second["id"], first["id"]]


def test_update_announcement_partial_update_only_touches_given_fields():
    admin = _admin()
    created = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="Orig", body="orig text", icon_emoji="📰"),
        admin=admin)

    announcements_routes.update_announcement(
        created["id"], AnnouncementUpdate(sort_order=99), admin=admin)

    fresh = db.Announcement.get(db.Announcement.id == created["id"])
    assert fresh.sort_order == 99
    assert fresh.title == "Orig"  # untouched
    assert fresh.body == "orig text"  # untouched
    assert fresh.icon_emoji == "📰"  # untouched


def test_update_announcement_can_unpublish():
    admin = _admin()
    created = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="ToUnpublish"), admin=admin)
    announcements.invalidate()
    assert len(announcements.live_announcements()) == 1

    announcements_routes.update_announcement(
        created["id"], AnnouncementUpdate(is_published=False), admin=admin)

    assert announcements.live_announcements() == []


def test_update_announcement_rejects_invalid_kind():
    admin = _admin()
    created = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="X"), admin=admin)
    with pytest.raises(HTTPException) as exc:
        announcements_routes.update_announcement(
            created["id"], AnnouncementUpdate(kind="bogus"), admin=admin)
    assert exc.value.status_code == 400


def test_update_announcement_unknown_id_raises_404():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        announcements_routes.update_announcement(
            999999, AnnouncementUpdate(title="x"), admin=admin)
    assert exc.value.status_code == 404


def test_update_announcement_clear_starts_at_and_ends_at():
    from server.clock import utcnow
    admin = _admin()
    created = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="Windowed", starts_at=utcnow().isoformat(),
                            ends_at=utcnow().isoformat()),
        admin=admin)

    announcements_routes.update_announcement(
        created["id"], AnnouncementUpdate(clear_starts_at=True, clear_ends_at=True),
        admin=admin)

    fresh = db.Announcement.get(db.Announcement.id == created["id"])
    assert fresh.starts_at is None
    assert fresh.ends_at is None


def test_delete_announcement_removes_row_and_invalidates_cache():
    admin = _admin()
    created = announcements_routes.create_announcement(
        AnnouncementCreate(kind="news", title="ToDelete"), admin=admin)
    assert len(announcements.live_announcements()) == 1

    announcements_routes.delete_announcement(created["id"], admin=admin)

    assert db.Announcement.get_or_none(db.Announcement.id == created["id"]) is None
    assert announcements.live_announcements() == []


def test_delete_announcement_unknown_id_raises_404():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        announcements_routes.delete_announcement(999999, admin=admin)
    assert exc.value.status_code == 404


# ── server/main.py: public_config() wiring ───────────────────────────────────

def test_public_config_includes_live_announcements():
    import server.main as m
    db.Announcement.create(kind="news", title="Live", body="hi", icon_emoji="📰",
                            is_published=True, show_as_bubble=True, url_pattern="*",
                            time_on_page_seconds=5, display_rule="once", throttle_hours=24)
    announcements.invalidate()

    cfg = m.public_config()
    assert len(cfg["announcements"]) == 1
    assert cfg["announcements"][0]["title"] == "Live"


def test_public_config_home_show_toggles_default_true():
    import server.main as m
    cfg = m.public_config()
    assert cfg["home_show_notifications"] is True
    assert cfg["home_show_news"] is True
    assert cfg["home_show_articles"] is True


def test_public_config_home_show_toggles_respect_overrides():
    import server.main as m
    from server import settings_cache
    db.Setting.create(key="home_show_notifications", value="false")
    db.Setting.create(key="home_show_news", value="false")
    db.Setting.create(key="home_show_articles", value="false")
    settings_cache.invalidate()
    try:
        cfg = m.public_config()
        assert cfg["home_show_notifications"] is False
        assert cfg["home_show_news"] is False
        assert cfg["home_show_articles"] is False
    finally:
        db.Setting.delete().where(db.Setting.key.in_(
            ["home_show_notifications", "home_show_news", "home_show_articles"])).execute()
        settings_cache.invalidate()
