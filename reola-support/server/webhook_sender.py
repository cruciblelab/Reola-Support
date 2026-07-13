from __future__ import annotations
from .clock import utcnow
import os
import asyncio
import hashlib
import hmac
import json
import socket
import ipaddress
from dataclasses import dataclass
from urllib.parse import urlparse
import httpx
import logging
from .database import WebhookConfig

_log = logging.getLogger("reola_support")


# ── SSRF protection ───────────────────────────────────────────────────────────
# Webhook URLs are admin-configured, but "admin-configured" isn't the same as
# "trusted to hit internal infrastructure" — an account with manage_webhooks
# (not necessarily full admin) could otherwise point a webhook at the cloud
# metadata endpoint (169.254.169.254), localhost, or an internal service and
# use this server as a proxy to reach them. Before every dispatch we resolve the
# target host and refuse to send if it maps to a private / loopback / link-local
# / reserved address. Set WEBHOOK_ALLOW_INTERNAL=1 to override for deployments
# that legitimately call an internal endpoint.
_ALLOW_INTERNAL = os.environ.get("WEBHOOK_ALLOW_INTERNAL", "").lower() in ("1", "true", "yes")


def _ip_blocked(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True  # unparseable → treat as unsafe
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


async def _resolve_public(url: str):
    """Parse `url`, resolve its host ONCE off the event loop, and return
    (parsed, port, [ips]) only if it's a plain http(s) URL whose every resolved
    address is public. Returns None otherwise. Does not consult the
    allow-internal override — callers handle that. Shared by _url_is_safe and
    _build_safe_target so the check and the connection agree on one resolution."""
    try:
        p = urlparse(url)
    except Exception:
        return None
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    port = p.port or (443 if p.scheme == "https" else 80)
    try:
        # Check EVERY resolved address so a host that returns one public and one
        # private IP is still rejected.
        infos = await asyncio.to_thread(
            socket.getaddrinfo, p.hostname, port, 0, socket.SOCK_STREAM
        )
    except Exception:
        return None
    ips = [info[4][0] for info in infos]
    if not ips or any(_ip_blocked(ip) for ip in ips):
        return None
    return p, port, ips


async def _url_is_safe(url: str) -> bool:
    if _ALLOW_INTERNAL:
        return True
    return (await _resolve_public(url)) is not None


@dataclass(frozen=True)
class SafeTarget:
    """How to reach a validated webhook URL without a DNS-rebinding race. `url`
    is pinned to the literal IP that passed the public-address check, so httpx
    connects to that exact address instead of re-resolving the name (a second
    resolution could return an internal address the first didn't). host_header
    and sni_hostname carry the original hostname so the Host header and TLS cert
    validation still work despite dialing an IP literal. Under the
    WEBHOOK_ALLOW_INTERNAL override, no pinning: url is the original, host
    fields are None."""
    url: str
    host_header: str | None
    sni_hostname: str | None


async def _build_safe_target(url: str) -> "SafeTarget | None":
    """Validate `url` and return a SafeTarget pinned to the freshly-resolved
    public IP, or None if unsafe. The one resolution done here is the one the
    dispatch actually connects to, closing the check-then-connect (DNS
    rebinding) window that _url_is_safe alone leaves open."""
    if _ALLOW_INTERNAL:
        return SafeTarget(url=url, host_header=None, sni_hostname=None)
    resolved = await _resolve_public(url)
    if resolved is None:
        return None
    p, port, ips = resolved
    ip = ips[0]  # all passed _ip_blocked above
    ip_netloc = f"[{ip}]" if ":" in ip else ip
    pinned_url = p._replace(netloc=f"{ip_netloc}:{port}").geturl()
    host_header = p.hostname + (f":{p.port}" if p.port else "")
    sni_hostname = p.hostname if p.scheme == "https" else None
    return SafeTarget(url=pinned_url, host_header=host_header, sni_hostname=sni_hostname)


async def fire_event(event_type: str, data: dict):
    hooks = list(WebhookConfig.select().where(WebhookConfig.is_enabled == True))
    for hook in hooks:
        try:
            events = json.loads(hook.events_json or "[]")
        except Exception:
            events = []
        if event_type not in events and event_type != "test":
            continue
        asyncio.create_task(_dispatch(hook, event_type, data))


async def fire_event_single(hook: WebhookConfig, event_type: str, data: dict):
    asyncio.create_task(_dispatch(hook, event_type, data))


def _signed_post_kwargs(payload: dict, secret: str) -> dict:
    """Serialize `payload` ourselves (rather than handing a dict to httpx's
    own json= param) so the bytes we sign are exactly the bytes sent — a
    receiver recomputing HMAC-SHA256 over the raw body must get the same
    result we did. No secret configured → unsigned, exactly as before this
    field existed."""
    body = json.dumps(payload).encode("utf-8")
    kwargs = {"content": body, "headers": {"Content-Type": "application/json"}}
    if secret:
        sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        kwargs["headers"]["X-Webhook-Signature"] = f"sha256={sig}"
    return kwargs


async def _dispatch(hook, event_type: str, data: dict):
    # Pin the connection to the exact public IP we validate here, so DNS can't
    # be rebound to an internal address between the safety check and the POST.
    target = await _build_safe_target(hook.url)
    if target is None:
        _log.warning("Webhook blocked by SSRF guard: %s", hook.url)
        return
    url = target.url
    extensions = {"sni_hostname": target.sni_hostname} if target.sni_hostname else None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            if hook.type == "telegram":
                text = _fmt_telegram(event_type, data)
                chat_id = hook.telegram_chat_id
                if not chat_id:
                    return
                payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
            elif hook.type == "discord":
                payload = {"content": _fmt_discord(event_type, data)}
            elif hook.type == "slack":
                payload = {"text": _fmt_slack(event_type, data)}
            else:
                payload = {"event": event_type, "data": data, "timestamp": _now()}
            kwargs = _signed_post_kwargs(payload, hook.secret)
            if target.host_header:
                kwargs["headers"]["Host"] = target.host_header
            await client.post(url, extensions=extensions, **kwargs)
    except Exception as e:
        _log.warning("Webhook %s dispatch error: %s", hook.type, e)


def _now():
    from datetime import datetime
    return utcnow().isoformat()


def _tg_escape(s) -> str:
    """Telegram's parse_mode=HTML only understands a small tag whitelist,
    but it still parses '<', '>' and '&' in whatever we send. Visitor-
    controlled text (name, message, page URL) must be escaped before being
    interpolated into a Telegram HTML message, otherwise a visitor could
    inject tags Telegram does recognise (e.g. <a href=...>) to craft
    deceptive links/formatting in a channel agents trust."""
    return (str(s or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _slack_escape(s) -> str:
    """Slack's mrkdwn parses literal '&', '<' and '>' specially — '<' opens a
    link/mention token (e.g. <!channel>, <!everyone>, <@U123>, <url|label>).
    Visitor-controlled text must be escaped per Slack's own rule
    (https://api.slack.com/reference/surfaces/formatting#escaping) before
    being interpolated, otherwise a visitor could forge a mass-ping or a
    deceptive masked link in a channel agents trust."""
    return (str(s or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _discord_escape(s) -> str:
    """Discord parses '@everyone'/'@here', role/user mentions, and markdown
    metacharacters (\\*_~`>|) in message content. Visitor-controlled text
    must be neutralised before being interpolated, otherwise a visitor could
    forge a mass-ping or break out of the surrounding markdown in a channel
    agents trust. A zero-width space after '@' defeats mention parsing
    without mangling the visible text."""
    s = str(s or "").replace("\\", "\\\\").replace("@", "@​")
    for ch in ("*", "_", "~", "`", ">", "|"):
        s = s.replace(ch, "\\" + ch)
    return s


def _conv_text(data, escape):
    c = data.get("conversation", {})
    return f"#{c.get('id','?')} – {escape(c.get('visitor_name','Visitor'))} ({escape(c.get('page_url',''))})"


def _sla_leg_label(data: dict) -> str:
    return "First response" if data.get("leg") == "first_response" else "Resolution"


def _fmt_slack(event_type: str, data: dict) -> str:
    e = _slack_escape
    if event_type == "new_conversation":
        return f"💬 *New conversation*: {_conv_text(data, e)}"
    if event_type == "new_message":
        msg = data.get("message", {})
        return f"📩 *New message* (#{data.get('conversation_id','?')}): {e((msg.get('content','') or '')[:300])}"
    if event_type == "offline_message":
        return f"📬 *Offline message*: {e(data.get('visitor_name',''))} <{e(data.get('visitor_email',''))}>\n{e((data.get('message','') or '')[:300])}"
    if event_type == "sla_breach":
        return (f"⏰ *SLA breached* ({_sla_leg_label(data)}) — "
                f"#{data.get('conversation_id','?')} {e(data.get('visitor_name',''))} "
                f"· policy \"{e(data.get('policy_name',''))}\"")
    return f"[{event_type}] {json.dumps(data)[:400]}"


def _fmt_discord(event_type: str, data: dict) -> str:
    e = _discord_escape
    if event_type == "new_conversation":
        return f"💬 **New conversation**: {_conv_text(data, e)}"
    if event_type == "new_message":
        msg = data.get("message", {})
        return f"📩 **New message** (#{data.get('conversation_id','?')}): {e((msg.get('content','') or '')[:300])}"
    if event_type == "offline_message":
        return f"📬 **Offline message**: {e(data.get('visitor_name',''))} <{e(data.get('visitor_email',''))}>\n{e((data.get('message','') or '')[:300])}"
    if event_type == "sla_breach":
        return (f"⏰ **SLA breached** ({_sla_leg_label(data)}) — "
                f"#{data.get('conversation_id','?')} {e(data.get('visitor_name',''))} "
                f"· policy \"{e(data.get('policy_name',''))}\"")
    return f"[{event_type}] {json.dumps(data)[:400]}"


def _fmt_telegram(event_type: str, data: dict) -> str:
    if event_type == "new_conversation":
        c = data.get("conversation", {})
        return f"💬 <b>New conversation</b>\n#{c.get('id','?')} – {_tg_escape(c.get('visitor_name','Visitor'))}\n{_tg_escape(c.get('page_url',''))}"
    if event_type == "new_message":
        msg = data.get("message", {})
        content = _tg_escape((msg.get('content','') or '')[:300])
        return f"📩 <b>New message</b> (#{data.get('conversation_id','?')})\n{content}"
    if event_type == "offline_message":
        return (f"📬 <b>Offline message</b>\n"
                f"{_tg_escape(data.get('visitor_name',''))} &lt;{_tg_escape(data.get('visitor_email',''))}&gt;\n"
                f"{_tg_escape((data.get('message','') or '')[:300])}")
    if event_type == "sla_breach":
        return (f"⏰ <b>SLA breached</b> ({_sla_leg_label(data)})\n"
                f"#{data.get('conversation_id','?')} – {_tg_escape(data.get('visitor_name',''))}\n"
                f"Policy: {_tg_escape(data.get('policy_name',''))}")
    return f"[{event_type}]\n{json.dumps(data)[:400]}"
