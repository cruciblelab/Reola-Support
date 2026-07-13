# Reola Support

Self-hosted, open-source live chat widget for any website. Built with FastAPI + WebSockets — no external services, no license server, and every feature is available out of the box.

## Quick Install (Ubuntu 22.04 / Debian)

```bash
sudo bash <(curl -fsSL https://raw.githubusercontent.com/cruciblelab/Reola-Support/main/reola-support/reola-support.sh)
```

Run as root on a fresh (or existing) server. The installer:

1. Asks a handful of questions — admin panel language (English/Turkish), your **domain** (leave blank to skip web-server setup and configure one yourself later), **company/site name**, an **admin password** (auto-generated and printed if you leave it blank on a fresh install), an email for Let's Encrypt, and an optional comma-separated **admin IP allowlist** to restrict `/admin` access.
2. Installs Python 3, git, and other system packages, then `git clone`s this repository (see `REPO_URL`/`REPO_REF` below to pin a fork or a specific tag/commit instead of tracking `main`).
3. Sets up a Python virtualenv, writes `.env` (secrets) and `config.yml` (site settings) with freshly generated `SECRET_KEY`/`DATA_ENCRYPTION_KEY` values, and sets a password for the terminal control panel (`python -m server.console control` — see [Terminal Control Panel](#terminal-control-panel) below; printed once, save it).
4. Registers a `systemd` service (`reola-support`, running as its own unprivileged `reola-support` user) so the app starts on boot and restarts on failure.
5. **Detects your web server** — if nginx, Apache, or Caddy is already installed and running, it configures a reverse-proxy vhost for whichever one it finds (with the admin-IP allowlist baked in, if you gave one) and requests a Let's Encrypt certificate via `certbot` (nginx/Apache) or lets Caddy handle its own automatic HTTPS. If none is installed and you gave a domain, it offers to install nginx + certbot for you. Answer no (or leave `DOMAIN` blank, or set `SKIP_PROXY=yes`) to skip this and reverse-proxy it yourself — the script prints the manual nginx/Apache/Caddy snippet either way.
6. Opens the firewall (`ufw`) for SSH + HTTP/HTTPS (and anything you list in `EXTRA_PORTS`) and configures Fail2ban against repeated failed admin logins.

**Silent install (no prompts) — every setting above as an env var:**
```bash
DOMAIN=chat.yoursite.com SITE_NAME="My Company" ADMIN_PASS="StrongPass" \
  EMAIL=you@yoursite.com LANG_CHOICE=en ADMIN_IP=1.2.3.4,5.6.7.8 \
  sudo -E bash <(curl -fsSL https://raw.githubusercontent.com/cruciblelab/Reola-Support/main/reola-support/reola-support.sh)
```

Full list of optional env vars (all have sane defaults if omitted, and prompt interactively if not set):

| Variable | Purpose |
|---|---|
| `DOMAIN` | Where the widget/admin panel will be reachable, e.g. `chat.yoursite.com`. Blank = skip web-server setup. |
| `SITE_NAME` | Company/site display name shown in the widget and admin panel. |
| `ADMIN_PASS` | Initial admin password. Blank on a fresh install = auto-generated and printed once; blank on an update = keep the current one. |
| `EMAIL` | Contact address for the Let's Encrypt certificate. |
| `LANG_CHOICE` | `en` or `tr` — admin panel default language (changeable later in Settings; English, Turkish, and German ship built-in). |
| `ADMIN_IP` | Comma-separated IPs/CIDRs allowed to reach `/admin` at the reverse-proxy level. Blank = open to anyone (still requires login). |
| `SKIP_PROXY` | `yes` to skip nginx/Apache/Caddy setup entirely and reverse-proxy it yourself. |
| `APP_PORT` | Local port the app listens on behind the proxy (default `8000`). |
| `APP_DIR` | Install directory (default `/opt/reola-support`). |
| `REPO_URL`, `REPO_REF` | Where to `git clone` the application from, and which branch/tag/commit — override to install from a fork or pin a release instead of tracking `main`. |
| `EXTRA_PORTS` | Comma-separated extra TCP ports to keep open in `ufw` if this server already runs other services. |

Updating an existing install: re-run the same command on the same server — it detects the existing `.env`/`config.yml`, re-clones the application code, keeps your data/credentials untouched, and rolls back automatically if the post-update health check fails.

## One-Click Deploy

Prefer not to manage a server at all? Deploy your own instance to Render —
still a single, self-hosted install under your own Render account, same as
running the Docker image yourself:

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/cruciblelab/Reola-Support)

`SECRET_KEY` and the initial admin password are generated for you; grab the
generated `ADMIN_PASSWORD` value from the service's Environment tab on
Render after the first deploy to log in as `admin`. Uses the same
`reola-support/Dockerfile` as `docker compose`, so behavior is identical —
this is just an alternative to running Compose on your own box.

## Manual / Local Setup

```bash
git clone https://github.com/cruciblelab/Reola-Support.git
cd supporttawk/reola-support
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
export SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
export ADMIN_PASSWORD="ChangeMe123!"
# Edit config.yml, then:
python3 -m uvicorn server.main:app --reload
```

Admin panel: http://localhost:8000/admin  
Login: **admin** / whatever you set `ADMIN_PASSWORD` to above. There is no
hardcoded default password — the server refuses to start without
`SECRET_KEY`, and the first admin account is only bootstrapped (once, from
`ADMIN_PASSWORD`) if no admin exists yet.

## Embed the Widget

```html
<script src="https://chat.yoursite.com/widget.js"></script>
</body>
```

Works with any tech stack — plain HTML, PHP, React, Vue, etc.

## Features

- Live chat widget (vanilla JS, zero dependencies)
- Real-time WebSocket messaging
- Agent roles with granular permissions
- Department routing
- Bot flows (keyword-triggered auto-replies)
- Proactive chat bubbles
- File & image sharing
- Visitor info panel (browser, OS, location, page history)
- Canned replies with `/shortcuts`
- Conversation tagging and priority
- Work hour schedules per agent
- Webhooks / integrations
- CSV export & audit log
- AI assistant (OpenAI / Anthropic)
- Widget templates, language packs, and canned-response packs — all built in, nothing to unlock or download
- Terminal-based Central Monitoring, Control & Management panel (see below)
- **English, Turkish, and German UI** (set in config, changeable in admin settings)

## Languages

`config.yml`:
```yaml
site:
  language: "en"   # en | tr | de
```

Change at any time in the admin panel under **Site Settings** — no restart needed. Need
a language that isn't built in? Paste a custom translation JSON under
**Settings → Languages → Import** — no license server involved, it's stored locally.

## Terminal Control Panel

Alongside the web admin panel, a full-screen terminal control panel ships for
SSH/server-side operators — live conversation/security/audit monitoring,
IP blacklist management, brute-force detection, SLA breach tracking, and an
emergency "lock the entire admin panel" kill switch, all from one screen:

```bash
cd /opt/reola-support && venv/bin/python -m server.console control
```

Password-protected on first use (set during install, or on first launch if
you skip the installer). See `python -m server.console --help` for the
full one-shot/scriptable command list.

## AI Integration

```yaml
ai:
  enabled: true
  provider: "openai"   # openai | anthropic
  api_key: "sk-..."
  auto_reply: true
```

## File Limits

```yaml
limits:
  max_file_size_mb: 10
  allowed_file_types: [jpg, png, pdf, docx, zip]
```

## Security

Defense in depth, configured automatically by the installer:

- **Encryption at rest** — chat messages, visitor names/emails, internal notes
  and ratings are AES-encrypted in the database (Fernet). Copying the SQLite
  file does not reveal conversation contents.
- **Secrets in `.env`** — `SECRET_KEY`, `DATA_ENCRYPTION_KEY` and the admin
  password live in `.env` (chmod 600), never in `config.yml` or git.
- **TLS everywhere** — HTTPS/WSS via Let's Encrypt; transit is encrypted end
  to end between the visitor's browser and the server.
- **Login hardening** — server-side password strength rules, login rate
  limiting at the proxy, and Fail2ban bans after repeated failures.
- **Security headers** — `nosniff`, `X-Frame-Options`, HSTS, Referrer-Policy
  from both the app and the reverse proxy.
- **Admin IP allowlist** — optionally restrict `/admin` to specific IPs
  (`ADMIN_IP=1.2.3.4,5.6.7.8`).

Existing installs: run `venv/bin/python migrate_encrypt.py` once to encrypt
data already in the database (safe to re-run).

## Performance

Tuned to run comfortably on a 1 GB VPS:

- SQLite in WAL mode with tuned pragmas (NORMAL sync, 64 MB cache, mmap)
- In-process settings cache for the high-traffic `/api/config` endpoint
- GZip compression on JSON/HTML/JS responses
- uvloop + httptools event loop
- Static assets cached at the proxy

Rough capacity on 1 GB RAM: a few thousand concurrent WebSocket chats and
thousands of HTTP requests per second.

## Scaling: Postgres, Redis & Prometheus

The defaults (SQLite, in-memory state, no metrics scraper) need nothing extra
and are correct for a single instance. To grow beyond that:

```bash
cp .env.example .env        # fill in SECRET_KEY, DATA_ENCRYPTION_KEY, ADMIN_PASSWORD, ...
docker compose --profile full up -d     # postgres + redis + prometheus + the app
```

Each piece is independently opt-in via Compose profiles (`postgres`, `redis`,
`prometheus`, or `full` for all three) — see `docker-compose.yml`. Point the
app at them with env vars in `.env` (full list in `.env.example`):

| Variable | Effect |
|---|---|
| `DATABASE_URL` | Switches off SQLite, e.g. `postgres://user:pass@postgres:5432/reola_support`. Falls back to discrete `DB_*` vars, then `config.yml`. |
| `REDIS_URL` | Moves rate limiting, login lockout, the settings cache, and the cleanup-job leader election to Redis so they're correct across multiple worker processes/containers, e.g. `redis://redis:6379/0`. |
| `SENTRY_DSN`, `LOG_JSON` | Error tracking and structured logging, both no-ops if unset. |

**Multi-worker / multi-container:** setting `REDIS_URL` makes the *stateless*
pieces above safe to run with several workers, **and** switches on the
WebSocket delivery backplane (`server/ws_backplane.py`): every send/broadcast
is published over Redis pub/sub so a visitor connected to one process and an
agent connected to another still exchange messages. You can now run several
app processes/containers behind a load balancer without dropping messages
between them.

One remaining caveat: presence *indicators* (`agent_count()`,
`visitor_online()`, the "someone is online" banner) are still evaluated
per-process, so under multi-process a visitor may briefly see "offline" while
an agent is live on another process. This never drops a message — a reply
still reaches the visitor over the backplane — it only affects the online/
offline hint. Cross-process presence (heartbeat-based) is the next step. With
no `REDIS_URL` set, everything stays single-process exactly as before.

`/metrics` (Prometheus) is unauthenticated — keep it off the public internet;
expose it only on the Compose-internal network (the default) or restrict it
at your reverse proxy.

## Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn (uvloop), Peewee ORM, SQLite
- **Frontend:** Vanilla JS (no framework)
- **Auth:** PyJWT + bcrypt
- **Encryption:** cryptography (Fernet / AES)
- **Deploy:** systemd + Nginx/Apache/Caddy + Let's Encrypt + Fail2ban

## License

Reola Support is open source under the [Apache License 2.0](../LICENSE), with
one additional term (Section 10 of that file): if you redistribute, publicly
deploy, or reuse any portion of this project — the whole thing, a fork under
a different name, or just one extracted feature — you must keep a visible
credit linking back to this GitHub repository. Private/internal use and
self-hosting for your own organization are unrestricted. See the [LICENSE](../LICENSE)
file for the full terms (not legal advice — consult a lawyer for anything
where the exact wording matters to you).

---

Built by [Reola](https://github.com/cruciblelab) · [github.com/cruciblelab/Reola-Support](https://github.com/cruciblelab/Reola-Support)
