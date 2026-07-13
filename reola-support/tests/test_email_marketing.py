"""Tests for the e-mail marketing feature: emailer.py's gates (whitelist,
double opt-in, unsubscribe, rate-limit/dedupe, SMTP transport), the admin
settings/contacts/send/log routes (server/routes/admin/email.py), and the
public signup/verify/unsubscribe routes (server/routes/email_public.py).

The SMTP transport itself is always monkeypatched — these assert on the
gates around it, not on actually talking to a mail server.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request as StarletteRequest

from server import database as db
from server import emailer
from server import ratelimit
from server import background_tasks
from server.auth import require_permission
from server.routes.admin import email as email_routes
from server.routes.admin._schemas import EmailSettingsUpdate, EmailSendRequest, EmailTestSendRequest


@pytest.fixture(autouse=True)
def _db():
    db.init_db()
    db.EmailQueueItem.delete().execute()
    db.EmailBroadcastJob.delete().execute()
    db.EmailMessage.delete().execute()
    db.EmailContact.delete().execute()
    db.EmailSettings.delete().execute()
    db.Agent.delete().execute()
    db.AuditLog.delete().execute()
    ratelimit._store.clear()
    yield


@pytest.fixture
def client():
    import server.main as m
    return TestClient(m.app)


@pytest.fixture
def sent(monkeypatch):
    """Capture every SMTP send instead of dialing a real server."""
    box = []

    def fake(s, to_email, subject, html, text, unsubscribe_url=""):
        box.append({"to": to_email, "subject": subject, "html": html,
                    "text": text, "unsubscribe_url": unsubscribe_url})

    monkeypatch.setattr(emailer, "_smtp_send", fake)
    return box


def _fake_request(scheme: str = "http", host: str = "testserver") -> StarletteRequest:
    scope = {
        "type": "http", "method": "GET", "path": "/",
        "headers": [], "query_string": b"",
        "client": ("127.0.0.1", 12345), "scheme": scheme,
        "server": (host, 80),
    }
    return StarletteRequest(scope)


def _configure_smtp(**over):
    fields = dict(
        id=1, enabled=True, smtp_host="smtp.example.com", smtp_port=587,
        smtp_username="mailer", smtp_password="s3cret",
        use_tls=True, use_ssl=False,
        from_address="noreply@example.com", from_name="Test Brand",
    )
    fields.update(over)
    return db.EmailSettings.create(**fields)


def _make_contact(email="a@example.com", verified=False, unsubscribed=False, consent=True):
    return db.EmailContact.create(
        email=email, name="A",
        verify_token=f"verify-{email}-token-1234567890",
        unsubscribe_token=f"unsub-{email}-token-1234567890",
        verified=verified, unsubscribed=unsubscribed, consent_given=consent,
    )


# ── emailer.py: configuration / enablement ───────────────────────────────────

def test_valid_email():
    assert emailer.valid_email("a@b.com") is True
    assert emailer.valid_email("not-an-email") is False
    assert emailer.valid_email("") is False


def test_not_configured_when_no_settings_row():
    assert emailer.is_configured() is False
    assert emailer.is_enabled() is False


def test_configured_and_enabled_after_settings_created():
    _configure_smtp()
    assert emailer.is_configured() is True
    assert emailer.is_enabled() is True


def test_enabled_independent_of_configured():
    # enabled=True but no SMTP host/from_address yet — can still collect signups.
    _configure_smtp(smtp_host="", from_address="")
    assert emailer.is_enabled() is True
    assert emailer.is_configured() is False


# ── emailer.py: whitelist ─────────────────────────────────────────────────────

def test_is_known_email_false_for_unknown_address():
    assert emailer.is_known_email("nobody@example.com") is False


def test_is_known_email_true_once_contact_exists():
    _make_contact(email="known@example.com")
    assert emailer.is_known_email("known@example.com") is True


# ── emailer.py: send() gates ──────────────────────────────────────────────────

def test_send_rejects_when_not_configured():
    ok, msg = emailer.send("a@b.com", "Subj", "<p>hi</p>")
    assert ok is False
    assert "configured" in msg.lower()


def test_send_rejects_invalid_address():
    _configure_smtp()
    ok, msg = emailer.send("not-an-email", "Subj", "<p>hi</p>")
    assert ok is False
    assert "valid" in msg.lower()


def test_send_rejects_unknown_contact():
    _configure_smtp()
    ok, msg = emailer.send("stranger@example.com", "Subj", "<p>hi</p>")
    assert ok is False
    assert "opt-in" in msg.lower()


def test_send_require_verified_rejects_unverified_contact():
    _configure_smtp()
    _make_contact(email="unverified@example.com", verified=False)
    ok, msg = emailer.send("unverified@example.com", "Subj", "<p>hi</p>", require_verified=True)
    assert ok is False
    assert "confirm" in msg.lower()


def test_send_require_verified_rejects_unsubscribed_contact():
    _configure_smtp()
    _make_contact(email="gone@example.com", verified=True, unsubscribed=True)
    ok, msg = emailer.send("gone@example.com", "Subj", "<p>hi</p>", require_verified=True)
    assert ok is False
    assert "unsubscribed" in msg.lower()


def test_send_success_records_sent_message(sent):
    _configure_smtp()
    c = _make_contact(email="ok@example.com", verified=True)
    ok, msg = emailer.send(c.email, "Hello", "<p>hi</p>", base_url="https://reola.dev")
    assert ok is True
    assert len(sent) == 1
    assert sent[0]["unsubscribe_url"] == f"https://reola.dev/email/unsubscribe/{c.unsubscribe_token}"
    logged = db.EmailMessage.get(db.EmailMessage.to_email == "ok@example.com")
    assert logged.status == "sent"


def test_send_failure_records_failed_message(monkeypatch):
    _configure_smtp()
    c = _make_contact(email="fails@example.com", verified=True)

    def boom(*a, **k):
        raise RuntimeError("smtp exploded")

    monkeypatch.setattr(emailer, "_smtp_send", boom)
    ok, msg = emailer.send(c.email, "Hello", "<p>hi</p>")
    assert ok is False
    assert "smtp exploded" in msg
    logged = db.EmailMessage.get(db.EmailMessage.to_email == "fails@example.com")
    assert logged.status == "failed"


def test_send_rate_limited(monkeypatch):
    _configure_smtp()
    c = _make_contact(email="ratelimited@example.com", verified=True)
    monkeypatch.setattr(ratelimit, "allow", lambda *a, **k: False)
    ok, msg = emailer.send(c.email, "Hello", "<p>hi</p>")
    assert ok is False
    assert "rate limit" in msg.lower()


def test_send_no_unsubscribe_link_without_base_url(sent):
    _configure_smtp()
    c = _make_contact(email="nolink@example.com", verified=True)
    emailer.send(c.email, "Hello", "<p>hi</p>")
    assert sent[0]["unsubscribe_url"] == ""


# ── emailer.py: subscribe() — the public opt-in entry point ─────────────────

def test_subscribe_rejects_invalid_email():
    ok, msg = emailer.subscribe("not-an-email", "Name", "1.2.3.4", "https://reola.dev")
    assert ok is False


def test_subscribe_creates_contact_with_consent_recorded(sent):
    _configure_smtp()
    ok, msg = emailer.subscribe("newbie@example.com", "Newbie", "9.9.9.9", "https://reola.dev")
    assert ok is True
    c = db.EmailContact.get(db.EmailContact.email == "newbie@example.com")
    assert c.consent_given is True
    assert c.consent_ip == "9.9.9.9"
    assert c.consent_at is not None
    assert c.verified is False
    assert len(sent) == 1  # verification e-mail sent


def test_subscribe_soft_message_when_smtp_not_configured():
    # No EmailSettings row at all — send() can't reach SMTP, but the
    # consent itself must still be durably recorded.
    ok, msg = emailer.subscribe("softpath@example.com", "", "1.1.1.1", "https://reola.dev")
    assert ok is True
    c = db.EmailContact.get(db.EmailContact.email == "softpath@example.com")
    assert c.consent_given is True


def test_subscribe_already_verified_short_circuits(sent):
    _configure_smtp()
    _make_contact(email="already@example.com", verified=True)
    ok, msg = emailer.subscribe("already@example.com", "", "1.1.1.1", "https://reola.dev")
    assert ok is True
    assert "already" in msg.lower()
    assert len(sent) == 0


def test_subscribe_resubscribe_clears_unsubscribed_flag(sent):
    _configure_smtp()
    _make_contact(email="back@example.com", verified=False, unsubscribed=True)
    emailer.subscribe("back@example.com", "", "1.1.1.1", "https://reola.dev")
    c = db.EmailContact.get(db.EmailContact.email == "back@example.com")
    assert c.unsubscribed is False


# ── emailer.py: send_test() bypasses the whitelist for the operator only ────

def test_send_test_requires_configuration():
    ok, msg = emailer.send_test()
    assert ok is False


def test_send_test_sends_to_from_address(sent):
    _configure_smtp(from_address="owner@example.com")
    ok, msg = emailer.send_test()
    assert ok is True
    assert sent[0]["to"] == "owner@example.com"


# ── permission gating ─────────────────────────────────────────────────────────

def test_manage_email_marketing_denied_without_permission():
    agent = db.Agent.create(username="email_perm_none", password_hash="x", role="agent", permissions="[]")
    dep = require_permission("manage_email_marketing")
    with pytest.raises(HTTPException) as exc:
        dep(agent=agent)
    assert exc.value.status_code == 403


def test_manage_email_marketing_allowed_for_admin_role():
    agent = db.Agent.create(username="email_perm_admin", password_hash="x", role="admin")
    dep = require_permission("manage_email_marketing")
    assert dep(agent=agent) is agent


# ── admin routes: settings ───────────────────────────────────────────────────

def _admin():
    return db.Agent.create(username=f"email_admin_{db.Agent.select().count()}", password_hash="x", role="admin")


def test_get_settings_defaults_when_unconfigured():
    admin = _admin()
    s = email_routes.get_email_settings(admin=admin)
    assert s["configured"] is False
    assert s["password_set"] is False
    assert s["enabled"] is False


def test_update_settings_stores_and_hides_password():
    admin = _admin()
    req = EmailSettingsUpdate(
        enabled=True, smtp_host="smtp.example.com", smtp_port=587,
        smtp_username="mailer", smtp_password="s3cret",
        from_address="noreply@example.com", from_name="Brand",
    )
    result = email_routes.update_email_settings(req, admin=admin)
    assert result["configured"] is True
    assert result["password_set"] is True
    assert "smtp_password" not in result
    assert "s3cret" not in str(result)


def test_update_settings_rejects_invalid_from_address():
    admin = _admin()
    req = EmailSettingsUpdate(from_address="not-an-email")
    with pytest.raises(HTTPException) as exc:
        email_routes.update_email_settings(req, admin=admin)
    assert exc.value.status_code == 400


def test_update_settings_blank_password_leaves_stored_password_untouched():
    admin = _admin()
    email_routes.update_email_settings(
        EmailSettingsUpdate(smtp_host="smtp.example.com", smtp_password="original-secret"),
        admin=admin,
    )
    email_routes.update_email_settings(
        EmailSettingsUpdate(smtp_host="smtp2.example.com"),  # no password field
        admin=admin,
    )
    s = db.EmailSettings.get(db.EmailSettings.id == 1)
    assert s.smtp_password == "original-secret"
    assert s.smtp_host == "smtp2.example.com"


def test_update_settings_page_content_and_links():
    admin = _admin()
    req = EmailSettingsUpdate(
        page_title="Join us", page_body="Get updates", page_footer="Bye",
        page_links=[{"label": "Privacy", "url": "https://example.com/privacy"}, {"url": ""}],
        consent_label="I agree",
    )
    result = email_routes.update_email_settings(req, admin=admin)
    assert result["page_title"] == "Join us"
    assert result["page_links"] == [{"label": "Privacy", "url": "https://example.com/privacy"}]


def test_send_email_test_requires_configuration():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        email_routes.send_email_test(admin=admin)
    assert exc.value.status_code == 400


def test_send_email_test_success(sent):
    admin = _admin()
    _configure_smtp(from_address="owner@example.com")
    result = email_routes.send_email_test(admin=admin)
    assert result["ok"] is True


# ── admin routes: contacts ────────────────────────────────────────────────────

def test_list_contacts_filters_by_verified_and_query():
    _make_contact(email="verified@example.com", verified=True)
    _make_contact(email="pending@example.com", verified=False)
    admin = _admin()

    all_contacts = email_routes.list_email_contacts(verified=None, q=None, admin=admin)
    assert len(all_contacts) == 2

    only_verified = email_routes.list_email_contacts(verified=True, q=None, admin=admin)
    assert [c["email"] for c in only_verified] == ["verified@example.com"]

    by_query = email_routes.list_email_contacts(verified=None, q="pending", admin=admin)
    assert [c["email"] for c in by_query] == ["pending@example.com"]


def test_export_contacts_csv():
    _make_contact(email="csv@example.com", verified=True)
    admin = _admin()
    resp = email_routes.export_email_contacts_csv(verified=None, q=None, admin=admin)
    assert resp.headers["content-disposition"].startswith("attachment;")
    assert resp.media_type == "text/csv"


def test_send_contact_verification(sent):
    _configure_smtp()
    c = _make_contact(email="verifyme@example.com", verified=False)
    admin = _admin()
    result = email_routes.send_contact_verification(c.id, _fake_request(), admin=admin)
    assert result["ok"] is True
    assert len(sent) == 1


def test_send_contact_verification_404():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        email_routes.send_contact_verification(999999, _fake_request(), admin=admin)
    assert exc.value.status_code == 404


def test_delete_contact():
    c = _make_contact(email="todelete@example.com")
    admin = _admin()
    result = email_routes.delete_email_contact(c.id, admin=admin)
    assert result["ok"] is True
    assert db.EmailContact.get_or_none(db.EmailContact.id == c.id) is None
    audit = db.AuditLog.select().order_by(db.AuditLog.id.desc()).first()
    assert audit.action == "email_contact_delete"


def test_delete_contact_404():
    admin = _admin()
    with pytest.raises(HTTPException) as exc:
        email_routes.delete_email_contact(999999, admin=admin)
    assert exc.value.status_code == 404


# ── admin routes: broadcast — enqueues a job; the worker drains it ───────────
#
# send_broadcast() no longer sends anything itself: it just creates an
# EmailBroadcastJob + one EmailQueueItem per recipient and returns
# immediately. background_tasks._run_email_broadcast_batch() is the
# synchronous half of _email_broadcast_worker_loop (the part with no
# asyncio.sleep/lock in it) — calling it directly here drives the queue
# without needing a running event loop or a Redis lock in tests.

def test_send_broadcast_rejects_invalid_category(sent):
    _configure_smtp()
    c = _make_contact(email="cat@example.com", verified=True)
    admin = _admin()
    req = EmailSendRequest(contact_ids=[c.id], category="not-a-real-category", subject="Hi", body_text="Body")
    with pytest.raises(HTTPException) as exc:
        email_routes.send_broadcast(req, admin=admin)
    assert exc.value.status_code == 400


def test_send_broadcast_rejects_empty_subject():
    admin = _admin()
    req = EmailSendRequest(contact_ids=[1], category="advertisement", subject="   ", body_text="Body")
    with pytest.raises(HTTPException) as exc:
        email_routes.send_broadcast(req, admin=admin)
    assert exc.value.status_code == 400


def test_send_broadcast_rejects_no_recipients():
    admin = _admin()
    req = EmailSendRequest(contact_ids=[], category="advertisement", subject="Hi", body_text="Body")
    with pytest.raises(HTTPException) as exc:
        email_routes.send_broadcast(req, admin=admin)
    assert exc.value.status_code == 400


def test_send_broadcast_requires_configuration():
    admin = _admin()
    req = EmailSendRequest(contact_ids=[1], category="advertisement", subject="Hi", body_text="Body")
    with pytest.raises(HTTPException) as exc:
        email_routes.send_broadcast(req, admin=admin)
    assert exc.value.status_code == 400


def test_send_broadcast_enqueues_a_job_and_items():
    _configure_smtp()
    c = _make_contact(email="q1@example.com", verified=True)
    admin = _admin()
    req = EmailSendRequest(contact_ids=[c.id], category="advertisement", subject="Hi", body_text="Body")
    result = email_routes.send_broadcast(req, admin=admin)
    assert result["total"] == 1
    job = db.EmailBroadcastJob.get_by_id(result["job_id"])
    assert job.status == "running"
    assert job.total == 1 and job.sent == 0 and job.failed == 0
    items = list(db.EmailQueueItem.select().where(db.EmailQueueItem.job == job.id))
    assert len(items) == 1
    assert items[0].contact_id == c.id
    assert items[0].status == "pending"


def test_send_broadcast_caps_recipients_at_500():
    _configure_smtp()
    admin = _admin()
    req = EmailSendRequest(
        contact_ids=list(range(1, 600)), category="advertisement", subject="Hi", body_text="Body",
    )
    result = email_routes.send_broadcast(req, admin=admin)
    # Only the first 500 are ever enqueued -- total reflects what was
    # actually queued, not the raw request size.
    assert result["total"] == 500
    job = db.EmailBroadcastJob.get_by_id(result["job_id"])
    assert job.total == 500
    assert db.EmailQueueItem.select().where(db.EmailQueueItem.job == job.id).count() == 500


def test_worker_only_reaches_verified_opted_in_contacts(sent):
    _configure_smtp()
    verified = _make_contact(email="verified-bc@example.com", verified=True)
    unverified = _make_contact(email="unverified-bc@example.com", verified=False)
    admin = _admin()
    req = EmailSendRequest(
        contact_ids=[verified.id, unverified.id, 999999],
        category="advertisement", subject="Big Sale", body_text="Hello\nWorld",
    )
    result = email_routes.send_broadcast(req, admin=admin)
    background_tasks._run_email_broadcast_batch()

    job = db.EmailBroadcastJob.get_by_id(result["job_id"])
    assert job.sent == 1
    assert job.failed == 2
    assert job.status == "done"
    assert len(sent) == 1
    assert sent[0]["to"] == "verified-bc@example.com"

    items = {i.contact_id: i for i in db.EmailQueueItem.select().where(db.EmailQueueItem.job == job.id)}
    assert items[verified.id].status == "sent"
    assert items[unverified.id].status == "failed"
    assert items[999999].status == "failed"
    assert items[999999].error == "Contact no longer exists"


def test_worker_leaves_rate_limited_item_pending_for_retry(sent):
    _configure_smtp()
    c = _make_contact(email="ratelimited@example.com", verified=True)
    admin = _admin()
    # Exhaust the per-recipient rate limit before enqueueing, so the
    # worker's very first send attempt hits it.
    for _ in range(emailer._PER_RECIPIENT_MAX):
        ratelimit.allow(f"email-recipient:{c.email}", emailer._PER_RECIPIENT_MAX, emailer._PER_RECIPIENT_WINDOW)
    req = EmailSendRequest(contact_ids=[c.id], category="advertisement", subject="Hi", body_text="Body")
    result = email_routes.send_broadcast(req, admin=admin)
    background_tasks._run_email_broadcast_batch()

    job = db.EmailBroadcastJob.get_by_id(result["job_id"])
    # Not counted as a failure and the job is not "done" -- it's still
    # sitting in the queue to be retried on a later tick.
    assert job.sent == 0
    assert job.failed == 0
    assert job.status == "running"
    assert len(sent) == 0
    item = db.EmailQueueItem.get(db.EmailQueueItem.job == job.id)
    assert item.status == "pending"


def test_broadcast_jobs_admin_endpoints():
    _configure_smtp()
    c = _make_contact(email="joblist@example.com", verified=True)
    admin = _admin()
    req = EmailSendRequest(contact_ids=[c.id], category="advertisement", subject="Hi", body_text="Body")
    result = email_routes.send_broadcast(req, admin=admin)

    jobs = email_routes.list_broadcast_jobs(admin=admin)
    assert any(j["id"] == result["job_id"] for j in jobs)

    detail = email_routes.get_broadcast_job(result["job_id"], admin=admin)
    assert detail["total"] == 1
    assert detail["status"] == "running"

    with pytest.raises(HTTPException) as exc:
        email_routes.get_broadcast_job(999999, admin=admin)
    assert exc.value.status_code == 404


# ── admin routes: log ──────────────────────────────────────────────────────────

def test_list_email_log(sent):
    _configure_smtp()
    c = _make_contact(email="logme@example.com", verified=True)
    emailer.send(c.email, "Subj", "<p>hi</p>")
    admin = _admin()
    log = email_routes.list_email_log(kind=None, status=None, limit=100, admin=admin)
    assert log["total"] == 1
    assert log["items"][0]["to_email"] == "logme@example.com"


def test_list_categories():
    admin = _admin()
    result = email_routes.list_email_categories(admin=admin)
    assert "advertisement" in result["categories"]


# ── personalization ({user} / @user) ─────────────────────────────────────────

def test_personalize_replaces_curly_and_at_tokens():
    assert emailer.personalize("Hi {user}!", "Ada") == "Hi Ada!"
    assert emailer.personalize("Hi @user!", "Ada") == "Hi Ada!"
    # Case-insensitive on the token.
    assert emailer.personalize("Hi {USER}", "Ada") == "Hi Ada"


def test_personalize_falls_back_when_no_name():
    assert emailer.personalize("Hi {user},", "") == "Hi there,"
    assert emailer.personalize("Hi {user},", "   ") == "Hi there,"


def test_personalize_leaves_email_like_fragments_untouched():
    # @user inside an address/handle must not be treated as a placeholder.
    assert emailer.personalize("mail foo@user.com now", "Ada") == "mail foo@user.com now"
    assert emailer.personalize("ping @username", "Ada") == "ping @username"


def test_broadcast_personalizes_each_recipient(sent):
    _configure_smtp()
    a = _make_contact(email="ada@example.com", verified=True)
    b = _make_contact(email="grace@example.com", verified=True)
    db.EmailContact.update(name="Ada").where(db.EmailContact.id == a.id).execute()
    db.EmailContact.update(name="Grace").where(db.EmailContact.id == b.id).execute()
    admin = _admin()
    req = EmailSendRequest(
        contact_ids=[a.id, b.id], category="advertisement",
        subject="Hello {user}", body_text="Dear {user},\nWelcome!",
    )
    result = email_routes.send_broadcast(req, admin=admin)
    background_tasks._run_email_broadcast_batch()
    job = db.EmailBroadcastJob.get_by_id(result["job_id"])
    assert job.sent == 2
    by_to = {m["to"]: m for m in sent}
    assert "Dear Ada," in by_to["ada@example.com"]["text"]
    assert "Dear Ada," in by_to["ada@example.com"]["html"]
    assert by_to["ada@example.com"]["subject"] == "Hello Ada"
    assert "Dear Grace," in by_to["grace@example.com"]["text"]
    assert by_to["grace@example.com"]["subject"] == "Hello Grace"


def test_broadcast_personalization_escapes_injected_name(sent):
    _configure_smtp()
    c = _make_contact(email="xss@example.com", verified=True)
    db.EmailContact.update(name="<b>x</b>").where(db.EmailContact.id == c.id).execute()
    admin = _admin()
    req = EmailSendRequest(
        contact_ids=[c.id], category="advertisement",
        subject="Hi", body_text="Hello {user}",
    )
    email_routes.send_broadcast(req, admin=admin)
    background_tasks._run_email_broadcast_batch()
    # The raw tag must be escaped in the HTML body, never injected as markup.
    assert "<b>x</b>" not in sent[0]["html"]
    assert "&lt;b&gt;x&lt;/b&gt;" in sent[0]["html"]


# ── preview / test send to an entered address ─────────────────────────────────

def test_preview_test_sends_to_entered_address_with_sample_name(sent):
    _configure_smtp()
    admin = _admin()
    req = EmailTestSendRequest(
        to_email="reviewer@example.com", subject="Preview {user}",
        body_text="Hi {user}, look at this", sample_name="Reviewer",
    )
    result = email_routes.send_campaign_preview_test(req, admin=admin)
    assert result["ok"] is True
    assert len(sent) == 1
    assert sent[0]["to"] == "reviewer@example.com"
    assert sent[0]["subject"] == "[TEST] Preview Reviewer"
    assert "Hi Reviewer, look at this" in sent[0]["text"]


def test_preview_test_bypasses_optin_whitelist(sent):
    # The address is NOT a contact — a normal broadcast would refuse it, but
    # the explicit admin-triggered preview is allowed to reach it.
    _configure_smtp()
    admin = _admin()
    req = EmailTestSendRequest(
        to_email="not-a-contact@example.com", subject="S", body_text="B",
    )
    result = email_routes.send_campaign_preview_test(req, admin=admin)
    assert result["ok"] is True
    assert sent[0]["to"] == "not-a-contact@example.com"


def test_preview_test_dedupe_is_keyed_on_raw_content_not_personalized_subject(sent):
    # Varying sample_name changes the rendered subject ("Hi Alice" vs "Hi
    # Bob"), but the underlying message content is identical — the dedupe
    # window must catch that, otherwise an admin could repeat the same send
    # to the same address indefinitely just by changing the sample name.
    _configure_smtp()
    admin = _admin()
    req1 = EmailTestSendRequest(
        to_email="dup@example.com", subject="Hi {user}", body_text="Same body", sample_name="Alice",
    )
    result1 = email_routes.send_campaign_preview_test(req1, admin=admin)
    assert result1["ok"] is True
    assert len(sent) == 1

    req2 = EmailTestSendRequest(
        to_email="dup@example.com", subject="Hi {user}", body_text="Same body", sample_name="Bob",
    )
    with pytest.raises(HTTPException) as exc:
        email_routes.send_campaign_preview_test(req2, admin=admin)
    assert exc.value.status_code == 400
    assert len(sent) == 1


def test_preview_test_requires_configuration():
    admin = _admin()
    req = EmailTestSendRequest(to_email="x@example.com", subject="S", body_text="B")
    with pytest.raises(HTTPException) as exc:
        email_routes.send_campaign_preview_test(req, admin=admin)
    assert exc.value.status_code == 400


def test_preview_test_rejects_invalid_address(sent):
    _configure_smtp()
    admin = _admin()
    req = EmailTestSendRequest(to_email="not-an-email", subject="S", body_text="B")
    with pytest.raises(HTTPException) as exc:
        email_routes.send_campaign_preview_test(req, admin=admin)
    assert exc.value.status_code == 400
    assert len(sent) == 0


# ── public routes (no auth) ───────────────────────────────────────────────────

def test_mail_page_404_when_disabled(client):
    r = client.get("/mail")
    assert r.status_code == 404


def test_mail_page_renders_admin_content_when_enabled(client):
    _configure_smtp(page_title="Join Us", page_body="Get the news", consent_label="I consent yes")
    r = client.get("/mail")
    assert r.status_code == 200
    assert "Join Us" in r.text
    assert "Get the news" in r.text
    assert "I consent yes" in r.text


def test_mail_page_escapes_admin_content(client):
    _configure_smtp(page_title="<script>alert(1)</script>")
    r = client.get("/mail")
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;" in r.text


def test_subscribe_requires_consent(client):
    _configure_smtp()
    r = client.post("/api/email/subscribe", json={"email": "a@example.com", "consent": False})
    assert r.status_code == 400


def test_subscribe_404_when_feature_disabled(client):
    r = client.post("/api/email/subscribe", json={"email": "a@example.com", "consent": True})
    assert r.status_code == 404


def test_subscribe_success_creates_contact(client, sent):
    _configure_smtp()
    r = client.post("/api/email/subscribe", json={"email": "visitor@example.com", "name": "Vi", "consent": True})
    assert r.status_code == 200
    c = db.EmailContact.get(db.EmailContact.email == "visitor@example.com")
    assert c.consent_given is True
    assert c.consent_ip  # something was recorded


def test_subscribe_rate_limited(client, monkeypatch):
    _configure_smtp()
    monkeypatch.setattr(ratelimit, "allow", lambda *a, **k: False)
    r = client.post("/api/email/subscribe", json={"email": "limited@example.com", "consent": True})
    assert r.status_code == 429


def test_verify_link_marks_contact_verified(client):
    _configure_smtp()
    c = _make_contact(email="willverify@example.com", verified=False)
    r = client.get(f"/email/verify/{c.verify_token}")
    assert r.status_code == 200
    refreshed = db.EmailContact.get(db.EmailContact.id == c.id)
    assert refreshed.verified is True
    assert refreshed.verified_at is not None


def test_verify_link_404_for_unknown_token(client):
    r = client.get("/email/verify/not-a-real-token-at-all")
    assert r.status_code == 404


def test_verify_link_404_for_short_token(client):
    r = client.get("/email/verify/short")
    assert r.status_code == 404


def test_unsubscribe_link_marks_contact_unsubscribed_get(client):
    _configure_smtp()
    c = _make_contact(email="willunsub@example.com", verified=True)
    r = client.get(f"/email/unsubscribe/{c.unsubscribe_token}")
    assert r.status_code == 200
    refreshed = db.EmailContact.get(db.EmailContact.id == c.id)
    assert refreshed.unsubscribed is True


def test_unsubscribe_one_click_post(client):
    """RFC 8058: mailbox providers POST directly to the List-Unsubscribe URL
    with no human in the loop and expect a bare success — no redirect/HTML."""
    _configure_smtp()
    c = _make_contact(email="oneclick@example.com", verified=True)
    r = client.post(f"/email/unsubscribe/{c.unsubscribe_token}")
    assert r.status_code == 200
    refreshed = db.EmailContact.get(db.EmailContact.id == c.id)
    assert refreshed.unsubscribed is True


def test_unsubscribe_link_404_for_unknown_token(client):
    r = client.get("/email/unsubscribe/not-a-real-token-at-all")
    assert r.status_code == 404


def test_list_unsubscribe_header_present_when_contact_known(sent):
    _configure_smtp()
    c = _make_contact(email="headers@example.com", verified=True)
    emailer.send(c.email, "Subj", "<p>hi</p>", base_url="https://reola.dev")
    assert sent[0]["unsubscribe_url"].endswith(c.unsubscribe_token)


# ── config_base_url() — the no-Request base URL the broadcast worker uses ───

def test_config_base_url_uses_site_domain(monkeypatch):
    from server.config import config
    monkeypatch.setattr(config.site, "domain", "reola.dev")
    assert emailer.config_base_url() == "https://reola.dev"


def test_config_base_url_empty_when_nothing_configured(monkeypatch):
    from server.config import config
    monkeypatch.setattr(config.site, "domain", "")
    assert emailer.config_base_url() == ""


# ── is_retryable_send_failure() — retry-vs-give-up classifier ───────────────

def test_is_retryable_send_failure_true_for_rate_limit_messages():
    assert emailer.is_retryable_send_failure("Rate limit: already sent 5 messages to this address in the last hour.")
    assert emailer.is_retryable_send_failure("Global send rate limit reached — try again shortly.")
    assert emailer.is_retryable_send_failure("An identical message was just sent — skipped to avoid a duplicate.")


def test_is_retryable_send_failure_false_for_permanent_reasons():
    assert not emailer.is_retryable_send_failure("This address isn't on our opt-in list — you can only e-mail subscribed contacts.")
    assert not emailer.is_retryable_send_failure("This contact hasn't confirmed their address yet — send them a verification link first.")
    assert not emailer.is_retryable_send_failure("Send failed: [Errno 111] Connection refused")
    assert not emailer.is_retryable_send_failure("")
