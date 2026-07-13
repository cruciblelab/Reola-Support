"""
Reola Support — Central Monitoring, Control and Management panel.

A full-screen, split-pane operator cockpit built on `curses` (stdlib, no new
dependency — same "runs purely on stdlib" principle console.py already
follows). Where console.py is a scriptable one-shot/REPL tool, this is its
live, keyboard-driven sibling: a left sidebar of sections switched with
number keys, an auto-refreshing main pane per section, and a `:`-prefixed
command line for the same audited mutating ops console.py's REPL exposes
(ban/unban/close/view) — so nothing here is a second, divergent code path,
it's the existing console.py data/operation functions with a different
front end.

    python -m server.console control      # launch this panel

Every section is backed by data that genuinely already exists elsewhere in
the app (the DB, security.log, the Prometheus /metrics endpoint, the backup
snapshot directory, and the heartbeat table) — nothing here is synthesized.
Performance figures are only available if
`prometheus_client` is installed and the server process is reachable at
127.0.0.1:<server.port>; the panel says so plainly rather than fabricating
numbers.
"""
from __future__ import annotations

import curses
import getpass
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timedelta

from server import console
from server import heartbeat
from server import console_password
from server.clock import utcnow

_REFRESH_SECONDS = 2.0


# ── Section data/rendering ────────────────────────────────────────────────────

def _fetch_metrics_text(timeout: float = 1.5) -> str | None:
    """Best-effort scrape of this same host's own /metrics endpoint.

    Not a general Prometheus client — just enough parsing of the plain-text
    exposition format to pull out the handful of counters/gauges the panel
    cares about, in-process, with no new dependency."""
    try:
        port = console._config.server.port
    except Exception:
        port = 8000
    url = f"http://127.0.0.1:{port}/metrics"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _metric_lines(text: str, name: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith(name + "{") or ln.startswith(name + " ")]


def section_overview() -> list[tuple[str, str]]:
    s = console.snapshot()
    lines: list[tuple[str, str]] = []
    online_style = "good" if s["agents_online"] else "bad"
    lines.append((f"Agents online : {s['agents_online']}/{s['agents_total']}   "
                   f"Banned : {s['banned']}   Known devices : {s['devices']}", online_style))
    open_style = "warn" if s["open"] else "dim"
    lines.append((f"Conversations : {s['open']} open   {s['assigned']} assigned   "
                   f"{s['closed']} closed", open_style))
    lines.append(("", "dim"))
    lines.append(("Active conversations:", "head"))
    convs = console.recent_conversations(15)
    if not convs:
        lines.append(("  (no active conversations)", "dim"))
    for c in convs:
        name = (c.visitor_name or "Visitor")[:22].ljust(22)
        ip = (c.ip_address or "—")[:15].ljust(15)
        lines.append((f"  #{str(c.id).ljust(5)} {c.status.ljust(9)} {name} {ip} "
                       f"{console._ago(c.updated_at)}", "warn" if c.status == "open" else "dim"))
    lines.append(("", "dim"))
    lines.append(("Messages/hour (24h):", "head"))
    vol = console.message_volume(24)
    lines.append((f"  {console._sparkline(vol)}   total {sum(vol)}  peak {max(vol) if vol else 0}/h", "good"))
    return lines


def section_security() -> list[tuple[str, str]]:
    events = console.recent_security_events(40)
    if not events:
        return [("(no security events logged yet)", "dim")]
    out = []
    for ln in events:
        style = "bad" if "AUTH_FAIL" in ln else ("warn" if "NEW_DEVICE" in ln else "dim")
        out.append((ln, style))
    return out


def section_blacklist() -> list[tuple[str, str]]:
    rows = console.list_blacklist(200)
    if not rows:
        return [("(blacklist is empty)", "dim")]
    out = [("ip/visitor              kind     by              reason               age", "head")]
    for b in rows:
        ip = (b.ip or "")[:22].ljust(22)
        kind = (b.kind or "ip")[:7].ljust(7)
        by = (b.blocked_by.username if b.blocked_by else "—")[:14].ljust(14)
        reason = (b.reason or "—")[:20].ljust(20)
        out.append((f"{ip} {kind}  {by} {reason} {console._ago(b.created_at)}", "bad"))
    return out


def section_bruteforce() -> list[tuple[str, str]]:
    rows = console.brute_force_summary(minutes=15, limit=50)
    if not rows:
        return [("(no failed logins in the last 15 minutes)", "dim")]
    out = [("ip                     fails  last user           status", "head")]
    for r in rows:
        style = "bad" if r["over_threshold"] else "warn"
        status = "OVER THRESHOLD" if r["over_threshold"] else "watching"
        out.append((f"{r['ip'][:22].ljust(22)} {str(r['count']).rjust(5)}  "
                     f"{r['user'][:18].ljust(18)}  {status}", style))
    return out


def section_devices() -> list[tuple[str, str]]:
    devices = console.known_devices(40)
    if not devices:
        return [("(no login devices recorded yet)", "dim")]
    out = [("agent           fp           logins  last   ip", "head")]
    for d in devices:
        who = (d.agent.username if d.agent else "?")[:14].ljust(14)
        fp = (d.fingerprint or "")[:10].ljust(10)
        ip = (d.ip_address or "—")[:15]
        out.append((f"{who} {fp}  {str(d.login_count).rjust(5)}  "
                     f"{console._ago(d.last_seen).rjust(4)}  {ip}", "dim"))
    return out


def section_audit() -> list[tuple[str, str]]:
    from server import audit_chain
    out: list[tuple[str, str]] = []
    try:
        r = audit_chain.verify()
        if r["ok"]:
            out.append((f"chain: intact — {r['checked']} entries verified", "good"))
        else:
            ids = ", ".join("#" + str(i) for i in r["broken"][:20])
            out.append((f"chain: TAMPERED — {len(r['broken'])} broken: {ids}", "bad"))
    except Exception as e:  # pragma: no cover - defensive
        out.append((f"chain verification unavailable: {e}", "dim"))
    out.append(("", "dim"))
    entries = console.recent_audit(40)
    if not entries:
        out.append(("(audit log empty)", "dim"))
    for e in entries:
        who = (e.agent_name or "System")[:14].ljust(14)
        action = (e.action or "")[:22].ljust(22)
        out.append((f"{console._ago(e.created_at).rjust(4)}  {who}  {action}  {e.details or ''}", "dim"))
    return out


def section_performance() -> list[tuple[str, str]]:
    text = _fetch_metrics_text()
    if text is None:
        return [
            ("Prometheus metrics unavailable.", "bad"),
            ("Either prometheus_client isn't installed, the server isn't", "dim"),
            ("reachable at 127.0.0.1:<port>, or /metrics is disabled.", "dim"),
        ]
    out: list[tuple[str, str]] = [("HTTP requests (reola_support_http_requests_total):", "head")]
    req_lines = _metric_lines(text, "reola_support_http_requests_total")
    if not req_lines:
        out.append(("  (no requests recorded yet)", "dim"))
    for ln in sorted(req_lines)[:20]:
        out.append(("  " + ln, "dim"))
    out.append(("", "dim"))
    out.append(("WebSocket connections (reola_support_ws_connections):", "head"))
    ws_lines = _metric_lines(text, "reola_support_ws_connections")
    if not ws_lines:
        out.append(("  (none)", "dim"))
    for ln in ws_lines:
        out.append(("  " + ln, "good"))
    return out


def section_channels() -> list[tuple[str, str]]:
    rows = console.channels_status()
    if not rows:
        return [("(no channels registered)", "dim")]
    out = [("channel      enabled  last activity   loop last tick", "head")]
    for r in rows:
        style = "good" if r["enabled"] else "dim"
        activity = console._ago(r["last_activity"]) if r["last_activity"] else "—"
        tick = console._ago(r["loop_last_tick"]) if r["loop_last_tick"] else "—"
        out.append((f"{r['key'][:12].ljust(12)} {'yes' if r['enabled'] else 'no ':<8}"
                     f"{activity:<16}{tick}", style))
    return out


def section_management() -> list[tuple[str, str]]:
    from server import backup, admin_lockdown
    out: list[tuple[str, str]] = [("Lockdown:", "head")]
    lock = admin_lockdown.status()
    if lock["locked"]:
        out.append((f"  LOCKED since {lock['since']}  reason: {lock['reason'] or '—'}  by: {lock['by']}", "bad"))
    else:
        out.append(("  not locked  (/lockdown on <reason> to engage)", "good"))
    out.append(("", "dim"))
    rotated = console.key_rotation_last_at()
    out.append((f"Encryption key last rotated: {console._ago(rotated) if rotated else 'never'}",
                 "warn" if not rotated else "dim"))
    out.append(("", "dim"))
    out.append(("Backups:", "head"))
    try:
        snaps = backup.list_snapshots()
    except Exception as e:  # pragma: no cover - defensive
        snaps = []
        out.append((f"  unavailable: {e}", "dim"))
    if not snaps:
        out.append(("  (no snapshots found)", "dim"))
    for s in snaps[:8]:
        size_mb = s["size"] / 1_048_576
        out.append((f"  {s['filename']}  {size_mb:.1f} MB  {s['created_at']}", "dim"))
    out.append(("", "dim"))
    out.append(("Background loops (heartbeat):", "head"))
    beats = heartbeat.all_heartbeats()
    if not beats:
        out.append(("  (no heartbeats recorded yet)", "dim"))
    for name in sorted(beats):
        age = console._ago(beats[name])
        try:
            stale = (utcnow() - beats[name]).total_seconds() > 600
        except Exception:
            stale = False
        out.append((f"  {name[:28].ljust(28)} last tick {age}" + (" — STALE" if stale else ""),
                     "bad" if stale else "good"))
    return out


_SECTIONS = [
    ("1", "Overview", section_overview),
    ("2", "Security", section_security),
    ("3", "Blacklist", section_blacklist),
    ("4", "Brute-force", section_bruteforce),
    ("5", "Devices", section_devices),
    ("6", "Audit", section_audit),
    ("7", "Channels", section_channels),
    ("8", "Performance", section_performance),
    ("9", "Management", section_management),
]

_HELP_TEXT = """/ban <ip> [reason]      blacklist an IP (audited)
/unban <ip>             remove a blacklist (audited)
/close <conv_id>        close a conversation (audited)
/view <conv_id>         read a conversation (decrypted)
/sla                    open/assigned conversations breaching or at-risk on SLA
/visitors               live visitor presence (needs Redis)
/locked                 accounts currently rate-limited (needs Redis)
/lockdown on [reason]   emergency-lock the ENTIRE web admin panel (audited)
/lockdown off           lift the lockdown (audited)
/lockdown status        show current lockdown state
/help or ?              this list
/quit or q              leave

`:` works exactly like `/` — pick whichever you're used to.
Number keys 1-9 switch the sidebar section directly."""


_STYLE_ATTR = {
    "good": lambda: curses.color_pair(1),
    "warn": lambda: curses.color_pair(2),
    "bad": lambda: curses.color_pair(3) | curses.A_BOLD,
    "head": lambda: curses.color_pair(4) | curses.A_BOLD,
    "dim": lambda: curses.A_DIM,
}


class _Panel:
    def __init__(self, stdscr):
        self.stdscr = stdscr
        self.section_idx = 0
        self.status = ""
        self.status_until = 0.0
        self.running = True
        self._init_colors()

    def _init_colors(self):
        curses.curs_set(0)
        curses.use_default_colors()
        curses.start_color()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_YELLOW, -1)
        curses.init_pair(3, curses.COLOR_RED, -1)
        curses.init_pair(4, curses.COLOR_CYAN, -1)
        self.stdscr.timeout(int(_REFRESH_SECONDS * 1000))

    def set_status(self, msg: str, seconds: float = 4.0) -> None:
        self.status = msg
        self.status_until = time.monotonic() + seconds

    def _put(self, y: int, x: int, text: str, width: int, attr=curses.A_NORMAL) -> None:
        """addnstr wrapper that swallows curses' bottom-right-corner ERR.

        Writing exactly to a screen's last cell (last row, last column) is a
        long-standing curses quirk: the terminal can't advance the cursor
        past it without scrolling, so ncurses returns ERR even though the
        character was drawn. Every full-width line this panel draws can hit
        that cell, so this wrapper (rather than trimming one column off
        every single addnstr call, which would leave a visible blank stripe
        down the right edge) is the standard fix — catch it, don't crash."""
        try:
            self.stdscr.addnstr(y, x, text, width, attr)
        except curses.error:
            pass

    def draw(self) -> None:
        from server import admin_lockdown
        stdscr = self.stdscr
        stdscr.erase()
        height, width = stdscr.getmaxyx()
        sidebar_w = 18

        if admin_lockdown.is_locked():
            header = " Reola Support — Central Monitoring, Control & Management — ADMIN PANEL LOCKED "
            header_attr = curses.color_pair(3) | curses.A_REVERSE | curses.A_BOLD
        else:
            header = " Reola Support — Central Monitoring, Control & Management "
            header_attr = curses.color_pair(4) | curses.A_REVERSE
        self._put(0, 0, header.center(width), width, header_attr)

        # Sidebar
        for i, (key, label, _) in enumerate(_SECTIONS):
            y = 2 + i
            if y >= height - 2:
                break
            attr = curses.A_REVERSE | curses.A_BOLD if i == self.section_idx else curses.A_NORMAL
            self._put(y, 0, f" [{key}] {label}".ljust(sidebar_w), sidebar_w, attr)

        if height > 2:
            stdscr.vline(1, sidebar_w, curses.ACS_VLINE, height - 2)

        # Main pane
        _, _, fn = _SECTIONS[self.section_idx]
        try:
            lines = fn()
        except Exception as e:  # pragma: no cover - defensive, keeps panel alive
            lines = [(f"error rendering section: {e}", "bad")]
        main_x = sidebar_w + 2
        main_w = max(1, width - main_x)
        for i, (text, style) in enumerate(lines):
            y = 2 + i
            if y >= height - 2:
                break
            attr = _STYLE_ATTR.get(style, lambda: curses.A_NORMAL)()
            self._put(y, main_x, text, main_w, attr)

        # Footer
        if self.status and time.monotonic() < self.status_until:
            self._put(height - 2, 0, " " + self.status, width, curses.A_BOLD)
        else:
            self.status = ""
        footer = " 1-9 sections · r refresh · / or : command · ? help · q quit "
        self._put(height - 1, 0, footer.ljust(width), width, curses.A_REVERSE)
        stdscr.refresh()

    def command_prompt(self) -> None:
        """Discord-slash-style command line. Bound to both `/` and `:` —
        the `/` prefix is what actually gets typed after the key opens the
        prompt (shown in the prompt itself), `:` is kept as a plain alias
        for anyone used to the vim/REPL convention. Same audited op_*
        functions console.py's own REPL calls — this is a second front end
        on the same code, not a second implementation."""
        stdscr = self.stdscr
        height, width = stdscr.getmaxyx()
        self._put(height - 2, 0, " /".ljust(width), width, curses.A_BOLD)
        stdscr.refresh()
        curses.curs_set(1)
        curses.echo()
        try:
            raw = stdscr.getstr(height - 2, 2, width - 3).decode("utf-8", errors="replace").strip()
        except Exception:
            raw = ""
        finally:
            curses.noecho()
            curses.curs_set(0)
        if not raw:
            return
        parts = raw.split()
        cmd, args = parts[0].lower(), parts[1:]
        if cmd in ("q", "quit", "exit"):
            self.running = False
        elif cmd in ("help", "?"):
            self._show_overlay("Commands", _HELP_TEXT)
        elif cmd == "ban" and args:
            self.set_status(console.op_ban(args[0], " ".join(args[1:])))
        elif cmd == "unban" and args:
            self.set_status(console.op_unban(args[0]))
        elif cmd == "close" and args:
            self.set_status(console.op_close(args[0]))
        elif cmd == "view" and args:
            self._show_overlay(f"Conversation #{args[0]}", console.op_view(args[0]))
        elif cmd == "sla":
            self._show_overlay("SLA breaches / at-risk", console.render_sla(console.sla_breaches()))
        elif cmd == "visitors":
            self._show_overlay("Live visitors", console.render_visitors(console.live_visitors()))
        elif cmd == "locked":
            self._show_overlay("Locked-out accounts", console.render_locked(console.locked_accounts()))
        elif cmd == "lockdown" and args:
            sub = args[0].lower()
            if sub == "on":
                self.set_status(console.op_lockdown(True, " ".join(args[1:])))
            elif sub == "off":
                self.set_status(console.op_lockdown(False))
            elif sub == "status":
                self._show_overlay("Lockdown status", console.render_lockdown_status())
            else:
                self.set_status("lockdown: expected on|off|status")
        else:
            self.set_status(f"unknown command: {raw!r} — try /help")

    def _show_overlay(self, title: str, body: str) -> None:
        """Full-screen scrollless text overlay for a command's result —
        the curses equivalent of a Discord slash command's ephemeral
        response. Any key returns to the live dashboard."""
        stdscr = self.stdscr
        stdscr.erase()
        height, width = stdscr.getmaxyx()
        self._put(0, 0, f" {title} ".center(width), width, curses.color_pair(4) | curses.A_REVERSE)
        for i, line in enumerate(body.splitlines()):
            y = 2 + i
            if y >= height - 1:
                break
            self._put(y, 0, line, width)
        self._put(height - 1, 0, " press any key to return ".ljust(width), width, curses.A_REVERSE)
        stdscr.refresh()
        stdscr.timeout(-1)
        stdscr.getch()
        stdscr.timeout(int(_REFRESH_SECONDS * 1000))

    def loop(self) -> int:
        console._connect()
        try:
            while self.running:
                self.draw()
                try:
                    ch = self.stdscr.getch()
                except KeyboardInterrupt:
                    break
                if ch == -1:
                    continue  # refresh timeout tick, nothing pressed
                if ch in (ord("q"), ord("Q")):
                    break
                elif ch == ord("r"):
                    continue  # falls through to redraw on next loop iteration
                elif ch in (ord(":"), ord("/")):
                    self.command_prompt()
                elif ch == curses.KEY_RESIZE:
                    continue
                elif ord("1") <= ch <= ord("9"):
                    idx = ch - ord("1")
                    if idx < len(_SECTIONS):
                        self.section_idx = idx
        finally:
            console._disconnect()
        return 0


_MAX_PASSWORD_ATTEMPTS = 3


def _authenticate() -> bool:
    """Plain-terminal password gate, run *before* curses takes over the
    screen (getpass needs a normal TTY, and failing loudly here beats
    failing inside curses where error output isn't visible). This panel
    can ban IPs, close conversations, and lock the entire web admin panel,
    so — unlike console.py's other subcommands, which only need whatever
    OS-level access already got you a shell — it asks for its own
    credential first. See server/console_password.py for why that's a
    soft, not a hard, boundary, and why that's still worth having.

    First run (no password set yet — e.g. a manual/dev install that skipped
    reola-support.sh's auto-generation step) prompts to set one instead of
    rejecting outright, so this never becomes a chicken-and-egg lockout."""
    if not sys.stdin.isatty():
        print(console.red("control panel needs an interactive terminal (for the password prompt)"))
        return False

    console._connect()
    try:
        if not console_password.is_set():
            print(console.yellow("No control-panel password is set yet — choose one now."))
            try:
                first = getpass.getpass("New control-panel password: ")
                again = getpass.getpass("Confirm: ")
            except (EOFError, KeyboardInterrupt):
                return False
            if not first or first != again:
                print(console.red("passwords empty or didn't match — aborting"))
                return False
            console_password.set_password(first)
            print(console.green("control-panel password set."))
            return True

        for attempt in range(_MAX_PASSWORD_ATTEMPTS):
            try:
                entered = getpass.getpass("Control-panel password: ")
            except (EOFError, KeyboardInterrupt):
                return False
            if console_password.check_password(entered):
                return True
            remaining = _MAX_PASSWORD_ATTEMPTS - attempt - 1
            if remaining:
                print(console.red(f"incorrect — {remaining} attempt(s) left"))
        print(console.red("too many failed attempts"))
        return False
    finally:
        console._disconnect()


def _main(stdscr) -> int:
    return _Panel(stdscr).loop()


def run_control_panel() -> int:
    if not _authenticate():
        return 1
    # The renderers this module reuses from console.py embed ANSI escape
    # codes gated on stdout being a TTY — fine for _authenticate()'s plain
    # terminal prompts above, but under curses stdout isn't used for output
    # at all (the window API is), so those codes would show up as literal
    # garbage text from here on. Colour is applied per-line by curses
    # attributes instead once the panel itself is running.
    console._COLOR = False
    return curses.wrapper(_main)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run_control_panel())
