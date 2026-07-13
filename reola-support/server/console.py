"""
Reola Support — terminal live-monitoring & operations console (reola.dev).

A dependency-free operator cockpit you run straight from the project path,
over SSH or in Termux, against the same database the server uses. It is
scoped to Reola Support itself — conversations, the chat, agents, and the
security of those routes — not general host/server metrics.

    python -m server.console                 # live auto-refreshing dashboard
    python -m server.console menu            # interactive command REPL
    python -m server.console status          # one-shot snapshot (scriptable)
    python -m server.console security        # recent security events
    python -m server.console tail            # live-follow security + audit feed
    python -m server.console graph           # message-volume sparkline (24h)
    python -m server.console audit           # recent audit-log entries
    python -m server.console audit-verify    # verify the audit hash chain
    python -m server.console devices         # known login devices per agent
    python -m server.console blacklist       # full blacklist listing (reason/age)
    python -m server.console bruteforce      # per-IP failed-login counts (15m window)
    python -m server.console heartbeats      # last-tick time for every background loop
    python -m server.console sla              # open/assigned conversations breaching SLA
    python -m server.console channels         # per-channel enabled + last-activity status
    python -m server.console visitors         # live visitor presence (needs Redis)
    python -m server.console locked           # accounts currently rate-limited (needs Redis)
    python -m server.console lockdown on|off [reason]  # emergency-lock the whole admin panel
    python -m server.console view <conv_id>  # read one conversation (decrypted)
    python -m server.console ban <ip> [why]  # blacklist an IP   (audited)
    python -m server.console unban <ip>      # remove a blacklist (audited)
    python -m server.console close <conv_id> # close a conversation (audited)
    python -m server.console rotate-key      # rotate the data-encryption key
    python -m server.console control         # full-screen monitoring/control panel

It reads encrypted fields transparently (the ORM decrypts on read), runs
purely on stdlib, and writes every mutating action to the audit log as the
actor "console" so terminal operations are as traceable as panel ones.

Because it's a *separate process* from the API server it sees only what's in
the database/security log — never the server's in-memory WebSocket state — so
"agents online" reflects the persisted Agent.is_online flag.
"""
from __future__ import annotations

import os
import re
import sys
import time
from datetime import datetime, timedelta

from peewee import JOIN

# Allow running as `python server/console.py` too, not only `-m server.console`.
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from server.database import (  # noqa: E402
    database, Agent, Conversation, Message, BlacklistedIP, AuditLog, KnownDevice, Setting,
)
from server import seclog  # noqa: E402
from server import heartbeat  # noqa: E402
from server.clock import utcnow  # noqa: E402

# Product brand shown in the panel chrome, independent of a deployment's
# configurable site name (which a customer may rename).
_BRAND = "Reola Support"
_BRAND_DOMAIN = "reola.dev"

try:
    from server.config import config as _config
    _SITE_NAME = _config.site.name
except Exception:  # pragma: no cover - config is always present in practice
    _SITE_NAME = _BRAND


# ── ANSI styling ──────────────────────────────────────────────────────────────
# Disabled automatically when stdout isn't a TTY (piped/redirected) or when
# NO_COLOR is set, so logs and `| cat` stay clean.
_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if _COLOR else text


def bold(t): return _c("1", t)
def dim(t): return _c("2", t)
def red(t): return _c("31", t)
def green(t): return _c("32", t)
def yellow(t): return _c("33", t)
def cyan(t): return _c("36", t)


def _clear_screen() -> None:
    if _COLOR:
        sys.stdout.write("\x1b[2J\x1b[H")
    else:
        sys.stdout.write("\n" * 2)


# ── DB access ─────────────────────────────────────────────────────────────────

def _connect() -> None:
    # Reuse one connection for the life of the process; SQLite in WAL mode
    # serves cross-process reads fine while the server holds the writer.
    if database.is_closed():
        database.connect(reuse_if_open=True)


def _disconnect() -> None:
    if not database.is_closed():
        database.close()


def _ago(then) -> str:
    """Compact human 'time since' label for a stored UTC timestamp."""
    if not then:
        return "—"
    if isinstance(then, str):
        try:
            then = datetime.fromisoformat(then)
        except ValueError:
            return then
    secs = max(0, int((utcnow() - then).total_seconds()))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


# ── Data snapshots ────────────────────────────────────────────────────────────

def snapshot() -> dict:
    return {
        "agents_online": Agent.select().where(Agent.is_online == True).count(),  # noqa: E712
        "agents_total": Agent.select().where(Agent.is_active == True).count(),  # noqa: E712
        "open": Conversation.select().where(Conversation.status == "open").count(),
        "assigned": Conversation.select().where(Conversation.status == "assigned").count(),
        "closed": Conversation.select().where(Conversation.status == "closed").count(),
        "banned": BlacklistedIP.select().count(),
        "devices": KnownDevice.select().count(),
    }


def recent_conversations(limit: int = 10):
    return list(
        Conversation.select()
        .where(Conversation.status != "closed")
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )


def online_agents():
    return list(Agent.select().where(Agent.is_online == True))  # noqa: E712


def recent_security_events(limit: int = 12) -> list[str]:
    """Tail the security log (Fail2ban-style AUTH_FAIL / AUTH_OK / NEW_DEVICE)."""
    path = seclog._LOG_PATH
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    return [ln.rstrip("\n") for ln in lines[-limit:]]


def recent_audit(limit: int = 12):
    return list(AuditLog.select().order_by(AuditLog.created_at.desc()).limit(limit))


def known_devices(limit: int = 20):
    return list(
        KnownDevice.select(KnownDevice, Agent)
        .join(Agent)
        .order_by(KnownDevice.last_seen.desc())
        .limit(limit)
    )


def list_blacklist(limit: int = 100):
    return list(
        BlacklistedIP.select(BlacklistedIP, Agent)
        .join(Agent, JOIN.LEFT_OUTER)
        .order_by(BlacklistedIP.created_at.desc())
        .limit(limit)
    )


_AUTH_FAIL_RE = re.compile(r"^(\S+ \S+) AUTH_FAIL ip=(\S+) user=(\S+)")


def brute_force_summary(minutes: int = 15, limit: int = 20) -> list[dict]:
    """Per-IP AUTH_FAIL counts within the trailing `minutes`, worst first.

    Parses security.log rather than querying the DB — failed logins aren't
    persisted anywhere else (they're intentionally not, to keep the DB free
    of raw brute-force noise), so the log file is the only record. Flags
    `over_threshold` using the same config.rate_limits.login_max_attempts
    the live login-lockout in auth.py already enforces, so this view names
    exactly the IPs auth.py would currently be rate-limiting or about to."""
    try:
        threshold = _config.rate_limits.login_max_attempts
    except Exception:  # pragma: no cover - config always present in practice
        threshold = 5
    cutoff = utcnow() - timedelta(minutes=minutes)
    counts: dict[str, int] = {}
    last_user: dict[str, str] = {}
    try:
        with open(seclog._LOG_PATH, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    for ln in lines:
        m = _AUTH_FAIL_RE.match(ln)
        if not m:
            continue
        ts_raw, ip, user = m.groups()
        try:
            ts = datetime.strptime(ts_raw, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts < cutoff:
            continue
        counts[ip] = counts.get(ip, 0) + 1
        last_user[ip] = user
    rows = [
        {"ip": ip, "count": c, "user": last_user[ip], "over_threshold": c >= threshold}
        for ip, c in counts.items()
    ]
    rows.sort(key=lambda r: r["count"], reverse=True)
    return rows[:limit]


_KEY_ROTATION_SETTING = "key_rotation_last_at"


def set_key_rotation_timestamp() -> None:
    now = utcnow().isoformat()
    (Setting.insert(key=_KEY_ROTATION_SETTING, value=now, updated_at=utcnow())
     .on_conflict(conflict_target=[Setting.key], update={Setting.value: now, Setting.updated_at: utcnow()})
     .execute())


def key_rotation_last_at():
    row = Setting.get_or_none(Setting.key == _KEY_ROTATION_SETTING)
    if not row or not row.value:
        return None
    try:
        return datetime.fromisoformat(row.value)
    except ValueError:
        return None


def sla_breaches(limit: int = 30) -> list[dict]:
    """Open/assigned conversations currently breached or at-risk against
    their matched SLA policy — a live computation (server/sla.py), not a
    stored flag, so this always reflects reality even between background
    loop ticks."""
    from server import sla
    convs = (
        Conversation.select()
        .where(Conversation.status.in_(["open", "assigned"]))
        .order_by(Conversation.created_at)
    )
    out = []
    for c in convs:
        status = sla.compute_sla_status(c)
        if status and status["overall"] in ("breached", "at_risk"):
            out.append({"conversation": c, "status": status})
    out.sort(key=lambda r: 0 if r["status"]["overall"] == "breached" else 1)
    return out[:limit]


def channels_status() -> list[dict]:
    """Per-channel enabled/disabled state plus the most recent conversation
    activity seen on it. Webhook-driven channels (Telegram/WhatsApp/etc.)
    have no persistent "last received" timestamp of their own, so the most
    recent Conversation row for that channel is the honest proxy; the two
    channels with a background loop (email, discord) also show that loop's
    heartbeat, which is a stronger "still alive" signal than activity alone
    (a channel can be enabled and idle with no visitors, which isn't a
    problem — a loop that's stopped ticking is)."""
    from server.channels import registry
    beats = heartbeat.all_heartbeats()
    _LOOP_FOR_CHANNEL = {"email": "email_poll", "discord": "discord_gateway"}
    out = []
    for adapter in registry.all_adapters():
        key = adapter.channel_key
        try:
            enabled = adapter.is_enabled()
        except Exception:
            enabled = False
        last_conv = (
            Conversation.select(Conversation.updated_at)
            .where(Conversation.channel == key)
            .order_by(Conversation.updated_at.desc())
            .first()
        )
        loop_name = _LOOP_FOR_CHANNEL.get(key)
        out.append({
            "key": key,
            "enabled": enabled,
            "last_activity": last_conv.updated_at if last_conv else None,
            "loop_last_tick": beats.get(loop_name) if loop_name else None,
        })
    return out


def live_visitors() -> dict:
    """Cross-process live visitor presence. Only available when Redis is
    configured (server/ws_presence.py) — plain in-memory WebSocket state
    lives inside the running server's own process and a separate console
    process has no way to reach it, same limitation ws_presence.py itself
    documents for the multi-worker case."""
    from server import ws_presence, redis_bus
    if not ws_presence.active():
        return {"available": False, "count": 0, "visitors": []}
    client = redis_bus.get_client()
    if client is None:
        return {"available": False, "count": 0, "visitors": []}
    try:
        members = client.zrange(ws_presence._VISITORS_KEY, 0, -1)
        ids = sorted({ws_presence._id_of(m) for m in members})
        return {"available": True, "count": len(ids), "visitors": ids}
    except Exception:
        return {"available": False, "count": 0, "visitors": []}


def locked_accounts(limit: int = 50) -> dict:
    """Currently rate-limited login IP+username pairs, straight from the
    Redis keys server/auth.py's login lockout itself writes and checks —
    the authoritative "is this actually being rejected right now" answer,
    complementing brute_force_summary()'s log-based heuristic. Only
    available when Redis-backed rate limiting is active; the in-memory
    fallback auth.py uses otherwise lives in the server process and isn't
    reachable from here, exactly like live_visitors()."""
    from server import redis_bus
    client = redis_bus.get_client()
    if client is None:
        return {"available": False, "rows": []}
    try:
        threshold = _config.rate_limits.login_max_attempts
    except Exception:
        threshold = 5
    rows = []
    try:
        for key in client.scan_iter(match="login_fail:*", count=100):
            key_s = key.decode("utf-8", "replace") if isinstance(key, bytes) else key
            count = client.zcard(key_s)
            if count < threshold:
                continue
            ttl = client.pttl(key_s)
            rest = key_s[len("login_fail:"):]
            ip, _, user = rest.partition("\x00")
            rows.append({
                "ip": ip, "user": user, "count": count,
                "retry_after_seconds": max(0, ttl // 1000) if ttl and ttl > 0 else 0,
            })
    except Exception:
        return {"available": False, "rows": []}
    rows.sort(key=lambda r: r["count"], reverse=True)
    return {"available": True, "rows": rows[:limit]}


_SPARK = "▁▂▃▄▅▆▇█"


def _sparkline(values: list[int]) -> str:
    hi = max(values) if values else 0
    if hi <= 0:
        return _SPARK[0] * len(values)
    step = len(_SPARK) - 1
    return "".join(_SPARK[min(step, round(v / hi * step))] for v in values)


def message_volume(hours: int = 24) -> list[int]:
    """Message count per hour for the last `hours`, oldest bucket first."""
    now = utcnow()
    since = now - timedelta(hours=hours)
    buckets = [0] * hours
    for m in Message.select(Message.created_at).where(Message.created_at >= since):
        ts = m.created_at
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except ValueError:
                continue
        idx = int((now - ts).total_seconds() // 3600)
        if 0 <= idx < hours:
            buckets[hours - 1 - idx] += 1
    return buckets


# ── Renderers ─────────────────────────────────────────────────────────────────

def _hr() -> str:
    return dim("─" * 64)


def render_header() -> str:
    now = utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    site = f"  {dim('·')}  {dim(_SITE_NAME)}" if _SITE_NAME and _SITE_NAME != _BRAND else ""
    return (
        f"{bold(cyan('● ' + _BRAND))} {dim(_BRAND_DOMAIN)}  "
        f"{bold('Operator Console')}{site}   {dim(now)}"
    )


def render_status(s: dict) -> str:
    online = green(str(s["agents_online"])) if s["agents_online"] else red("0")
    open_c = yellow(str(s["open"])) if s["open"] else dim("0")
    lines = [
        f"  Agents online : {online}{dim('/' + str(s['agents_total']))}"
        f"      Banned : {s['banned']}      Known devices : {s['devices']}",
        f"  Conversations : {open_c} open   {s['assigned']} assigned   "
        f"{dim(str(s['closed']) + ' closed')}",
    ]
    return "\n".join(lines)


def render_conversations(convs) -> str:
    if not convs:
        return dim("  (no active conversations)")
    rows = [dim("  #id    status     visitor                  ip                upd")]
    for c in convs:
        status = (
            yellow(c.status.ljust(9)) if c.status == "open"
            else green(c.status.ljust(9))
        )
        name = (c.visitor_name or "Visitor")[:22].ljust(22)
        ip = (c.ip_address or "—")[:15].ljust(15)
        rows.append(f"  {str(c.id).ljust(5)}  {status}  {name}  {ip}  {_ago(c.updated_at)}")
    return "\n".join(rows)


def render_agents(agents) -> str:
    if not agents:
        return dim("  (no agents online)")
    names = ", ".join(green(a.display_name or a.username) for a in agents)
    return "  " + names


def render_security(events) -> str:
    if not events:
        return dim("  (no security events logged yet)")
    out = []
    for ln in events:
        if "AUTH_FAIL" in ln:
            out.append("  " + red(ln))
        elif "NEW_DEVICE" in ln:
            out.append("  " + yellow(ln))
        else:
            out.append("  " + dim(ln))
    return "\n".join(out)


def render_audit(entries) -> str:
    if not entries:
        return dim("  (audit log empty)")
    rows = []
    for e in entries:
        who = (e.agent_name or "System")[:14].ljust(14)
        action = (e.action or "")[:22].ljust(22)
        rows.append(f"  {dim(_ago(e.created_at).rjust(4))}  {cyan(who)}  {action}")
    return "\n".join(rows)


def render_devices(devices) -> str:
    if not devices:
        return dim("  (no login devices recorded yet)")
    rows = [dim("  agent           fp           logins  last   ip")]
    for d in devices:
        who = (d.agent.username if d.agent else "?")[:14].ljust(14)
        fp = (d.fingerprint or "")[:10].ljust(10)
        ip = (d.ip_address or "—")[:15]
        rows.append(
            f"  {who}  {dim(fp)}  {str(d.login_count).rjust(5)}  "
            f"{_ago(d.last_seen).rjust(4)}  {ip}"
        )
    return "\n".join(rows)


def render_blacklist(rows) -> str:
    if not rows:
        return dim("  (blacklist is empty)")
    out = [dim("  ip/visitor              kind     by              reason               age")]
    for b in rows:
        ip = (b.ip or "")[:22].ljust(22)
        kind = (b.kind or "ip")[:7].ljust(7)
        by = (b.blocked_by.username if b.blocked_by else "—")[:14].ljust(14)
        reason = (b.reason or "—")[:20].ljust(20)
        out.append(f"  {red(ip)}  {kind}  {dim(by)}  {reason}  {_ago(b.created_at)}")
    return "\n".join(out)


def render_bruteforce(rows) -> str:
    if not rows:
        return dim("  (no failed logins in this window)")
    out = [dim("  ip                     fails  last user           status")]
    for r in rows:
        ip = r["ip"][:22].ljust(22)
        count = str(r["count"]).rjust(5)
        user = r["user"][:18].ljust(18)
        status = red("OVER THRESHOLD") if r["over_threshold"] else yellow("watching")
        out.append(f"  {ip}  {count}  {user}  {status}")
    return "\n".join(out)


def render_heartbeats() -> str:
    beats = heartbeat.all_heartbeats()
    if not beats:
        return dim("  (no heartbeats recorded yet — server may still be starting)")
    out = [dim("  loop                          last tick")]
    for name in sorted(beats):
        age = _ago(beats[name])
        try:
            stale = (utcnow() - beats[name]).total_seconds() > 600
        except Exception:
            stale = False
        label = red(age.rjust(4) + " STALE") if stale else green(age.rjust(4))
        out.append(f"  {name[:28].ljust(28)}  {label}")
    return "\n".join(out)


def render_sla(rows) -> str:
    if not rows:
        return dim("  (no SLA breaches or at-risk conversations)")
    out = [dim("  #id    policy               overall     age")]
    for r in rows:
        c, s = r["conversation"], r["status"]
        overall = red(s["overall"].ljust(11)) if s["overall"] == "breached" else yellow(s["overall"].ljust(11))
        name = (s["policy_name"] or "—")[:20].ljust(20)
        out.append(f"  {str(c.id).ljust(5)}  {name} {overall} {_ago(c.created_at)}")
    return "\n".join(out)


def render_channels(rows) -> str:
    if not rows:
        return dim("  (no channels registered)")
    out = [dim("  channel      enabled  last activity   loop last tick")]
    for r in rows:
        enabled = green("yes") if r["enabled"] else dim("no ")
        activity = _ago(r["last_activity"]) if r["last_activity"] else dim("—")
        tick = _ago(r["loop_last_tick"]) if r["loop_last_tick"] else dim("—")
        out.append(f"  {r['key'][:12].ljust(12)} {enabled}      {activity:<15} {tick}")
    return "\n".join(out)


def render_visitors(data: dict) -> str:
    if not data["available"]:
        return dim("  (live visitor presence needs Redis — not configured/reachable)")
    if not data["visitors"]:
        return dim("  (no visitors currently online)")
    lines = [f"  {data['count']} online"]
    for vid in data["visitors"][:40]:
        lines.append(f"  {vid}")
    return "\n".join(lines)


def render_locked(data: dict) -> str:
    if not data["available"]:
        return dim("  (Redis-backed login rate limiting not configured/reachable)")
    if not data["rows"]:
        return dim("  (no accounts currently locked out)")
    out = [dim("  ip                     user                 fails  retry-after")]
    for r in data["rows"]:
        out.append(
            f"  {r['ip'][:22].ljust(22)} {r['user'][:20].ljust(20)} "
            f"{str(r['count']).rjust(5)}  {r['retry_after_seconds']}s"
        )
    return "\n".join(out)


def render_lockdown_status() -> str:
    from server import admin_lockdown
    s = admin_lockdown.status()
    if not s["locked"]:
        return green("  admin panel is not locked")
    return red(f"  ADMIN PANEL LOCKED since {s['since']}  reason: {s['reason'] or '—'}  by: {s['by']}")


def render_graph(hours: int = 24) -> str:
    vol = message_volume(hours)
    total = sum(vol)
    peak = max(vol) if vol else 0
    spark = _sparkline(vol)
    spark = green(spark) if total else dim(spark)
    return (
        f"  {bold('Messages / hour')}  {dim('(last ' + str(hours) + 'h)')}\n"
        f"  {spark}\n"
        f"  {dim(f'total {total}   peak {peak}/h   now →')}"
    )


def render_audit_verify() -> str:
    from server import audit_chain
    r = audit_chain.verify()
    head = bold("Audit chain")
    if r["ok"]:
        status = green(f"✔ intact — {r['checked']} entries verified")
    else:
        ids = ", ".join("#" + str(i) for i in r["broken"][:20])
        status = red(f"✗ TAMPERED — {len(r['broken'])} broken: {ids}")
    legacy = dim(f"   ({r['legacy']} legacy unhashed)") if r["legacy"] else ""
    return f"  {head}: {status}{legacy}"


def render_dashboard() -> str:
    parts = [
        render_header(),
        _hr(),
        render_status(snapshot()),
        "",
        bold("  Active conversations"),
        render_conversations(recent_conversations()),
        "",
        bold("  Agents online"),
        render_agents(online_agents()),
        "",
        bold("  Security events"),
        render_security(recent_security_events(8)),
        "",
        f"  {dim('Messages/h (24h)')}  {_sparkline(message_volume(24))}",
        _hr(),
    ]
    return "\n".join(parts)


# ── Operations (audited) ──────────────────────────────────────────────────────

def _audit(action: str, target_type: str = "", target_id=None, details: str = "") -> None:
    try:
        AuditLog.create(
            agent_name="console", action=action,
            target_type=target_type, target_id=target_id, details=details,
        )
    except Exception:
        pass


def op_ban(ip: str, reason: str = "") -> str:
    ip = (ip or "").strip()
    if not ip:
        return red("ban: an IP/visitor id is required")
    existing = BlacklistedIP.get_or_none(BlacklistedIP.ip == ip)
    if existing:
        return yellow(f"{ip} is already blacklisted")
    BlacklistedIP.create(ip=ip, kind="ip", reason=(reason or "via console")[:256])
    _audit("ban_ip", "ip", details=f"{ip} ({reason or 'via console'})")
    return green(f"blacklisted {ip}")


def op_unban(ip: str) -> str:
    ip = (ip or "").strip()
    removed = BlacklistedIP.delete().where(BlacklistedIP.ip == ip).execute()
    if not removed:
        return yellow(f"{ip} was not blacklisted")
    _audit("unban_ip", "ip", details=ip)
    return green(f"removed blacklist for {ip}")


def op_close(conv_id) -> str:
    conv = Conversation.get_or_none(Conversation.id == _to_int(conv_id))
    if not conv:
        return red(f"no conversation #{conv_id}")
    if conv.status == "closed":
        return yellow(f"#{conv.id} is already closed")
    conv.status = "closed"
    conv.closed_at = utcnow()
    conv.updated_at = utcnow()
    conv.save()
    _audit("close_conversation", "conversation", conv.id, "closed via console")
    return green(f"closed conversation #{conv.id}")


def op_lockdown(on: bool, reason: str = "") -> str:
    """Toggle the emergency full lockdown of the web admin panel
    (server/admin_lockdown.py) — every /api/admin/* request, login
    included, is rejected while this is on. Only reversible from here."""
    from server import admin_lockdown
    if on and admin_lockdown.is_locked():
        return yellow("admin panel is already locked")
    if not on and not admin_lockdown.is_locked():
        return yellow("admin panel is not locked")
    admin_lockdown.set_lockdown(on, reason=reason, by="console")
    if on:
        _audit("admin_lockdown_on", "system", details=reason or "via console")
        return red("ADMIN PANEL LOCKED — web login and all /api/admin/* requests are now rejected")
    _audit("admin_lockdown_off", "system", details="via console")
    return green("admin panel unlocked")


def op_view(conv_id, msg_limit: int = 30) -> str:
    conv = Conversation.get_or_none(Conversation.id == _to_int(conv_id))
    if not conv:
        return red(f"no conversation #{conv_id}")
    msgs = list(
        Message.select().where(Message.conversation == conv.id)
        .order_by(Message.created_at).limit(msg_limit)
    )
    head = (
        f"{bold('#' + str(conv.id))}  {conv.visitor_name or 'Visitor'}  "
        f"{dim('<' + (conv.visitor_email or '—') + '>')}\n"
        f"  status={conv.status}  ip={conv.ip_address or '—'}  "
        f"country={conv.country or '—'}  channel={conv.channel}\n{_hr()}"
    )
    if not msgs:
        return head + "\n" + dim("  (no messages)")
    body = []
    for m in msgs:
        sender = (m.sender_type or "?").lower()
        tag = green(sender) if sender == "agent" else cyan(sender)
        body.append(f"  {dim(_ago(m.created_at).rjust(4))} {tag}: {m.content}")
    return head + "\n" + "\n".join(body)


def _to_int(v) -> int:
    try:
        return int(str(v).lstrip("#"))
    except (ValueError, TypeError):
        return -1


# ── Live dashboard loop ───────────────────────────────────────────────────────

def run_dashboard(interval: float = 3.0) -> int:
    _connect()
    try:
        while True:
            _clear_screen()
            sys.stdout.write(render_dashboard())
            sys.stdout.write(
                "\n" + dim(f"  refreshing every {interval:g}s — Ctrl-C to quit, "
                           "`menu` for actions\n")
            )
            sys.stdout.flush()
            time.sleep(interval)
    except KeyboardInterrupt:
        sys.stdout.write("\n" + dim("bye.\n"))
        return 0
    finally:
        _disconnect()


def _color_security_line(ln: str) -> str:
    if "AUTH_FAIL" in ln:
        return red(ln)
    if "NEW_DEVICE" in ln:
        return yellow(ln)
    return dim(ln)


def run_tail(interval: float = 1.0) -> int:
    """Live-follow new security-log lines and new audit entries until Ctrl-C —
    a `tail -f` scoped to Reola Support's own auth/audit activity."""
    _connect()
    print(render_header())
    print(dim("following security + audit feed — Ctrl-C to quit"))
    print(_hr())
    fh = None
    try:
        fh = open(seclog._LOG_PATH, "r", encoding="utf-8", errors="replace")
        fh.seek(0, 2)  # only show lines written from now on
    except OSError:
        fh = None
    last = AuditLog.select(AuditLog.id).order_by(AuditLog.id.desc()).first()
    last_audit_id = last.id if last else 0
    try:
        while True:
            if fh is not None:
                for line in iter(fh.readline, ""):
                    print("  " + _color_security_line(line.rstrip()))
            for e in (AuditLog.select()
                      .where(AuditLog.id > last_audit_id)
                      .order_by(AuditLog.id)):
                last_audit_id = e.id
                who = cyan(e.agent_name or "System")
                detail = dim(e.details or "")
                print(f"  {dim('AUDIT')} {who} {e.action} {detail}".rstrip())
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n" + dim("bye."))
        return 0
    finally:
        if fh:
            fh.close()
        _disconnect()


def run_rotate_key() -> int:
    """Rotate the data-encryption key, re-encrypting all encrypted columns.

    Reads the secrets from DATA_ENCRYPTION_KEY_OLD / DATA_ENCRYPTION_KEY_NEW,
    or prompts for them on a TTY, so they never land in argv / shell history.
    Runs a dry-run first and (interactively) asks before committing."""
    import getpass
    from server import key_rotation

    old = os.environ.get("DATA_ENCRYPTION_KEY_OLD", "")
    new = os.environ.get("DATA_ENCRYPTION_KEY_NEW", "")
    if (not old or not new) and sys.stdin.isatty():
        try:
            old = old or getpass.getpass("Old data-encryption key: ")
            new = new or getpass.getpass("New data-encryption key: ")
        except (EOFError, KeyboardInterrupt):
            return 1
    if not old or not new:
        print(red("set DATA_ENCRYPTION_KEY_OLD and DATA_ENCRYPTION_KEY_NEW (or run on a TTY)"))
        return 2
    if old == new:
        print(yellow("old and new keys are identical — nothing to rotate"))
        return 2

    _connect()
    try:
        preview = key_rotation.rotate(old, new, dry_run=True)
        if preview["errors"]:
            for e in preview["errors"][:10]:
                print(red("  ! " + e))
            print(red("aborting — the old key cannot decrypt some values; fix before rotating"))
            return 1
        print(dim(f"will re-encrypt {preview['reencrypted']} of {preview['scanned']} value(s)"))
        if sys.stdin.isatty() and not _confirm("proceed with rotation?"):
            print(dim("cancelled."))
            return 0
        result = key_rotation.rotate(old, new)
        _audit("rotate_encryption_key", "system",
               details=f"re-encrypted {result['reencrypted']} value(s) via console")
        set_key_rotation_timestamp()
        print(green(f"rotated — re-encrypted {result['reencrypted']} value(s)."))
        print(dim("next: set DATA_ENCRYPTION_KEY to the new secret, keep the old in "
                  "DATA_ENCRYPTION_KEYS_OLD until verified, then restart."))
        return 0
    finally:
        _disconnect()


# ── Interactive REPL ──────────────────────────────────────────────────────────

_MENU_HELP = """commands:
  status                 refresh the snapshot
  convs                  list active conversations
  agents                 list online agents
  security               recent security events
  graph                  message-volume sparkline (24h)
  audit                  recent audit entries
  audit-verify           verify the audit hash chain
  devices                known login devices
  blacklist              full blacklist listing (reason/age)
  bruteforce             per-IP failed-login counts (15m window)
  heartbeats             last-tick time for every background loop
  sla                    conversations breaching/at-risk on SLA
  channels               per-channel enabled + last-activity status
  visitors               live visitor presence (needs Redis)
  locked                 accounts currently rate-limited (needs Redis)
  lockdown on|off [why]  emergency-lock/unlock the whole admin panel (audited)
  view <id>              read a conversation (decrypted)
  ban <ip> [reason]      blacklist an IP            (audited)
  unban <ip>             remove a blacklist         (audited)
  close <id>             close a conversation       (audited)
  rotate-key             rotate the data-encryption key
  help                   this list
  quit / exit            leave"""


def _confirm(prompt: str) -> bool:
    try:
        return input(yellow(prompt + " [y/N] ")).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def run_menu() -> int:
    _connect()
    print(render_dashboard())
    print(dim("type `help` for commands."))
    try:
        while True:
            try:
                raw = input(bold(cyan("talk> "))).strip()
            except EOFError:
                break
            if not raw:
                continue
            parts = raw.split()
            cmd, args = parts[0].lower(), parts[1:]
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd in ("help", "?"):
                print(_MENU_HELP)
            elif cmd == "status":
                print(render_status(snapshot()))
            elif cmd in ("convs", "conversations"):
                print(render_conversations(recent_conversations(20)))
            elif cmd == "agents":
                print(render_agents(online_agents()))
            elif cmd == "security":
                print(render_security(recent_security_events(20)))
            elif cmd == "graph":
                print(render_graph())
            elif cmd == "audit":
                print(render_audit(recent_audit(20)))
            elif cmd in ("audit-verify", "verify"):
                print(render_audit_verify())
            elif cmd == "devices":
                print(render_devices(known_devices()))
            elif cmd == "blacklist":
                print(render_blacklist(list_blacklist()))
            elif cmd == "bruteforce":
                print(render_bruteforce(brute_force_summary()))
            elif cmd == "heartbeats":
                print(render_heartbeats())
            elif cmd == "sla":
                print(render_sla(sla_breaches()))
            elif cmd == "channels":
                print(render_channels(channels_status()))
            elif cmd == "visitors":
                print(render_visitors(live_visitors()))
            elif cmd == "locked":
                print(render_locked(locked_accounts()))
            elif cmd == "lockdown" and args:
                sub = args[0].lower()
                if sub == "on":
                    print(op_lockdown(True, " ".join(args[1:])))
                elif sub == "off":
                    print(op_lockdown(False))
                elif sub == "status":
                    print(render_lockdown_status())
                else:
                    print(red("lockdown: expected on|off|status"))
            elif cmd == "view" and args:
                print(op_view(args[0]))
            elif cmd == "ban" and args:
                if _confirm(f"blacklist {args[0]}?"):
                    print(op_ban(args[0], " ".join(args[1:])))
            elif cmd == "unban" and args:
                print(op_unban(args[0]))
            elif cmd == "close" and args:
                if _confirm(f"close conversation #{args[0]}?"):
                    print(op_close(args[0]))
            elif cmd in ("rotate-key", "rotate-keys"):
                run_rotate_key()
            else:
                print(red(f"unknown command: {raw}  (try `help`)"))
    except KeyboardInterrupt:
        pass
    finally:
        _disconnect()
    print(dim("bye."))
    return 0


# ── One-shot subcommands & arg dispatch ───────────────────────────────────────

def _run_oneshot(argv: list[str]) -> int:
    cmd = argv[0]
    rest = argv[1:]
    _connect()
    try:
        if cmd == "status":
            print(render_header())
            print(render_status(snapshot()))
        elif cmd in ("convs", "conversations"):
            print(render_conversations(recent_conversations(20)))
        elif cmd == "agents":
            print(render_agents(online_agents()))
        elif cmd == "security":
            print(render_security(recent_security_events(20)))
        elif cmd == "graph":
            print(render_graph())
        elif cmd == "audit":
            print(render_audit(recent_audit(20)))
        elif cmd in ("audit-verify", "verify-audit"):
            print(render_audit_verify())
        elif cmd == "devices":
            print(render_devices(known_devices()))
        elif cmd == "blacklist":
            print(render_blacklist(list_blacklist()))
        elif cmd == "bruteforce":
            print(render_bruteforce(brute_force_summary()))
        elif cmd == "heartbeats":
            print(render_heartbeats())
        elif cmd == "sla":
            print(render_sla(sla_breaches()))
        elif cmd == "channels":
            print(render_channels(channels_status()))
        elif cmd == "visitors":
            print(render_visitors(live_visitors()))
        elif cmd == "locked":
            print(render_locked(locked_accounts()))
        elif cmd == "lockdown" and rest:
            sub = rest[0].lower()
            if sub == "on":
                print(op_lockdown(True, " ".join(rest[1:])))
            elif sub == "off":
                print(op_lockdown(False))
            elif sub == "status":
                print(render_lockdown_status())
            else:
                print(red("lockdown: expected on|off|status"))
        elif cmd == "view" and rest:
            print(op_view(rest[0]))
        elif cmd == "ban" and rest:
            print(op_ban(rest[0], " ".join(rest[1:])))
        elif cmd == "unban" and rest:
            print(op_unban(rest[0]))
        elif cmd == "close" and rest:
            print(op_close(rest[0]))
        else:
            print(__doc__)
            return 2
        return 0
    finally:
        _disconnect()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("dashboard", "watch", "live"):
        interval = 3.0
        if len(argv) > 1:
            try:
                interval = max(0.5, float(argv[1]))
            except ValueError:
                pass
        return run_dashboard(interval)
    if argv[0] in ("menu", "repl", "i"):
        return run_menu()
    if argv[0] in ("tail", "follow"):
        return run_tail()
    if argv[0] in ("control", "cmc", "panel"):
        from server.console_tui import run_control_panel
        return run_control_panel()
    if argv[0] in ("rotate-key", "rotate-keys"):
        return run_rotate_key()
    if argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    return _run_oneshot(argv)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        # Output was piped into something that closed early (e.g. `| head`).
        # Exit quietly instead of dumping a traceback.
        try:
            sys.stdout.close()
        except Exception:
            pass
        raise SystemExit(0)
