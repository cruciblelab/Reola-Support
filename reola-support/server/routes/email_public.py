"""Public e-mail opt-in: the signup page itself and the handful of
token-gated links the resulting e-mails contain.

  GET  /mail                         admin-edited signup page (404 if the
                                      feature is off — see emailer.is_enabled)
  POST /api/email/subscribe          visitor's own opt-in, rate-limited
  GET  /email/verify/{token}         double opt-in confirm link
  GET  /email/unsubscribe/{token}    one-click unsubscribe link

No login on any of these — they're visitor-facing. The unguessable
per-contact token is the verify/unsubscribe links' own authorization. The
signup page is plain escaped HTML (this app has no templating engine) built
from admin-edited EmailSettings content.
"""
from __future__ import annotations
import html
import json
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from typing import Optional

from .. import emailer
from .. import seclog
from .. import ratelimit
from ..clock import utcnow
from ..config import config
from ..database import EmailContact, Conversation

router = APIRouter()


def _origin(request: Request) -> str:
    """This instance's own public base URL, for the links inside outbound
    mail. Prefers the admin-configured site.domain over request headers,
    which a client can spoof — same precedence the rest of this codebase
    uses for building absolute links (e.g. Telegram's public_base_url
    setting)."""
    if config.site.domain:
        scheme = "https" if request.url.scheme == "https" else "http"
        return f"{scheme}://{config.site.domain}"
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


def _links() -> list:
    s = emailer.get_settings()
    if not s:
        return []
    try:
        links = json.loads(s.page_links_json or "[]")
        if not isinstance(links, list):
            return []
    except Exception:
        return []
    return [{"label": str(l.get("label", "")), "url": str(l.get("url", ""))}
            for l in links if isinstance(l, dict) and l.get("url")]


_SAFE_URL_SCHEMES = ("http://", "https://", "mailto:")


def _safe_href(url: str) -> str:
    """Only render a link if it's http(s)/mailto — blocks javascript: and
    other script-executing schemes from admin-edited link URLs."""
    u = (url or "").strip()
    return u if u.lower().startswith(_SAFE_URL_SCHEMES) else "#"


def _page(title: str, body_html: str) -> Response:
    return Response(
        content=(
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title>"
            "<style>"
            "body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#f8fafc;"
            "color:#1e293b;margin:0;padding:40px 20px;display:flex;justify-content:center}"
            ".card{max-width:480px;width:100%;background:#fff;border-radius:12px;padding:32px;"
            "box-shadow:0 1px 3px rgba(0,0,0,.08)}"
            "h1{font-size:22px;margin:0 0 12px}"
            "p{line-height:1.5;color:#475569}"
            "input[type=email],input[type=text]{width:100%;box-sizing:border-box;padding:10px 12px;"
            "border:1px solid #cbd5e1;border-radius:8px;font-size:14px;margin-bottom:12px}"
            "label.consent{display:flex;gap:8px;font-size:13px;color:#475569;margin-bottom:16px;"
            "align-items:flex-start}"
            "button{background:#4f46e5;color:#fff;border:none;border-radius:8px;padding:10px 18px;"
            "font-size:14px;font-weight:600;cursor:pointer;width:100%}"
            "button:disabled{opacity:.6;cursor:default}"
            ".msg{font-size:13px;margin-top:12px}"
            ".links{margin-top:20px;font-size:12px;color:#94a3b8}"
            ".links a{color:#94a3b8;margin-right:12px}"
            "</style></head><body><div class=\"card\">"
            f"{body_html}"
            "</div></body></html>"
        ),
        media_type="text/html",
    )


def _signup_page_html(s) -> str:
    title = html.escape(s.page_title or "Stay in the loop")
    body = html.escape(s.page_body or "")
    footer = html.escape(s.page_footer or "")
    consent_label = html.escape(s.consent_label or "I agree to receive marketing e-mail and can unsubscribe at any time.")
    links_html = "".join(
        f'<a href="{html.escape(_safe_href(l["url"]))}">{html.escape(l["label"] or l["url"])}</a>'
        for l in _links()
    )
    footer_html = f"<p>{footer}</p>" if footer else ""
    links_block = f'<div class="links">{links_html}</div>' if links_html else ""
    script = (
        "<script>"
        "function mailSubscribe(){"
        "var btn=document.getElementById('mail-submit');"
        "var msg=document.getElementById('mail-msg');"
        "var email=document.getElementById('mail-email').value;"
        "var name=document.getElementById('mail-name').value;"
        "var consent=document.getElementById('mail-consent').checked;"
        "if(!consent){msg.style.color='#dc2626';msg.textContent='Please check the consent box.';return;}"
        "btn.disabled=true;msg.style.color='#475569';msg.textContent='Submitting…';"
        "fetch('/api/email/subscribe',{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:JSON.stringify({email:email,name:name,consent:consent})})"
        ".then(function(r){return r.json().then(function(d){return {ok:r.ok,d:d};});})"
        ".then(function(res){btn.disabled=false;"
        "if(!res.ok){msg.style.color='#dc2626';msg.textContent=(res.d&&res.d.detail)||'Something went wrong.';return;}"
        "msg.style.color='#16a34a';msg.textContent=res.d.message;"
        "document.getElementById('mail-form').querySelectorAll('input,button').forEach(function(el){el.disabled=true;});"
        "})"
        ".catch(function(){btn.disabled=false;msg.style.color='#dc2626';msg.textContent='Network error — try again.';});"
        "}"
        "</script>"
    )
    return (
        f"<h1>{title}</h1>"
        f"<p>{body}</p>"
        '<form id="mail-form" onsubmit="return false">'
        '<input type="text" id="mail-name" placeholder="Name (optional)" autocomplete="name">'
        '<input type="email" id="mail-email" placeholder="you@example.com" autocomplete="email" required>'
        '<label class="consent"><input type="checkbox" id="mail-consent" required>'
        f"<span>{consent_label}</span></label>"
        '<button type="submit" id="mail-submit" onclick="mailSubscribe()">Sign up</button>'
        '<div class="msg" id="mail-msg"></div>'
        "</form>"
        f"{footer_html}{links_block}{script}"
    )


@router.get("/mail", include_in_schema=False)
def signup_page():
    if not emailer.is_enabled():
        raise HTTPException(404, "Not found")
    s = emailer.get_settings()
    return _page(s.page_title or "Stay in the loop", _signup_page_html(s))


class EmailSubscribeRequest(BaseModel):
    email: str = Field(max_length=255)
    name: str = Field(default="", max_length=128)
    consent: bool = False


@router.post("/api/email/subscribe")
def subscribe(req: EmailSubscribeRequest, request: Request):
    if not emailer.is_enabled():
        raise HTTPException(404, "Not found")
    if not req.consent:
        raise HTTPException(400, "Consent is required to sign up.")

    client_ip = seclog.client_ip(request)
    if not ratelimit.allow(
        f"email-subscribe:{client_ip}",
        max_count=config.rate_limits.email_subscribe_max,
        window_seconds=config.rate_limits.email_subscribe_window_seconds,
    ):
        raise HTTPException(429, "Too many sign-up attempts — please try again later.")

    ok, msg = emailer.subscribe(req.email, req.name, client_ip, _origin(request))
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


def _notice(title: str, message: str, *, ok: bool = True) -> Response:
    colour = "#16a34a" if ok else "#dc2626"
    body = (
        f'<h1 style="color:{colour}">{html.escape(title)}</h1>'
        f"<p>{html.escape(message)}</p>"
    )
    return _page(title, body)


@router.get("/email/verify/{token}", include_in_schema=False)
def email_verify(token: str):
    if not token or len(token) < 16:
        raise HTTPException(404, "Not found")
    c = EmailContact.get_or_none(EmailContact.verify_token == token)
    if not c:
        raise HTTPException(404, "Not found")
    if not c.verified:
        EmailContact.update(verified=True, verified_at=utcnow(), unsubscribed=False).where(EmailContact.id == c.id).execute()
    return _notice("You're confirmed", "Thanks — your e-mail address is confirmed. You can close this tab.")


@router.get("/email/unsubscribe/{token}", include_in_schema=False)
def email_unsubscribe(token: str):
    if not token or len(token) < 16:
        raise HTTPException(404, "Not found")
    c = EmailContact.get_or_none(EmailContact.unsubscribe_token == token)
    if not c:
        raise HTTPException(404, "Not found")
    if not c.unsubscribed:
        EmailContact.update(unsubscribed=True).where(EmailContact.id == c.id).execute()
    return _notice("Unsubscribed", "You won't receive any more e-mail from us. You can close this tab.")


@router.post("/email/unsubscribe/{token}", include_in_schema=False)
def email_unsubscribe_one_click(token: str):
    """RFC 8058 one-click unsubscribe: with List-Unsubscribe-Post present,
    Gmail/Yahoo/Outlook POST straight to this URL with no human in the loop
    (body `List-Unsubscribe=One-Click`), so it must succeed with no
    confirmation step — the GET handler above serves the same link when a
    person follows it manually instead."""
    if not token or len(token) < 16:
        raise HTTPException(404, "Not found")
    c = EmailContact.get_or_none(EmailContact.unsubscribe_token == token)
    if not c:
        raise HTTPException(404, "Not found")
    if not c.unsubscribed:
        EmailContact.update(unsubscribed=True).where(EmailContact.id == c.id).execute()
    return Response(status_code=200)


@router.get("/chat/verify-email/{token}", include_in_schema=False)
async def chat_email_verify(token: str):
    """Confirms a visitor's e-mail for one support conversation (optional,
    Site Settings > require_chat_email_verification). Unrelated to the
    EmailContact marketing list above — see emailer.send_chat_verification."""
    if not token or len(token) < 16:
        raise HTTPException(404, "Not found")
    conv = Conversation.get_or_none(Conversation.visitor_email_verify_token == token)
    if not conv:
        raise HTTPException(404, "Not found")
    if not conv.visitor_email_verified:
        Conversation.update(visitor_email_verified=True).where(Conversation.id == conv.id).execute()
        from ..ws_manager import manager
        try:
            await manager.send_to_visitor(conv.visitor_id, {"type": "email_verified"})
        except Exception:
            pass
    return _notice("You're confirmed", "Thanks — your e-mail address for this conversation is confirmed. You can close this tab.")
