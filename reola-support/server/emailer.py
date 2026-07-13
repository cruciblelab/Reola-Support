"""Outbound e-mail for the public marketing/opt-in list: SMTP transport,
rate-limiting + dedupe, the double opt-in / unsubscribe gates, and the
handful of templates this server sends.

Design constraints:

  * The address book (EmailContact) is opt-in only — a visitor signs up at
    GET /mail and the row is created right there, with a consent timestamp
    and IP recorded on it. Nothing else ever feeds an address in, so
    is_known_email() (just "does a contact row exist") is automatically the
    whitelist that keeps an admin from ever broadcasting to an arbitrary
    inbox — there's no source of addresses other than self-registration.

  * A broadcast additionally requires the contact to have confirmed via the
    double-opt-in link (verified) and to not have unsubscribed. The
    verification e-mail itself is exempt from that check — it's how they
    become verified — but still only ever goes to an address that already
    has a contact row (i.e. who submitted the form themselves).

  * Every send carries a one-click List-Unsubscribe header (RFC 8058) once a
    base_url is known — mailbox providers weigh that heavily in spam/inbox-
    placement decisions for bulk mail.

  * Rate limiting and dedupe ride on server/ratelimit.py's sliding window,
    so the caps are correct across multiple workers/instances when Redis is
    configured, the same as every other public-facing limit in this app.

  * Every attempt that reaches the SMTP step is logged to EmailMessage.
    send() never raises into a request path — a mail failure must never
    break a page load or an admin action.
"""
from __future__ import annotations
import html as _html
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage as _MIME
from email.utils import formataddr
from typing import Optional

from .clock import utcnow
from .config import config
from .database import EmailSettings, EmailContact, EmailMessage
from . import ratelimit

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Required campaign categories an admin must pick from when broadcasting —
# keeps every send self-classifying for compliance/audit purposes instead of
# a free-text field nobody fills in consistently.
EMAIL_CATEGORIES = ("advertisement", "product_announcement", "acceptance", "other")


def valid_email(addr: str) -> bool:
    return bool(_EMAIL_RE.match((addr or "").strip()))


# ── Recipient personalization ─────────────────────────────────────────────────
# {user} / @user in a campaign body or subject get replaced with the contact's
# saved name. {user} is unambiguous; @user is matched only as a standalone
# token so a literal handle/address fragment in the copy (e.g. foo@user.com or
# @username) is left untouched. Substitution runs on the RAW text before any
# HTML escaping in the route, so the inserted name is escaped along with the
# rest of the line and can't inject markup.
_DEFAULT_NAME = "there"
_PLACEHOLDER_RE = re.compile(r"\{user\}|(?<![\w.@])@user(?![\w.])", re.IGNORECASE)


def personalize(text: str, name: str) -> str:
    """Replace {user}/@user with `name`, falling back to a neutral greeting
    word when no name is on file so "Hi {user}," never renders "Hi ,". Uses a
    replacement function (not a string) so a name containing backslashes or
    regex group syntax can't be misinterpreted."""
    safe_name = (name or "").strip() or _DEFAULT_NAME
    return _PLACEHOLDER_RE.sub(lambda _m: safe_name, text or "")


def _brand() -> str:
    return config.site.name or "Reola Support"


def config_base_url() -> str:
    """Best-effort base URL for unsubscribe/verify links when there's no
    Request to read a Host header from — the background broadcast worker's
    situation (see background_tasks._email_broadcast_worker_loop). Same
    precedence as the request-based variants (routes/admin/email.py's
    _admin_origin, routes/email_public.py's _origin) minus the Host-header
    fallback, since there's no request here at all. Returns "" if not
    configured — send()/send_verification() already treat a blank base_url
    as "omit the unsubscribe link" rather than erroring."""
    domain = (config.site.domain or "").strip()
    if not domain:
        return ""
    if domain.startswith("http://") or domain.startswith("https://"):
        return domain.rstrip("/")
    return f"https://{domain}"


# ── Settings (singleton row, id=1) ───────────────────────────────────────────

def get_settings() -> Optional[EmailSettings]:
    return EmailSettings.get_or_none(EmailSettings.id == 1)


def is_configured() -> bool:
    s = get_settings()
    return bool(s and s.smtp_host and s.from_address)


def is_enabled() -> bool:
    """The Site Settings master toggle — gates the public signup page and
    the subscribe endpoint. Independent of is_configured(): an admin can
    switch this on to start collecting addresses before SMTP is wired up,
    though nobody actually gets verified (or broadcast to) until it is."""
    s = get_settings()
    return bool(s and s.enabled)


# ── Rate limiting + dedupe ────────────────────────────────────────────────────

_PER_RECIPIENT_MAX = 5
_PER_RECIPIENT_WINDOW = 3600.0   # 1h
_GLOBAL_MAX = 200
_GLOBAL_WINDOW = 3600.0
_DEDUPE_WINDOW = 120.0           # identical (to+subject+kind) suppressed within 2 min


def _rate_ok(to_email: str, subject: str, kind: str) -> tuple[bool, str]:
    """Returns (allowed, reason). Reserves a slot when allowed (each check
    below is itself atomic — see server/ratelimit.py)."""
    if not ratelimit.allow(f"email-recipient:{to_email}", _PER_RECIPIENT_MAX, _PER_RECIPIENT_WINDOW):
        return False, f"Rate limit: already sent {_PER_RECIPIENT_MAX} messages to this address in the last hour."
    if not ratelimit.allow("email-global", _GLOBAL_MAX, _GLOBAL_WINDOW):
        return False, "Global send rate limit reached — try again shortly."
    if not ratelimit.allow(f"email-dedupe:{to_email}\x00{subject}\x00{kind}", 1, _DEDUPE_WINDOW):
        return False, "An identical message was just sent — skipped to avoid a duplicate."
    return True, ""


_RETRYABLE_PREFIXES = ("Rate limit:", "Global send rate limit", "An identical message was just sent")


def is_retryable_send_failure(message: str) -> bool:
    """True for the three _rate_ok() rejection messages above — transient,
    worth trying again on a later tick — as opposed to a permanent rejection
    (not configured, invalid address, not opted in, unverified/unsubscribed,
    or an actual SMTP-level failure) that a retry can't fix on its own.
    Used by background_tasks._email_broadcast_worker_loop to decide whether
    a failed EmailQueueItem goes back to "pending" or is marked "failed"."""
    return (message or "").startswith(_RETRYABLE_PREFIXES)


# ── Whitelist: only addresses that opted in themselves ───────────────────────

def is_known_email(email: str) -> bool:
    e = (email or "").strip()
    if not e:
        return False
    return EmailContact.select().where(EmailContact.email == e).exists()


# ── Low-level SMTP send (monkeypatched in tests) ─────────────────────────────

def _smtp_send(s: EmailSettings, to_email: str, subject: str, html: str, text: str,
                unsubscribe_url: str = "") -> None:
    msg = _MIME()
    msg["Subject"] = subject
    msg["From"] = formataddr((s.from_name or "", s.from_address))
    msg["To"] = to_email
    if unsubscribe_url:
        # One-click unsubscribe (RFC 8058) — Gmail/Yahoo/Outlook weigh these
        # headers heavily for bulk-mail inbox placement, and render their own
        # "Unsubscribe" link from them next to the sender name.
        msg["List-Unsubscribe"] = f"<{unsubscribe_url}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    body_text = text or _strip_html(html)
    body_html = html
    if unsubscribe_url:
        body_text += f"\n\n---\nUnsubscribe: {unsubscribe_url}"
        if body_html:
            body_html += (
                '<p style="font-size:11px;color:#94a3b8;margin-top:20px">'
                f'<a href="{unsubscribe_url}" style="color:#94a3b8">Unsubscribe</a></p>'
            )
    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    if s.use_ssl:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=20) as server:
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as server:
            if s.use_tls:
                server.starttls(context=ssl.create_default_context())
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password)
            server.send_message(msg)


def _strip_html(html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html or "", flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── The one public send entry point ──────────────────────────────────────────

def send(
    to_email: str,
    subject: str,
    html: str,
    *,
    text: str = "",
    kind: str = "broadcast",
    category: str = "",
    sent_by: str = "",
    require_verified: bool = False,
    base_url: str = "",
) -> tuple[bool, str]:
    """Send one message. Returns (ok, message). Never raises.

    Gates, in order: configured → valid address → known address (the
    contact must have opted in itself) → (broadcast only) verified & not
    unsubscribed → rate limit/dedupe → SMTP. Pre-flight rejections are
    returned but not logged as failed sends (they never reached the wire)."""
    to_email = (to_email or "").strip()
    if not is_configured():
        return False, "E-mail isn't configured yet — set up SMTP first."
    if not valid_email(to_email):
        return False, "That isn't a valid e-mail address."
    contact = EmailContact.get_or_none(EmailContact.email == to_email)
    if not contact:
        return False, "This address isn't on our opt-in list — you can only e-mail subscribed contacts."

    if require_verified:
        if not contact.verified:
            return False, "This contact hasn't confirmed their address yet — send them a verification link first."
        if contact.unsubscribed:
            return False, "This contact has unsubscribed."

    ok, reason = _rate_ok(to_email, subject, kind)
    if not ok:
        return False, reason

    unsubscribe_url = f"{base_url.rstrip('/')}/email/unsubscribe/{contact.unsubscribe_token}" if base_url else ""

    s = get_settings()
    try:
        _smtp_send(s, to_email, subject, html, text, unsubscribe_url=unsubscribe_url)
    except Exception as e:  # noqa: BLE001 — best-effort; surface a short reason
        _record(to_email, subject, kind, category, "failed", str(e)[:500], sent_by)
        return False, f"Send failed: {e}"
    _record(to_email, subject, kind, category, "sent", "", sent_by)
    return True, "Sent."


def _record(to_email: str, subject: str, kind: str, category: str, status: str, error: str, sent_by: str) -> None:
    try:
        EmailMessage.create(
            to_email=to_email, subject=subject[:255], kind=kind, category=category,
            status=status, error=error, sent_by=sent_by,
        )
    except Exception:
        pass


# ── Templates ────────────────────────────────────────────────────────────────

def _shell(title: str, body_html: str) -> str:
    brand = _brand()
    return (
        '<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:560px;'
        'margin:0 auto;color:#1e293b">'
        f'<h2 style="color:#4f46e5">{title}</h2>'
        f'{body_html}'
        '<hr style="border:none;border-top:1px solid #e2e8f0;margin:24px 0">'
        f'<p style="font-size:12px;color:#94a3b8">{brand}</p>'
        "</div>"
    )


def send_verification(contact: EmailContact, base_url: str, *, sent_by: str = "") -> tuple[bool, str]:
    """Double opt-in: e-mail a confirm link so a contact can be marked
    verified before any broadcast reaches them. Exempt from require_verified
    (this is how they become verified) but still whitelisted & rate-limited."""
    brand = _brand()
    base = (base_url or "").rstrip("/")
    link = f"{base}/email/verify/{contact.verify_token}"
    body = (
        f"<p>Hi {contact.name or 'there'},</p>"
        f"<p>Please confirm you're happy to receive e-mail from {brand} by clicking below:</p>"
        f'<p><a href="{link}" style="background:#4f46e5;color:#fff;padding:10px 18px;'
        f'border-radius:8px;text-decoration:none;display:inline-block">Confirm my address</a></p>'
        f'<p style="font-size:12px;color:#64748b">Or paste this link: {link}</p>'
        "<p>If you didn't expect this, just ignore it — nothing will be sent.</p>"
    )
    return send(
        contact.email, f"Confirm your e-mail for {brand}", _shell("Confirm your address", body),
        kind="verification", sent_by=sent_by,
    )


def send_chat_verification(to_email: str, name: str, token: str, base_url: str) -> tuple[bool, str]:
    """Confirms a visitor's e-mail for a support conversation (Site Settings
    > require_chat_email_verification). Deliberately separate from
    EmailContact/the marketing opt-in list — this never creates, reads, or
    writes a contact row, so confirming a chat address has zero effect on
    whether that address can ever receive marketing mail, and vice versa.
    Uses the same SMTP transport (EmailSettings) since that's the operator's
    one configured mailbox, not the marketing whitelist itself."""
    to_email = (to_email or "").strip()
    if not is_configured():
        return False, "E-mail isn't configured yet."
    if not valid_email(to_email):
        return False, "That isn't a valid e-mail address."
    ok, reason = _rate_ok(to_email, "chat-email-verify", "chat_verification")
    if not ok:
        return False, reason

    brand = _brand()
    link = f"{(base_url or '').rstrip('/')}/chat/verify-email/{token}"
    body = (
        f"<p>Hi {name or 'there'},</p>"
        f"<p>Please confirm your e-mail address for your support conversation with {brand}:</p>"
        f'<p><a href="{link}" style="background:#4f46e5;color:#fff;padding:10px 18px;'
        f'border-radius:8px;text-decoration:none;display:inline-block">Confirm my address</a></p>'
        f'<p style="font-size:12px;color:#64748b">Or paste this link: {link}</p>'
        "<p>You can keep chatting right away — this doesn't sign you up for anything else.</p>"
    )
    subject = f"Confirm your e-mail — {brand}"
    s = get_settings()
    try:
        _smtp_send(s, to_email, subject, _shell("Confirm your address", body), "")
    except Exception as e:  # noqa: BLE001
        _record(to_email, subject, "chat_verification", "", "failed", str(e)[:500], "")
        return False, f"Send failed: {e}"
    _record(to_email, subject, "chat_verification", "", "sent", "", "")
    return True, "Sent."


def send_test(*, sent_by: str = "") -> tuple[bool, str]:
    """Deliverability check. Sends only to the configured from_address (the
    operator's own mailbox), bypassing the opt-in whitelist deliberately —
    that's safe because it can never reach anyone but the operator — while
    still rate-limited and logged."""
    if not is_configured():
        return False, "E-mail isn't configured yet — set up SMTP first."
    s = get_settings()
    to = s.from_address
    if not ratelimit.allow(f"email-recipient:{to}", _PER_RECIPIENT_MAX, _PER_RECIPIENT_WINDOW):
        return False, "Rate limit reached for this address — try again shortly."
    brand = _brand()
    body = (
        "<p>This is a test message.</p>"
        f"<p>If you're reading it, {brand}'s SMTP settings work.</p>"
    )
    try:
        _smtp_send(s, to, f"{brand} SMTP test", _shell("SMTP test", body), f"{brand} SMTP test")
    except Exception as e:  # noqa: BLE001
        _record(to, "SMTP test", "test", "", "failed", str(e)[:500], sent_by)
        return False, f"Send failed: {e}"
    _record(to, "SMTP test", "test", "", "sent", "", sent_by)
    return True, f"Test message sent to {to}."


def send_preview_test(
    to_email: str, subject: str, body_text: str, *, sample_name: str = "", sent_by: str = ""
) -> tuple[bool, str]:
    """Send one rendered preview of a campaign to an admin-chosen address.

    Lets an admin eyeball the exact message — placeholders resolved against
    `sample_name` — before broadcasting. Bypasses the opt-in whitelist on
    purpose: the admin typed this address explicitly and it's the only place
    the message can reach. Still gated by the same per-recipient + global +
    dedupe limits as every other send, so the 'test' path can't become an
    open relay an admin (or a compromised admin session) abuses to blast
    arbitrary inboxes — the global hourly cap bounds the total, the
    per-recipient cap bounds any one target. Every attempt is logged."""
    to_email = (to_email or "").strip()
    if not is_configured():
        return False, "E-mail isn't configured yet — set up SMTP first."
    if not valid_email(to_email):
        return False, "That isn't a valid e-mail address."

    # Rate/dedupe key is the raw, pre-personalization subject+body so that
    # changing `sample_name` between calls can't be used to dodge the
    # dedupe window — the underlying message content is what's identical.
    ok, reason = _rate_ok(to_email, subject + "\x00" + body_text, "test")
    if not ok:
        return False, reason

    rcpt_subject = personalize(subject, sample_name)
    rcpt_text = personalize(body_text, sample_name)
    rcpt_html = (
        "<p>"
        + "</p><p>".join(_html.escape(line) for line in rcpt_text.splitlines() if line.strip())
        + "</p>"
    )

    s = get_settings()
    try:
        _smtp_send(s, to_email, f"[TEST] {rcpt_subject}", _shell(rcpt_subject, rcpt_html), rcpt_text)
    except Exception as e:  # noqa: BLE001
        _record(to_email, f"[TEST] {rcpt_subject}", "test", "", "failed", str(e)[:500], sent_by)
        return False, f"Send failed: {e}"
    _record(to_email, f"[TEST] {rcpt_subject}", "test", "", "sent", "", sent_by)
    return True, f"Test message sent to {to_email}."


# ── Public opt-in entry point (GET /mail → POST /api/email/subscribe) ───────

def subscribe(email: str, name: str, ip: str, base_url: str) -> tuple[bool, str]:
    """A visitor's own signup. Creates or updates the contact with a fresh
    consent record (timestamp + IP — the compliance-relevant part), then
    sends the double opt-in link. Returns ok=True once the consent is
    durably recorded; a delivery failure for the verification e-mail (e.g.
    SMTP not configured yet) is surfaced as a soft message rather than an
    error, since the visitor did everything right and the consent is what
    must outlast a transient SMTP problem."""
    email = (email or "").strip().lower()
    name = (name or "").strip()[:128]
    if not valid_email(email):
        return False, "That isn't a valid e-mail address."

    now = utcnow()
    contact = EmailContact.get_or_none(EmailContact.email == email)
    if contact:
        EmailContact.update(
            name=name or contact.name,
            consent_given=True, consent_at=now, consent_ip=ip,
            unsubscribed=False,
        ).where(EmailContact.id == contact.id).execute()
        contact = EmailContact.get_by_id(contact.id)
    else:
        contact = EmailContact.create(
            email=email, name=name,
            verify_token=secrets.token_urlsafe(24),
            unsubscribe_token=secrets.token_urlsafe(24),
            consent_given=True, consent_at=now, consent_ip=ip,
        )

    if contact.verified:
        return True, "You're already on the list."

    ok, _msg = send_verification(contact, base_url)
    if ok:
        return True, "Check your inbox to confirm your subscription."
    return True, "Thanks — we've recorded your details."
