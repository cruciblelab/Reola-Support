from __future__ import annotations
import asyncio
import html
from datetime import timedelta
from .clock import utcnow

from server.config import config
from server.database import (
    Conversation, Message, AutomationRuleFire,
    EmailBroadcastJob, EmailQueueItem, EmailContact,
)
from server import redis_bus, sla, webhook_sender
from server import observability
from server import automation_engine, automation_actions
from server import compliance
from server import emailer
from server import heartbeat
from server.channels import email as email_channel


async def _cleanup_loop():
    while True:
        await asyncio.sleep(86400)
        heartbeat.record("cleanup")
        # Only one worker should run the daily purge. With multiple workers each
        # runs its own _cleanup_loop; without a leader lock they'd all fire the
        # same deletes (idempotent, but wasteful and racy). The lock TTL (1h)
        # auto-releases if the leader crashes mid-run. No Redis = single-process
        # assumption, so this returns True and the one loop runs.
        if not await asyncio.to_thread(redis_bus.acquire_lock, "cleanup", ttl_seconds=3600):
            continue
        try:
            cutoff = utcnow() - timedelta(days=14)
            old_ids = [c.id for c in Conversation.select(Conversation.id)
                       .where(Conversation.status == "closed", Conversation.closed_at < cutoff)]
            if old_ids:
                Message.delete().where(Message.conversation_id.in_(old_ids)).execute()
                Conversation.delete().where(Conversation.id.in_(old_ids)).execute()
                observability.logger.info("Deleted %d old conversations", len(old_ids))
        except Exception as e:
            observability.logger.error("Cleanup error: %s", e)


async def _sla_check_loop():
    """Polls for SLA breach *transitions* and fires a webhook once per breach.

    Live display status (server/sla.py:compute_sla_status) is computed
    on-demand and never needs this loop. This loop exists solely to detect
    the moment a conversation crosses its deadline so fire_event("sla_breach")
    fires exactly once per leg, using the two dedup booleans on Conversation
    rather than re-notifying on every poll.
    """
    while True:
        await asyncio.sleep(300)
        heartbeat.record("sla_check")
        # Same single-leader pattern as _cleanup_loop.
        if not await asyncio.to_thread(redis_bus.acquire_lock, "sla_check", ttl_seconds=600):
            continue
        try:
            if not sla.policies_configured():
                continue  # no policies configured — nothing to check
            now = utcnow()
            pending_first_response = Conversation.select().where(
                Conversation.status != "closed",
                Conversation.first_response_at.is_null(),
                Conversation.sla_first_response_breached == False,
            )
            for conv in pending_first_response:
                policy = sla.match_policy_for_conversation(conv)
                if not policy or not policy.first_response_minutes:
                    continue
                deadline = conv.created_at + timedelta(minutes=policy.first_response_minutes)
                if now > deadline:
                    Conversation.update(sla_first_response_breached=True).where(Conversation.id == conv.id).execute()
                    await webhook_sender.fire_event("sla_breach", {
                        "conversation_id": conv.id,
                        "visitor_name": conv.visitor_name,
                        "page_url": conv.page_url,
                        "leg": "first_response",
                        "policy_name": policy.name,
                    })
            unresolved = Conversation.select().where(
                Conversation.status != "closed",
                Conversation.sla_resolution_breached == False,
            )
            for conv in unresolved:
                policy = sla.match_policy_for_conversation(conv)
                if not policy or not policy.resolution_minutes:
                    continue
                deadline = conv.created_at + timedelta(minutes=policy.resolution_minutes)
                if now > deadline:
                    Conversation.update(sla_resolution_breached=True).where(Conversation.id == conv.id).execute()
                    await webhook_sender.fire_event("sla_breach", {
                        "conversation_id": conv.id,
                        "visitor_name": conv.visitor_name,
                        "page_url": conv.page_url,
                        "leg": "resolution",
                        "policy_name": policy.name,
                    })
        except Exception as e:
            observability.logger.error("SLA check error: %s", e)


async def _automation_time_check_loop():
    """Polls every open conversation for time_based AutomationRules — the one
    trigger with no single firing event (see AutomationRule.trigger's
    docstring in database.py). AutomationRuleFire gives each (rule,
    conversation) pair a fire-once-ever record, since a condition like
    "no reply in 30 minutes" stays true on every later tick once it first
    crosses. reply_already_sent=True is passed to run_actions because this
    loop has no message-send path to attach an auto_reply action's text to
    (unlike routes/chat.py's inline triggers) — auto_reply actions on
    time_based rules are simply inert. Same single-leader pattern as the
    loops above."""
    while True:
        await asyncio.sleep(60)
        heartbeat.record("automation_time_check")
        if not await asyncio.to_thread(redis_bus.acquire_lock, "automation_time_check", ttl_seconds=120):
            continue
        try:
            if not automation_engine.has_rules_for_trigger("time_based"):
                continue
            now = utcnow()
            for conv in Conversation.select().where(Conversation.status != "closed"):
                minutes_since_last_message = (now - conv.updated_at).total_seconds() / 60
                matched = automation_engine.evaluate("time_based", {
                    "now": now,
                    "department_id": conv.department_id,
                    "priority": conv.priority,
                    "channel": conv.channel,
                    "is_new_conversation": False,
                    "message_text": "",
                    "minutes_since_last_message": minutes_since_last_message,
                })
                if not matched:
                    continue
                fresh = []
                for rule in matched:
                    _, created = AutomationRuleFire.get_or_create(rule=rule["id"], conversation=conv.id)
                    if created:
                        fresh.append(rule)
                if fresh:
                    await automation_actions.run_actions(conv, fresh, reply_already_sent=True)
        except Exception as e:
            observability.logger.error("Automation time check error: %s", e)


async def _ws_presence_heartbeat_loop():
    """Refresh this process's cross-process presence claims (see ws_presence.py)
    on a short interval and prune everyone's stale ones, so online/offline
    indicators stay correct under multi-worker. Inert when Redis isn't
    configured (ws_presence.active() is False), so single-process deploys pay
    nothing. Each heartbeat is a couple of cheap Redis ZSET ops off the event
    loop; connect/disconnect already mark presence immediately, so this only
    keeps liveness and cleans up after a worker that died without cleanup."""
    from server import ws_presence
    from server.ws_manager import manager
    while True:
        await asyncio.sleep(ws_presence.HEARTBEAT_SECONDS)
        heartbeat.record("ws_presence_heartbeat")
        if not ws_presence.active():
            continue
        try:
            agents, visitors = manager.local_presence_snapshot()
            await asyncio.to_thread(ws_presence.heartbeat, agents, visitors)
        except Exception as e:
            observability.logger.error("WS presence heartbeat error: %s", e)


async def _seo_auto_audit_loop():
    """Periodically re-runs the SEO on-page audit when the optional SEO Tools
    feature is on and its auto-audit knob is 'daily' or 'hourly'. Keeps the
    scores current, persists a snapshot, and logs each refresh (plus any
    regression) to the SEO activity trail. Single-leader across workers (Redis
    lock) so a multi-worker deploy audits once per tick, not N times. The audit
    is pure/synchronous, so it runs in a thread to avoid blocking the loop."""
    _intervals = {"hourly": 3600, "daily": 86400}
    while True:
        await asyncio.sleep(300)
        heartbeat.record("seo_auto_audit")
        try:
            from server.settings_cache import get_settings
            from server.routes.admin import seo_tools
            s = get_settings()
            if s.get("seo_tools_enabled", "") != "1":
                continue
            interval = _intervals.get(s.get("seo_auto_audit", "off"))
            if not interval:
                continue
            # Due yet? Compare against the last run's timestamp.
            last = s.get("seo_last_audit_at", "")
            if last:
                try:
                    from datetime import datetime
                    age = (utcnow() - datetime.fromisoformat(last)).total_seconds()
                    if age < interval:
                        continue
                except Exception:
                    pass
            if not await asyncio.to_thread(redis_bus.acquire_lock, "seo_auto_audit",
                                           ttl_seconds=interval - 60 if interval > 120 else 60):
                continue
            await asyncio.to_thread(seo_tools.run_auto_audit, source="auto")
        except Exception as e:
            observability.logger.error("SEO auto-audit error: %s", e)


async def _retention_purge_loop():
    """Periodically wipes visitors past the configured data-retention window
    (server/compliance.py), when the operator has turned the policy on.
    Single-leader across workers (Redis lock), same shape as
    _seo_auto_audit_loop; the purge itself is synchronous DB work, so it runs
    in a thread to avoid blocking the loop."""
    while True:
        await asyncio.sleep(300)
        heartbeat.record("retention_purge")
        try:
            cfg = compliance.get_retention_config()
            if not cfg["enabled"]:
                continue
            # Once a day is plenty for a policy measured in days, not hours.
            last = cfg["last_run_at"]
            if last:
                try:
                    from datetime import datetime
                    age = (utcnow() - datetime.fromisoformat(last)).total_seconds()
                    if age < 86400:
                        continue
                except Exception:
                    pass
            if not await asyncio.to_thread(redis_bus.acquire_lock, "retention_purge", ttl_seconds=3600):
                continue
            await asyncio.to_thread(compliance.run_retention_purge)
        except Exception as e:
            observability.logger.error("Retention purge error: %s", e)


async def _email_poll_loop():
    """Polls the configured mailbox for new messages. The Email channel has
    no webhook delivery (see channels/email.py's module docstring), so this
    loop is its only inbound path. Same single-leader pattern as the loops
    above: every worker runs this, but only the lock holder actually polls
    IMAP each tick."""
    while True:
        await asyncio.sleep(30)
        heartbeat.record("email_poll")
        if not email_channel.is_enabled():
            continue
        if not await asyncio.to_thread(redis_bus.acquire_lock, "email_poll", ttl_seconds=60):
            continue
        try:
            await email_channel.poll_inbox()
        except Exception as e:
            observability.logger.error("Email poll error: %s", e)


_EMAIL_BROADCAST_BATCH_SIZE = 10


def _process_email_queue_item(item: EmailQueueItem, job: EmailBroadcastJob) -> None:
    """Sends one recipient's copy of a campaign and records the outcome.
    Plain sync code (blocking SMTP call inside emailer.send()) — the caller
    runs the whole batch off the event loop via asyncio.to_thread."""
    contact = EmailContact.get_or_none(EmailContact.id == item.contact_id)
    if not contact:
        # A contact deleted after being queued (e.g. an unsubscribe-and-erase
        # request) is a permanent, non-retryable outcome for this item.
        EmailQueueItem.update(
            status="failed", error="Contact no longer exists", processed_at=utcnow()
        ).where(EmailQueueItem.id == item.id).execute()
        EmailBroadcastJob.update(failed=EmailBroadcastJob.failed + 1).where(
            EmailBroadcastJob.id == job.id
        ).execute()
        return

    # Personalize on the raw text first, then HTML-escape, so the inserted
    # name is escaped along with the rest of the line and can't inject
    # markup into the e-mail — same rule the old in-request sender used.
    rcpt_subject = emailer.personalize(job.subject, contact.name)
    rcpt_text = emailer.personalize(job.body_text, contact.name)
    rcpt_html = "<p>" + "</p><p>".join(
        html.escape(line) for line in rcpt_text.splitlines() if line.strip()
    ) + "</p>"
    ok, msg = emailer.send(
        contact.email, rcpt_subject, rcpt_html, text=rcpt_text,
        kind="broadcast", category=job.category, sent_by=job.created_by,
        require_verified=True, base_url=emailer.config_base_url(),
    )
    if ok:
        EmailQueueItem.update(status="sent", processed_at=utcnow()).where(
            EmailQueueItem.id == item.id
        ).execute()
        EmailBroadcastJob.update(sent=EmailBroadcastJob.sent + 1).where(
            EmailBroadcastJob.id == job.id
        ).execute()
    elif emailer.is_retryable_send_failure(msg):
        # Left status="pending" on purpose — the rate-limit window this hit
        # rolls forward on its own, so a later tick retries it rather than
        # this being treated as a permanent failure.
        pass
    else:
        EmailQueueItem.update(status="failed", error=msg, processed_at=utcnow()).where(
            EmailQueueItem.id == item.id
        ).execute()
        EmailBroadcastJob.update(failed=EmailBroadcastJob.failed + 1).where(
            EmailBroadcastJob.id == job.id
        ).execute()


def _run_email_broadcast_batch() -> None:
    items = list(
        EmailQueueItem.select(EmailQueueItem, EmailBroadcastJob)
        .join(EmailBroadcastJob)
        .where(EmailQueueItem.status == "pending")
        .order_by(EmailQueueItem.id)
        .limit(_EMAIL_BROADCAST_BATCH_SIZE)
    )
    for item in items:
        _process_email_queue_item(item, item.job)

    # A job's pending count can only ever shrink, so it's safe to just check
    # "any pending items left for this job?" after every batch and flip
    # running -> done the moment the answer is no — no separate completion
    # event/callback needed.
    for job_id in {i.job_id for i in items}:
        still_pending = EmailQueueItem.select().where(
            EmailQueueItem.job == job_id, EmailQueueItem.status == "pending"
        ).exists()
        if not still_pending:
            EmailBroadcastJob.update(status="done").where(EmailBroadcastJob.id == job_id).execute()


async def _email_broadcast_worker_loop():
    """Drains EmailQueueItem rows a small batch at a time — see
    EmailBroadcastJob/EmailQueueItem in database.py and
    routes/admin/email.py's send_broadcast() docstring for why sending a
    campaign moved out of the admin's HTTP request. Same single-leader lock
    pattern as every other loop in this module; a short 5s tick keeps a
    campaign's progress (the admin panel polls GET .../broadcast-jobs/{id})
    feeling responsive without hammering the SMTP server harder than one
    small batch every 5s."""
    while True:
        await asyncio.sleep(5)
        heartbeat.record("email_broadcast_worker")
        if not await asyncio.to_thread(redis_bus.acquire_lock, "email_broadcast_worker", ttl_seconds=30):
            continue
        try:
            if not await asyncio.to_thread(
                lambda: EmailQueueItem.select().where(EmailQueueItem.status == "pending").exists()
            ):
                continue
            await asyncio.to_thread(_run_email_broadcast_batch)
        except Exception as e:
            observability.logger.error("Email broadcast worker error: %s", e)


_DISCORD_LOCK = "discord_gateway"
_DISCORD_LOCK_TTL = 45


async def _discord_gateway_loop():
    """Owns the single persistent Discord Gateway connection (see
    server/discord_channel.py's module docstring for why this channel needs
    one at all). Unlike the short per-tick locks above, this lock guards a
    LONG-HELD exclusive resource, so the holder keeps extending its TTL via
    redis_bus.refresh_lock (acquire_lock would see its own key and wrongly
    concede) — a crashed holder just stops refreshing and the lock expires
    for another worker. Reconnect backoff mirrors ws_backplane's subscriber:
    1s doubling to a 30s cap, reset after a healthy session."""
    from server import discord_channel
    backoff = 1
    holding = False
    try:
        while True:
            heartbeat.record("discord_gateway")
            if not discord_channel.is_enabled():
                if holding:
                    await asyncio.to_thread(redis_bus.release_lock, _DISCORD_LOCK)
                    holding = False
                discord_channel.STATUS["connected"] = False
                await asyncio.sleep(15)
                continue
            if not holding:
                if not await asyncio.to_thread(redis_bus.acquire_lock, _DISCORD_LOCK, ttl_seconds=_DISCORD_LOCK_TTL):
                    await asyncio.sleep(20)
                    continue
                holding = True
            lock_ok = {"v": True}

            async def _refresh() -> bool:
                ok = await asyncio.to_thread(redis_bus.refresh_lock, _DISCORD_LOCK, _DISCORD_LOCK_TTL)
                if not ok:
                    lock_ok["v"] = False
                return ok

            try:
                await discord_channel.run_gateway_once(lock_refresh=_refresh)
                backoff = 1  # clean disconnect (server-requested reconnect etc.)
                if not lock_ok["v"]:
                    # refresh() saw the key gone — another worker may hold it
                    # now, so go back through acquisition instead of assuming.
                    holding = False
                await asyncio.sleep(1)  # never tight-loop reconnects
            except asyncio.CancelledError:
                raise
            except Exception as e:
                discord_channel.STATUS["last_error"] = str(e)[:300]
                observability.logger.warning(
                    "Discord gateway dropped (%s); reconnecting in %ss.", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
                discord_channel.STATUS["connected"] = False
    finally:
        if holding:
            await asyncio.to_thread(redis_bus.release_lock, _DISCORD_LOCK)
