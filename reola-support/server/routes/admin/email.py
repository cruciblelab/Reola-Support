"""Admin endpoints for the public e-mail marketing/opt-in feature: SMTP
settings, the editable /mail signup page content, the opted-in contact
list, sending campaigns, and the send log.

See server/emailer.py for the rules this all rides on: the contact list is
opt-in only (a visitor signs up at /mail — nothing else ever feeds an
address in), a broadcast additionally requires double opt-in confirmation,
and everything is rate-limited, deduped and logged.
"""
from __future__ import annotations
import csv
import io
import json
from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from typing import Optional

from ...database import Agent, EmailSettings, EmailContact, EmailMessage, EmailBroadcastJob, EmailQueueItem
from ...auth import require_permission
from ... import emailer
from ._base import router, _audit, _csv_safe
from ._schemas import EmailSettingsUpdate, EmailSendRequest, EmailTestSendRequest


def _admin_origin(request: Request) -> str:
    """This instance's own public base URL, for the verify/unsubscribe links
    inside outbound mail — same precedence as routes/email_public.py's
    _origin(), duplicated here rather than shared since each is a few lines
    tied to its own router."""
    from ...config import config
    if config.site.domain:
        scheme = "https" if request.url.scheme == "https" else "http"
        return f"{scheme}://{config.site.domain}"
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


def _email_settings_dict(s: Optional[EmailSettings]) -> dict:
    if not s:
        return {
            "enabled": False, "configured": False,
            "smtp_host": "", "smtp_port": 587, "smtp_username": "", "password_set": False,
            "use_tls": True, "use_ssl": False, "from_address": "", "from_name": "",
            "page_title": "Stay in the loop",
            "page_body": "Sign up to hear about news and updates from us.",
            "page_footer": "", "page_links": [],
            "consent_label": "I agree to receive marketing e-mail and can unsubscribe at any time.",
        }
    try:
        links = json.loads(s.page_links_json or "[]")
        if not isinstance(links, list):
            links = []
    except Exception:
        links = []
    return {
        "enabled": s.enabled,
        "configured": emailer.is_configured(),
        "smtp_host": s.smtp_host,
        "smtp_port": s.smtp_port,
        "smtp_username": s.smtp_username,
        "password_set": bool(s.smtp_password),  # never the password itself
        "use_tls": s.use_tls,
        "use_ssl": s.use_ssl,
        "from_address": s.from_address,
        "from_name": s.from_name,
        "page_title": s.page_title,
        "page_body": s.page_body,
        "page_footer": s.page_footer,
        "page_links": links,
        "consent_label": s.consent_label,
        "updated_at": s.updated_at.isoformat(),
    }


# ── SMTP + signup-page settings ──────────────────────────────────────────────

@router.get("/email/settings")
def get_email_settings(admin: Agent = Depends(require_permission("manage_email_marketing"))):
    return _email_settings_dict(emailer.get_settings())


@router.put("/email/settings")
def update_email_settings(req: EmailSettingsUpdate, admin: Agent = Depends(require_permission("manage_email_marketing"))):
    if req.from_address is not None and req.from_address and not emailer.valid_email(req.from_address):
        raise HTTPException(400, "from_address isn't a valid e-mail address")

    from ...clock import utcnow
    s = EmailSettings.get_or_none(EmailSettings.id == 1)
    fields = {}
    if req.enabled is not None:
        fields["enabled"] = req.enabled
    if req.smtp_host is not None:
        fields["smtp_host"] = req.smtp_host.strip()
    if req.smtp_port is not None:
        fields["smtp_port"] = req.smtp_port
    if req.smtp_username is not None:
        fields["smtp_username"] = req.smtp_username.strip()
    if req.smtp_password:  # write-only: blank/omitted leaves the stored password untouched
        fields["smtp_password"] = req.smtp_password
    if req.use_tls is not None:
        fields["use_tls"] = req.use_tls
    if req.use_ssl is not None:
        fields["use_ssl"] = req.use_ssl
    if req.from_address is not None:
        fields["from_address"] = req.from_address.strip()
    if req.from_name is not None:
        fields["from_name"] = req.from_name.strip()
    if req.page_title is not None:
        fields["page_title"] = req.page_title.strip()
    if req.page_body is not None:
        fields["page_body"] = req.page_body
    if req.page_footer is not None:
        fields["page_footer"] = req.page_footer
    if req.page_links is not None:
        clean = [{"label": str(l.get("label", "")).strip(), "url": str(l.get("url", "")).strip()}
                 for l in req.page_links if isinstance(l, dict) and str(l.get("url", "")).strip()]
        fields["page_links_json"] = json.dumps(clean, ensure_ascii=False)
    if req.consent_label is not None:
        fields["consent_label"] = req.consent_label.strip()
    fields["updated_at"] = utcnow()

    if s:
        EmailSettings.update(**fields).where(EmailSettings.id == 1).execute()
    else:
        EmailSettings.create(id=1, **fields)
    _audit(admin.display_name or admin.username, "email_settings_update", "email", None, "")
    return _email_settings_dict(emailer.get_settings())


@router.post("/email/test")
def send_email_test(admin: Agent = Depends(require_permission("manage_email_marketing"))):
    ok, msg = emailer.send_test(sent_by=admin.username)
    _audit(admin.display_name or admin.username, "email_test", "email", None,
            f"{'ok' if ok else 'failed: ' + msg}")
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


@router.post("/email/send-test")
def send_campaign_preview_test(req: EmailTestSendRequest, admin: Agent = Depends(require_permission("manage_email_marketing"))):
    """Send one rendered preview of a composed campaign to an admin-chosen
    address (placeholders resolved against sample_name) so they can confirm
    it looks right before broadcasting. Bypasses the opt-in whitelist by
    design — the admin typed the address — but is rate-limited and logged the
    same as any other send (see emailer.send_preview_test)."""
    subject = req.subject.strip()
    if not subject:
        raise HTTPException(400, "A subject is required")
    if not emailer.is_configured():
        raise HTTPException(400, "E-mail isn't configured yet — set up SMTP first")
    ok, msg = emailer.send_preview_test(
        req.to_email, subject, req.body_text,
        sample_name=req.sample_name, sent_by=admin.username,
    )
    _audit(admin.display_name or admin.username, "email_test_send", "email", None,
            f"preview to {req.to_email.strip()} — {'ok' if ok else 'failed: ' + msg}")
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


# ── Contacts (opt-in whitelist) ──────────────────────────────────────────────

def _contact_dict(c: EmailContact) -> dict:
    return {
        "id": c.id, "email": c.email, "name": c.name,
        "verified": c.verified, "verified_at": c.verified_at.isoformat() if c.verified_at else None,
        "unsubscribed": c.unsubscribed,
        "consent_given": c.consent_given,
        "consent_at": c.consent_at.isoformat() if c.consent_at else None,
        "consent_ip": c.consent_ip,
        "created_at": c.created_at.isoformat(),
    }


def _contact_query(verified: Optional[bool], q: Optional[str]):
    query = EmailContact.select()
    if verified is not None:
        query = query.where(EmailContact.verified == verified)
    if q:
        query = query.where((EmailContact.email.contains(q)) | (EmailContact.name.contains(q)))
    return query.order_by(EmailContact.created_at.desc())


@router.get("/email/contacts")
def list_email_contacts(
    verified: Optional[bool] = None,
    q: Optional[str] = None,
    admin: Agent = Depends(require_permission("manage_email_marketing")),
):
    return [_contact_dict(c) for c in _contact_query(verified, q)]


@router.get("/email/contacts/export.csv")
def export_email_contacts_csv(
    verified: Optional[bool] = None,
    q: Optional[str] = None,
    admin: Agent = Depends(require_permission("manage_email_marketing")),
):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["email", "name", "verified", "unsubscribed", "consent_given", "consent_at", "consent_ip", "created_at"])
    for c in _contact_query(verified, q):
        writer.writerow([
            _csv_safe(c.email), _csv_safe(c.name), c.verified, c.unsubscribed,
            c.consent_given, c.consent_at.isoformat() if c.consent_at else "",
            _csv_safe(c.consent_ip), c.created_at.isoformat(),
        ])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=email-contacts.csv"},
    )


@router.post("/email/contacts/{contact_id}/send-verification")
def send_contact_verification(contact_id: int, request: Request, admin: Agent = Depends(require_permission("manage_email_marketing"))):
    c = EmailContact.get_or_none(EmailContact.id == contact_id)
    if not c:
        raise HTTPException(404, "Contact not found")
    ok, msg = emailer.send_verification(c, _admin_origin(request), sent_by=admin.username)
    _audit(admin.display_name or admin.username, "email_verify_send", "email_contact", c.id,
            f"{c.email} — {'ok' if ok else 'failed: ' + msg}")
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


@router.delete("/email/contacts/{contact_id}")
def delete_email_contact(contact_id: int, admin: Agent = Depends(require_permission("manage_email_marketing"))):
    c = EmailContact.get_or_none(EmailContact.id == contact_id)
    if not c:
        raise HTTPException(404, "Contact not found")
    email = c.email
    EmailContact.delete().where(EmailContact.id == contact_id).execute()
    _audit(admin.display_name or admin.username, "email_contact_delete", "email_contact", contact_id, email)
    return {"ok": True}


# ── Sending ───────────────────────────────────────────────────────────────────

@router.post("/email/send")
def send_broadcast(req: EmailSendRequest, admin: Agent = Depends(require_permission("manage_email_marketing"))):
    """Enqueues a campaign rather than sending it in-request:
    background_tasks._email_broadcast_worker_loop is the one that actually
    calls emailer.send() per recipient, a few at a time, on its own tick — a
    large recipient list no longer ties up this HTTP request/thread the way
    a synchronous send-everything-now loop would (each recipient is its own
    SMTP round-trip). See EmailBroadcastJob/EmailQueueItem docstrings. The
    worker has no Request object of its own, so it builds the unsubscribe
    base URL from config directly rather than from a per-request Host
    header — see _email_broadcast_worker_loop."""
    subject = req.subject.strip()
    if not subject:
        raise HTTPException(400, "A subject is required")
    if req.category not in emailer.EMAIL_CATEGORIES:
        raise HTTPException(400, f"category must be one of: {', '.join(emailer.EMAIL_CATEGORIES)}")
    if not req.contact_ids:
        raise HTTPException(400, "Pick at least one recipient")
    if not emailer.is_configured():
        raise HTTPException(400, "E-mail isn't configured yet — set up SMTP first")

    contact_ids = req.contact_ids[:500]
    job = EmailBroadcastJob.create(
        subject=subject, body_text=req.body_text, category=req.category,
        created_by=admin.username, total=len(contact_ids),
    )
    EmailQueueItem.insert_many(
        [{"job": job.id, "contact_id": cid} for cid in contact_ids]
    ).execute()

    _audit(admin.display_name or admin.username, "email_broadcast", "email", None,
            f"'{subject}' ({req.category}) queued for {len(contact_ids)} recipient(s)")
    return {"job_id": job.id, "total": len(contact_ids)}


def _job_dict(j: EmailBroadcastJob) -> dict:
    return {
        "id": j.id, "subject": j.subject, "category": j.category,
        "created_by": j.created_by, "created_at": j.created_at.isoformat(),
        "total": j.total, "sent": j.sent, "failed": j.failed, "status": j.status,
    }


@router.get("/email/broadcast-jobs")
def list_broadcast_jobs(admin: Agent = Depends(require_permission("manage_email_marketing"))):
    jobs = EmailBroadcastJob.select().order_by(EmailBroadcastJob.created_at.desc()).limit(50)
    return [_job_dict(j) for j in jobs]


@router.get("/email/broadcast-jobs/{job_id}")
def get_broadcast_job(job_id: int, admin: Agent = Depends(require_permission("manage_email_marketing"))):
    job = EmailBroadcastJob.get_or_none(EmailBroadcastJob.id == job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return _job_dict(job)


# ── Send log ──────────────────────────────────────────────────────────────────

def _message_dict(m: EmailMessage) -> dict:
    return {
        "id": m.id, "to_email": m.to_email, "subject": m.subject, "kind": m.kind,
        "category": m.category, "status": m.status, "error": m.error, "sent_by": m.sent_by,
        "created_at": m.created_at.isoformat(),
    }


@router.get("/email/log")
def list_email_log(
    kind: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 100,
    admin: Agent = Depends(require_permission("manage_email_marketing")),
):
    query = EmailMessage.select()
    if kind:
        query = query.where(EmailMessage.kind == kind)
    if status:
        query = query.where(EmailMessage.status == status)
    total = query.count()
    limit = min(max(limit, 1), 500)
    rows = query.order_by(EmailMessage.created_at.desc()).limit(limit)
    return {"total": total, "items": [_message_dict(m) for m in rows]}


@router.get("/email/categories")
def list_email_categories(admin: Agent = Depends(require_permission("manage_email_marketing"))):
    return {"categories": list(emailer.EMAIL_CATEGORIES)}
