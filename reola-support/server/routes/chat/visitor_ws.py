"""Website-widget visitor WebSocket: connection setup (blacklist/rate
caps), conversation creation-on-first-message, and the per-frame message loop
(message/typing/read/page_view/set_department/visitor_field/bot_text)."""
from __future__ import annotations
import json
import re
import time
import secrets
import asyncio
from collections import deque
from fastapi import WebSocket, WebSocketDisconnect
from ...clock import utcnow
from ...database import Department, Conversation, Message, BlacklistedIP, VisitorPageView, VisitorField
from ...webhook_sender import fire_event
from ...config import config
from ... import bot_matcher
from ... import external_auth
from ... import web_push
from ._base import router, _get_visitor_conv_lock, _msg_dicts_batch, _msg_dict, _conv_dict, manager
from .replies import _bot_rule_reply, _ai_reply, _automation_reply


def _ws_origin(ws: WebSocket) -> str:
    """Equivalent of email_public._origin() for a WebSocket connection (no
    Request object available here — only ws.headers/ws.url). Same precedence:
    admin-configured site.domain wins over client-supplied headers."""
    if config.site.domain:
        scheme = "https" if ws.url.scheme == "wss" else "http"
        return f"{scheme}://{config.site.domain}"
    proto = ws.headers.get("x-forwarded-proto", "https" if ws.url.scheme == "wss" else "http")
    host = ws.headers.get("x-forwarded-host") or ws.headers.get("host") or ws.url.netloc
    return f"{proto}://{host}".rstrip("/")


async def _send_chat_verification_bg(email: str, name: str, token: str, base_url: str) -> None:
    """Fire-and-forget the chat verification e-mail off the event loop —
    emailer.send_chat_verification() does a blocking SMTP round-trip via
    smtplib, which must never run directly inside an async WS handler (it
    would stall every concurrent visitor connection on this worker)."""
    from ... import emailer
    try:
        await asyncio.get_event_loop().run_in_executor(
            None, emailer.send_chat_verification, email, name, token, base_url
        )
    except Exception:
        pass


# Caps how many visitor connections can be mid-setup (accept + DB lookups +
# history fetch) at once — see LimitsConfig.max_concurrent_ws_setups. Excess
# arrivals queue here (FIFO) instead of all hitting the event loop together;
# already-open connections never touch this, only the setup phase does.
_ws_setup_semaphore = asyncio.Semaphore(config.limits.max_concurrent_ws_setups)


_VISITOR_ID_RE = re.compile(r"^v4_[0-9a-f]{32}$")


@router.websocket("/ws/visitor/{visitor_id}")
async def visitor_ws(ws: WebSocket, visitor_id: str):
    from ... import ratelimit
    from ... import contacts
    from ... import automation_engine
    from ... import automation_actions
    from ...geoip import lookup as geo_lookup
    from ...settings_cache import get_settings

    # Reject malformed visitor_ids before any per-visitor state (lock,
    # manager registration) is allocated for it — visitor_id is fully
    # client-supplied, and without this an attacker could open one socket
    # per random visitor_id to grow _visitor_conv_locks without bound.
    if not _VISITOR_ID_RE.match(visitor_id):
        await ws.close(code=4400)
        return

    # IP blacklist check — only trust X-Forwarded-For from a known proxy
    from ... import seclog as _seclog
    from ...seclog import _TRUSTED_PROXIES
    client_ip = "unknown"
    if ws.client:
        client_ip = ws.client.host
    if ws.client and ws.client.host in _TRUSTED_PROXIES:
        forwarded_for = ws.headers.get("x-forwarded-for", "").strip()
        if forwarded_for:
            client_ip = forwarded_for.split(",")[0].strip() or client_ip

    ban = BlacklistedIP.get_or_none(
        ((BlacklistedIP.ip == client_ip) & (BlacklistedIP.kind == "ip")) |
        ((BlacklistedIP.ip == visitor_id) & (BlacklistedIP.kind == "visitor"))
    )
    if ban:
        await ws.accept()
        await ws.send_json({"type": "banned", "reason": ban.reason or ""})
        await ws.close(code=4403)
        return

    # Per-IP concurrent connection cap. The per-connection frame-rate guard
    # further down only throttles a socket that's already open — without this
    # check, a script could open unlimited sockets (one per fake visitor_id)
    # from a single IP and multiply its effective message budget arbitrarily.
    if manager.connection_count_for_ip(client_ip) >= config.limits.max_ws_connections_per_ip:
        await ws.accept()
        await ws.send_json({"type": "rate_limited"})
        await ws.close(code=4429)
        return

    user_agent = ws.headers.get("user-agent", "")[:512]
    accept_lang = ws.headers.get("accept-language", "")
    language = accept_lang.split(",")[0].split(";")[0].strip()[:16] if accept_lang else ""

    async with _ws_setup_semaphore:
        await manager.connect_visitor(visitor_id, ws, ip=client_ip)
        conv = Conversation.get_or_none(
            Conversation.visitor_id == visitor_id,
            Conversation.status != "closed"
        )

    # A conversation row is NOT created on connect. An idle or proactively
    # auto-opened widget must never show up as a real conversation — the row is
    # born only when the visitor actually sends their first message (see
    # _ensure_conversation). Bot greetings / form prompts that auto-fire before
    # that message are buffered here and flushed into history the moment the
    # conversation starts, so nothing is lost from the transcript.
    pending_bot_texts: list[dict] = []

    _conv_lock = _get_visitor_conv_lock(visitor_id)

    async def _ensure_conversation():
        nonlocal conv
        if conv is not None:
            return conv
        # Lock prevents a race where two connections for the SAME visitor —
        # e.g. the pre-refresh WS (not yet disconnected) and the post-refresh
        # WS — both see conv is None and both try to create a conversation.
        # The lock is keyed by visitor_id (see _get_visitor_conv_lock), so it
        # is shared across connections, not just within this one.
        created = False
        async with _conv_lock:
            if conv is None:
                # Re-check the DB (not just the local `conv` var) — a sibling
                # connection for this visitor may have created the row while
                # we were waiting for the lock.
                conv = Conversation.get_or_none(
                    Conversation.visitor_id == visitor_id,
                    Conversation.status != "closed"
                )
            if conv is None:
                geo = await asyncio.get_event_loop().run_in_executor(None, geo_lookup, client_ip)
                contact = contacts.get_or_create_for_visitor(visitor_id, channel="website")
                conv = Conversation.create(
                    visitor_id=visitor_id,
                    status="open",
                    site_name=config.site.name,
                    ip_address=client_ip,
                    user_agent=user_agent,
                    country=geo.get("country", ""),
                    city=geo.get("city", ""),
                    language=language,
                    contact=contact,
                )
                created = True
            for bt in pending_bot_texts:
                Message.create(
                    conversation=conv, sender_type="bot", sender_id="bot",
                    sender_name=bt["sender_name"], content=bt["content"],
                )
            pending_bot_texts.clear()
        # Tell this connection's widget its real conversation id (history
        # carried null until now) regardless of whether we created the row or
        # discovered one a sibling connection already created. Sent outside
        # the lock so the lock isn't held during network I/O.
        await ws.send_json({"type": "conversation_started", "conversation_id": conv.id})
        if created:
            # Only broadcast/fire the "new conversation" event once, from
            # whichever connection actually inserted the row — a discovered
            # (sibling-created) conversation must not re-announce itself.
            await manager.broadcast_to_agents({
                "type": "new_conversation",
                "conversation": _conv_dict(conv),
            })
            asyncio.create_task(fire_event("new_conversation", {
                "conversation": _conv_dict(conv),
            }))
            new_conv_matched = automation_engine.evaluate("new_conversation", {
                "now": utcnow(),
                "department_id": conv.department_id,
                "priority": conv.priority,
                "channel": conv.channel,
                "is_new_conversation": True,
                "message_text": "",
            })
            if new_conv_matched:
                auto_reply = await automation_actions.run_actions(conv, new_conv_matched, reply_already_sent=False)
                if auto_reply:
                    asyncio.create_task(_automation_reply(conv, auto_reply))
        return conv

    # Send history (empty when the conversation hasn't started yet)
    async with _ws_setup_semaphore:
        history = list(conv.messages.order_by(Message.created_at)) if conv else []
        overrides = get_settings()
        await ws.send_text(json.dumps({
            "type": "history",
            "messages": _msg_dicts_batch(history),
            "conversation_id": conv.id if conv else None,
            "config": {
                "color": overrides.get("widget_color", config.chat.widget_color),
                "welcome_message": overrides.get("welcome_message", config.chat.welcome_message),
                "site_name": overrides.get("site_name", config.site.name),
                "agents_online": manager.agent_count() > 0,
            }
        }, ensure_ascii=False))

    try:
        # Per-connection flood guard. nginx limit_req can't see individual
        # WebSocket frames (the connection is a single long-lived upgrade), so
        # message-rate abuse has to be stopped here in code. Every frame —
        # message, typing, page_view, etc. — counts toward this window; a
        # well-behaved client stays far below it (typing fires ~1/s at most).
        _RL_WINDOW = config.rate_limits.ws_flood_window_seconds
        _RL_MAX = config.rate_limits.ws_flood_max_frames
        _frame_times: deque[float] = deque()

        while True:
            raw = await ws.receive_text()

            now = time.monotonic()
            _frame_times.append(now)
            while _frame_times and now - _frame_times[0] > _RL_WINDOW:
                _frame_times.popleft()
            if len(_frame_times) > _RL_MAX:
                # Flood detected — drop the connection cheaply instead of
                # letting it keep hammering json.loads + the DB.
                try:
                    await ws.send_json({"type": "rate_limited"})
                except Exception:
                    pass
                await ws.close(code=4429)
                break

            data = json.loads(raw)
            msg_type = data.get("type", "message")

            if msg_type == "message":
                content = str(data.get("content", "")).strip()
                if not content:
                    continue
                if len(content) > config.limits.max_message_length:
                    content = content[:config.limits.max_message_length]
                client_id = str(data.get("client_id", ""))[:64]

                # First real visitor message — this is what creates the
                # conversation (and flushes any buffered bot greeting).
                await _ensure_conversation()
                if conv is None:
                    # max_concurrent_chats reached — _ensure_conversation
                    # already notified the widget, nothing left to do here.
                    continue

                visitor_name = data.get("visitor_name", conv.visitor_name) or "Visitor"
                visitor_email = data.get("visitor_email", conv.visitor_email) or ""
                page_url = data.get("page_url", conv.page_url) or ""

                # External Auth Bridge (BETA, default-off): when an admin has
                # enabled it, an "auth" payload alongside this frame is run
                # through the configured verification mode. On success the
                # customer's own system overrides the self-reported name/
                # email below; on failure or when disabled, behavior is
                # unchanged — self-reported identity, exactly as before this
                # feature existed.
                auth_verified = False
                if external_auth.enabled():
                    auth_payload = data.get("auth")
                    if isinstance(auth_payload, dict):
                        claims = await external_auth.verify_or_none(auth_payload)
                        if claims:
                            auth_verified = True
                            visitor_name = claims.get("name") or visitor_name
                            visitor_email = claims.get("email") or visitor_email

                # Was previously left out of the gate below, so an email-only
                # change (name/page_url unchanged) silently never persisted —
                # the chat e-mail verification flow depends on detecting this.
                email_changed = bool(visitor_email) and visitor_email != conv.visitor_email

                if conv.visitor_name != visitor_name or conv.page_url != page_url or email_changed:
                    update_fields = dict(
                        visitor_name=visitor_name,
                        visitor_email=visitor_email,
                        page_url=page_url,
                        updated_at=utcnow()
                    )
                    verify_token = ""
                    # A verified-externally email never needs the self-serve
                    # confirmation flow — the customer's own system already
                    # vouches for it.
                    needs_verification = (
                        email_changed
                        and not auth_verified
                        and get_settings().get("require_chat_email_verification") == "true"
                    )
                    if auth_verified and email_changed:
                        update_fields["visitor_email_verified"] = True
                    elif needs_verification:
                        # A new, unconfirmed address always resets the flag — this
                        # must NOT depend on the rate limit below, otherwise a
                        # throttled IP could leave a stale verified=True attached
                        # to an address that was never actually confirmed.
                        update_fields["visitor_email_verified"] = False
                        # Per-IP throttle on top of emailer's per-recipient limit —
                        # without this, one IP could bombard many different inboxes
                        # by rotating visitor_id/email instead of reusing one address.
                        # Only gates whether we send a NEW token right now; the
                        # visitor can still trigger one on a later message once
                        # the window clears.
                        if ratelimit.allow(
                            f"chat-email-verify-ip:{client_ip}",
                            config.rate_limits.chat_email_verify_ip_max,
                            config.rate_limits.chat_email_verify_ip_window_seconds,
                        ):
                            verify_token = secrets.token_urlsafe(24)
                            update_fields["visitor_email_verify_token"] = verify_token
                    Conversation.update(**update_fields).where(Conversation.id == conv.id).execute()
                    # Keep the in-memory object in sync with what we just wrote.
                    # Without updating page_url/visitor_email here, the next
                    # message would see a stale conv.page_url ("") and re-trigger
                    # this update (plus EncryptedCharField re-encryption) every
                    # single time, even when nothing actually changed.
                    conv.visitor_name = visitor_name
                    conv.visitor_email = visitor_email
                    conv.page_url = page_url
                    if auth_verified and email_changed:
                        conv.visitor_email_verified = True
                    elif needs_verification:
                        conv.visitor_email_verified = False
                    if verify_token:
                        conv.visitor_email_verify_token = verify_token
                        asyncio.create_task(_send_chat_verification_bg(
                            visitor_email, visitor_name, verify_token, _ws_origin(ws)
                        ))
                        try:
                            await ws.send_json({"type": "email_verification_sent"})
                        except Exception:
                            pass

                msg = Message.create(
                    conversation=conv,
                    sender_type="visitor",
                    sender_id=visitor_id,
                    sender_name=visitor_name,
                    content=content,
                )

                payload = {
                    "type": "message",
                    "conversation_id": conv.id,
                    "message": _msg_dict(msg),
                }

                await manager.broadcast_to_watchers(conv.id, {**payload, "visitor_name": visitor_name})
                await manager.broadcast_to_agents_not_watching(conv.id, {**payload, "visitor_name": visitor_name})

                # Web Push (Faz 5.4): reach the assigned agent's OS/browser
                # even if they have no admin-panel tab open at all -- an
                # agent who IS connected somewhere already got the real-time
                # update above, so this deliberately only covers the gap
                # that broadcast_to_agents_not_watching doesn't.
                if conv.assigned_to_id:
                    asyncio.create_task(web_push.notify_agent_if_offline(
                        conv.assigned_to_id, visitor_name or "New message",
                        content[:200], f"/admin/#conv-{conv.id}",
                    ))

                # Acknowledge persistence back to the sender (and only the
                # sender) so the widget can flip the optimistic bubble from
                # "sending" to "sent" instead of leaving it ambiguous.
                if client_id:
                    try:
                        await ws.send_json({
                            "type": "message_ack",
                            "client_id": client_id,
                            "message": _msg_dict(msg),
                        })
                    except Exception:
                        pass

                asyncio.create_task(fire_event("new_message", {
                    "conversation_id": conv.id,
                    "message": _msg_dict(msg),
                    "visitor_name": visitor_name,
                }))

                # Bot keyword rules take priority; AI auto-reply only fires
                # when no rule matched, so the two never double-reply.
                reply_already_sent = False
                if conv.status == "open":
                    match = bot_matcher.find_best_match(content)
                    if match:
                        asyncio.create_task(_bot_rule_reply(conv, match))
                        reply_already_sent = True
                    elif config.ai.enabled and config.ai.auto_reply:
                        asyncio.create_task(_ai_reply(conv, msg))
                        reply_already_sent = True

                automation_matched = automation_engine.evaluate("new_message", {
                    "now": utcnow(),
                    "department_id": conv.department_id,
                    "priority": conv.priority,
                    "channel": conv.channel,
                    "is_new_conversation": False,
                    "message_text": content,
                })
                if automation_matched:
                    auto_reply = await automation_actions.run_actions(
                        conv, automation_matched, reply_already_sent=reply_already_sent
                    )
                    if auto_reply:
                        asyncio.create_task(_automation_reply(conv, auto_reply))

            elif msg_type == "typing":
                if conv is None:
                    continue
                await manager.broadcast_to_watchers(conv.id, {
                    "type": "visitor_typing",
                    "conversation_id": conv.id,
                })

            elif msg_type == "read":
                if conv is None:
                    continue
                updated = (Message.update(is_read=True, is_delivered=True)
                           .where(Message.conversation == conv,
                                  Message.sender_type != "visitor",
                                  Message.is_read == False)
                           .execute())
                if updated > 0:
                    # Let any agent currently viewing this conversation flip
                    # their sent-message ticks from delivered to seen.
                    await manager.broadcast_to_watchers(conv.id, {
                        "type": "messages_seen",
                        "conversation_id": conv.id,
                    })

            elif msg_type == "page_view":
                url = str(data.get("url", ""))[:1024]
                if url[:7].lower() != "http://" and url[:8].lower() != "https://":
                    url = ""
                title = str(data.get("title", ""))[:256]
                if url:
                    VisitorPageView.create(visitor_id=visitor_id, url=url, title=title)
                    if conv:
                        Conversation.update(page_url=url, updated_at=utcnow()).where(Conversation.id == conv.id).execute()
                        await manager.broadcast_to_agents({
                            "type": "visitor_page_view",
                            "visitor_id": visitor_id,
                            "conversation_id": conv.id if conv else None,
                            "url": url,
                            "title": title,
                        })

            elif msg_type == "set_department":
                if conv is None:
                    continue
                dept_id = int(data.get("department_id", 0) or 0)
                if dept_id and Department.get_or_none(Department.id == dept_id):
                    Conversation.update(
                        department_id=dept_id,
                        updated_at=utcnow()
                    ).where(Conversation.id == conv.id).execute()
                    dept = Department.get_by_id(dept_id)
                    await manager.broadcast_to_agents({
                        "type": "conv_department_changed",
                        "conversation_id": conv.id,
                        "department": {"id": dept.id, "name": dept.name, "color": dept.color, "icon": dept.icon},
                    })

            elif msg_type == "visitor_field":
                key = str(data.get("key", ""))[:64]
                value = str(data.get("value", ""))
                if key:
                    (VisitorField.insert(visitor_id=visitor_id, key=key, value=value)
                     .on_conflict(conflict_target=[VisitorField.visitor_id, VisitorField.key],
                                  update={VisitorField.value: value})
                     .execute())

            elif msg_type == "bot_text":
                # Relays bot/form-flow generated text (greeting, option reply,
                # form question, etc.) into real chat history so it survives
                # reconnects instead of living only in the widget's DOM.
                content = str(data.get("content", "")).strip()
                if not content:
                    continue
                content = content[:config.limits.max_message_length]
                sender_name = str(data.get("sender_name", "Bot")).strip()[:64] or "Bot"

                if conv is None:
                    # Greeting/form text fired before the visitor said anything —
                    # hold it; it'll be written once the conversation starts.
                    pending_bot_texts.append({"sender_name": sender_name, "content": content})
                    continue

                msg = Message.create(
                    conversation=conv,
                    sender_type="bot",
                    sender_id="bot",
                    sender_name=sender_name,
                    content=content,
                )
                Conversation.update(updated_at=utcnow()).where(Conversation.id == conv.id).execute()

                payload = {
                    "type": "message",
                    "conversation_id": conv.id,
                    "message": _msg_dict(msg),
                }
                await manager.broadcast_to_watchers(conv.id, {**payload, "visitor_name": conv.visitor_name})
                await manager.broadcast_to_agents_not_watching(conv.id, {**payload, "visitor_name": conv.visitor_name})

    except WebSocketDisconnect:
        manager.disconnect_visitor(visitor_id, ws)
        if not manager.visitor_online(visitor_id):
            await manager.broadcast_to_agents({
                "type": "visitor_offline",
                "conversation_id": conv.id if conv else None,
                "visitor_id": visitor_id,
            })
