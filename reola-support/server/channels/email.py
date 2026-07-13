"""Email channel: inbound via IMAP polling, outbound via direct SMTP send
with reply-threading headers.

Unlike every other channel here, a generic mailbox never pushes to us — there
is no webhook delivery to verify or parse. EmailAdapter's
verify_webhook_get/verify_webhook_post/parse_inbound are therefore
unreachable no-ops; the real inbound path is
background_tasks._email_poll_loop calling poll_inbox() directly, which feeds
each new message through routes.chat._process_inbound_message itself (the
same function every webhook-driven channel's POST route calls), then stamps
the conversation's email_subject/email_message_id columns for reply
threading.

send_message() deliberately does NOT reuse emailer.send() — that function is
gated by is_known_email() (the marketing opt-in whitelist) and isn't a
semantic match for a live-chat reply. This module has its own minimal SMTP
sender instead.

Credentials (IMAP/SMTP host+port, mailbox username/password) are
customer-owned, exactly like every other channel: the admin pastes their own
mailbox's values via the settings tab. IMAP is assumed over SSL (port 993)
and SMTP over STARTTLS (port 587) — no separate toggles, since almost every
mailbox provider supports both and it keeps the settings form small.
"""
from __future__ import annotations
import asyncio
import email
import imaplib
import logging
import smtplib
import ssl
from email.header import decode_header
from email.message import EmailMessage as _MIME
from email.utils import formataddr, make_msgid, parseaddr
from .base import ChannelAdapter, InboundMessage
from ..database import Setting, Conversation
from ..clock import utcnow
from ..crypto import encrypt, decrypt
from .. import ratelimit
from ..emailer import _strip_html

_log = logging.getLogger("reola_support")

_KEY_IMAP_HOST = "email_channel_imap_host"
_KEY_IMAP_PORT = "email_channel_imap_port"
_KEY_SMTP_HOST = "email_channel_smtp_host"
_KEY_SMTP_PORT = "email_channel_smtp_port"
_KEY_USERNAME = "email_channel_username"
_KEY_PASSWORD = "email_channel_password"
_KEY_FROM_NAME = "email_channel_from_name"
_KEY_ENABLED = "email_channel_enabled"

_DEFAULT_IMAP_PORT = "993"
_DEFAULT_SMTP_PORT = "587"


def _get(key: str, default: str = "") -> str:
    row = Setting.get_or_none(Setting.key == key)
    return row.value if row and row.value else default


def _set(key: str, value: str) -> None:
    (Setting.insert(key=key, value=value, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: value, Setting.updated_at: utcnow()})
     .execute())


def is_enabled() -> bool:
    return _get(_KEY_ENABLED) == "true" and bool(username()) and bool(imap_host()) and bool(smtp_host())


def imap_host() -> str:
    return _get(_KEY_IMAP_HOST)


def imap_port() -> int:
    return int(_get(_KEY_IMAP_PORT, _DEFAULT_IMAP_PORT) or _DEFAULT_IMAP_PORT)


def smtp_host() -> str:
    return _get(_KEY_SMTP_HOST)


def smtp_port() -> int:
    return int(_get(_KEY_SMTP_PORT, _DEFAULT_SMTP_PORT) or _DEFAULT_SMTP_PORT)


def username() -> str:
    # The visible mailbox address — not a secret on its own, but stored
    # through the same _get/_set helpers as everything else here.
    return _get(_KEY_USERNAME)


def password() -> str:
    return decrypt(_get(_KEY_PASSWORD))


def from_name() -> str:
    return _get(_KEY_FROM_NAME)


def save_settings(imap_host_: str, imap_port_: int, smtp_host_: str, smtp_port_: int,
                   username_: str, password_: str, from_name_: str, enabled: bool) -> None:
    _set(_KEY_IMAP_HOST, imap_host_.strip())
    _set(_KEY_IMAP_PORT, str(imap_port_ or _DEFAULT_IMAP_PORT))
    _set(_KEY_SMTP_HOST, smtp_host_.strip())
    _set(_KEY_SMTP_PORT, str(smtp_port_ or _DEFAULT_SMTP_PORT))
    _set(_KEY_USERNAME, username_.strip())
    _set(_KEY_PASSWORD, encrypt(password_.strip()))
    _set(_KEY_FROM_NAME, from_name_.strip())
    _set(_KEY_ENABLED, "true" if enabled else "false")


def _test_connection_sync(imap_host_: str, imap_port_: int, smtp_host_: str, smtp_port_: int,
                           user: str, pwd: str) -> dict:
    try:
        ctx = ssl.create_default_context()
        with imaplib.IMAP4_SSL(imap_host_, imap_port_, ssl_context=ctx, timeout=10) as imap:
            imap.login(user, pwd)
    except Exception as e:
        return {"error": {"message": f"IMAP login failed: {e}"}}
    try:
        with smtplib.SMTP(smtp_host_, smtp_port_, timeout=10) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(user, pwd)
    except Exception as e:
        return {"error": {"message": f"SMTP login failed: {e}"}}
    return {"ok": True}


async def test_connection(imap_host_: str, imap_port_: int, smtp_host_: str, smtp_port_: int,
                           user: str, pwd: str) -> dict:
    """Live validation call for the admin setup flow — mirrors
    whatsapp.get_phone_number()'s role of rejecting bad credentials before
    they're saved. The blocking imaplib/smtplib calls run off the event
    loop's thread."""
    try:
        return await asyncio.to_thread(
            _test_connection_sync, imap_host_, imap_port_, smtp_host_, smtp_port_, user, pwd
        )
    except Exception as e:
        _log.warning("Email connection test failed: %s", e)
        return {"error": {"message": str(e)}}


def _decode_str(value) -> str:
    if not value:
        return ""
    out = ""
    for text, enc in decode_header(value):
        if isinstance(text, bytes):
            try:
                out += text.decode(enc or "utf-8", errors="replace")
            except LookupError:
                out += text.decode("utf-8", errors="replace")
        else:
            out += text
    return out


def _decode_payload(part) -> str:
    raw = part.get_payload(decode=True) or b""
    charset = part.get_content_charset() or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _extract_body(msg) -> str:
    if msg.is_multipart():
        plain, html = None, None
        for part in msg.walk():
            if "attachment" in str(part.get("Content-Disposition") or ""):
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain" and plain is None:
                plain = _decode_payload(part)
            elif ctype == "text/html" and html is None:
                html = _decode_payload(part)
        if plain:
            return plain.strip()
        if html:
            return _strip_html(html).strip()
        return ""
    payload = _decode_payload(msg)
    if msg.get_content_type() == "text/html":
        return _strip_html(payload).strip()
    return payload.strip()


def _poll_inbox_sync() -> list[dict]:
    """Blocking IMAP work, run off the event loop via asyncio.to_thread.
    Returns plain dicts (not InboundMessage) so this stays free of any
    import on channels.base beyond what poll_inbox() itself needs."""
    host, port, user, pwd = imap_host(), imap_port(), username(), password()
    out: list[dict] = []
    ctx = ssl.create_default_context()
    with imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=20) as imap:
        imap.login(user, pwd)
        imap.select("INBOX")
        status, data = imap.search(None, "UNSEEN")
        if status != "OK" or not data or not data[0]:
            return out
        for num in data[0].split():
            status, msg_data = imap.fetch(num, "(RFC822)")
            if status != "OK" or not msg_data or not msg_data[0]:
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            display_name, addr = parseaddr(msg.get("From", ""))
            addr = (addr or "").strip().lower()
            display_name = _decode_str(display_name)
            imap.store(num, "+FLAGS", "\\Seen")
            if not addr:
                continue
            body = _extract_body(msg)
            if not body:
                continue
            out.append({
                "from_addr": addr,
                "display_name": display_name,
                "subject": _decode_str(msg.get("Subject", "")),
                "message_id": (msg.get("Message-ID") or "").strip(),
                "body": body,
            })
    return out


async def poll_inbox() -> None:
    """Fetch unseen messages from the configured mailbox and feed each one
    through the same conversation-creation/dispatch path every other channel
    uses. Called directly by background_tasks._email_poll_loop — there's no
    webhook delivery to route through, so this bypasses
    routes.chat._channel_webhook_post entirely."""
    if not is_enabled():
        return
    # Lazy import: routes.chat imports channels.registry, which imports this
    # module — importing chat at module scope here would be circular.
    from ..routes import chat as chat_routes

    try:
        raw_messages = await asyncio.to_thread(_poll_inbox_sync)
    except Exception as e:
        _log.warning("Email poll failed: %s", e)
        return

    adapter = EmailAdapter()
    for rm in raw_messages:
        message_id = rm["message_id"]
        if message_id and not ratelimit.allow(f"email-msg:{message_id}", max_count=1, window_seconds=86400):
            continue
        im = InboundMessage(
            external_id=rm["from_addr"], text=rm["body"],
            visitor_name=rm["display_name"] or rm["from_addr"],
            message_id=message_id,
        )
        await chat_routes._process_inbound_message("email", adapter, im)
        Conversation.update(
            email_subject=rm["subject"][:255], email_message_id=message_id[:255],
        ).where(
            Conversation.visitor_id == adapter.visitor_id_for(rm["from_addr"]),
            Conversation.status != "closed",
        ).execute()


async def _send(to_addr: str, subject: str, body: str, *, in_reply_to: str = "") -> None:
    msg = _MIME()
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name(), username()))
    msg["To"] = to_addr
    msg["Message-ID"] = make_msgid()
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)

    host, port, user, pwd = smtp_host(), smtp_port(), username(), password()

    def _do_send():
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.starttls(context=ssl.create_default_context())
            if user:
                server.login(user, pwd)
            server.send_message(msg)

    await asyncio.to_thread(_do_send)


async def send_message(to: str, text: str) -> bool:
    if not is_enabled():
        return False
    try:
        conv = Conversation.get_or_none(
            Conversation.visitor_id == f"email:{to}", Conversation.status != "closed"
        )
        subject = (conv.email_subject if conv else "") or "your message"
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        in_reply_to = conv.email_message_id if conv else ""
        await _send(to, subject, text, in_reply_to=in_reply_to)
        return True
    except Exception as e:
        _log.warning("Email sendMessage failed: %s", e)
        return False


class EmailAdapter(ChannelAdapter):
    channel_key = "email"
    display_name = "Email"

    def is_enabled(self) -> bool:
        return is_enabled()

    async def verify_webhook_get(self, query_params: dict) -> str | None:
        return None  # No webhook handshake exists for a generic mailbox.

    async def verify_webhook_post(self, headers, raw_body: bytes) -> bool:
        return False  # Unreachable: nothing ever posts to this route — see poll_inbox().

    async def parse_inbound(self, payload: dict) -> list[InboundMessage]:
        return []  # Unreachable for the same reason.

    async def send_message(self, external_id: str, text: str, sender_name: str = "") -> bool:
        return await send_message(external_id, text)
