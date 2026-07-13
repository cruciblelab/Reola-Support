#!/usr/bin/env bash
#
# Reola Support — One-Command Auto Installer
# ------------------------------------------
# Usage (as root on your server):
#
#   curl -fsSL https://raw.githubusercontent.com/cruciblelab/Reola-Support/main/reola-support/reola-support.sh | bash
#
# Or if you already cloned the repo:
#
#   cd reola-support && sudo bash reola-support.sh
#
# Optional env vars (to skip prompts):
#   DOMAIN=chat.yoursite.com   ADMIN_PASS=StrongPass   SITE_NAME="My Company"
#   EMAIL=you@yoursite.com     LANG_CHOICE=en
#   ADMIN_IP=1.2.3.4,5.6.7.8  SKIP_PROXY=yes          APP_PORT=8000
#   APP_DIR=/opt/reola-support
#   REPO_URL=https://github.com/cruciblelab/Reola-Support.git  REPO_REF=main
#   EXTRA_PORTS=8100,5432     # ports/projects already running on this same
#                             # server that ufw must keep allowing (see step 8)
#
set -euo pipefail

# ── Colors ────────────────────────────────────────────────────────────────────
if [ -t 1 ]; then
  R=$'\e[31m'; G=$'\e[32m'; Y=$'\e[33m'; B=$'\e[34m'; C=$'\e[36m'; W=$'\e[1m'; X=$'\e[0m'
else
  R=""; G=""; Y=""; B=""; C=""; W=""; X=""
fi
ok()   { echo "${G}✓${X} $*"; }
info() { echo "${C}➜${X} $*"; }
warn() { echo "${Y}!${X} $*"; }
err()  { echo "${R}✗ $*${X}" >&2; }
step() { echo; echo "${W}${B}── $* ${X}"; }

trap 'err "Installation failed at line $LINENO. Check the output above."' ERR

# Undoes the wipe+extract from Step 3 using the pre-update copy stashed in
# ROLLBACK_BACKUP_DIR — called only when a freshly-updated instance fails its
# post-restart health check (Step 8). Same file set as the wipe/backup
# (never touches data/.env/venv/config.yml, i.e. never touches runtime state
# or credentials, only application code).
rollback_application_files() {
  [ -n "$ROLLBACK_BACKUP_DIR" ] && [ -d "$ROLLBACK_BACKUP_DIR" ] || return 1
  find "$APP_DIR" -mindepth 1 -maxdepth 1 \
    ! -name data ! -name .env ! -name venv ! -name config.yml \
    -exec rm -rf {} +
  find "$ROLLBACK_BACKUP_DIR" -mindepth 1 -maxdepth 1 -exec cp -a {} "$APP_DIR/" \;
}

# Strip a scheme/path/trailing slash a user might paste out of habit (e.g.
# "https://chat.example.com/"), so downstream nginx/certbot calls get a bare
# hostname instead of silently breaking on one.
normalize_domain() {
  local d="$1"
  d="${d#http://}"; d="${d#https://}"; d="${d%%/*}"
  echo "$d"
}

is_valid_domain() {
  [[ "$1" =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$ ]]
}

# Loose IPv4(/CIDR) or IPv6 sanity check — good enough to keep obviously
# malformed entries out of generated nginx/apache/caddy config rather than
# feeding them in verbatim (which either breaks the vhost outright or, worse,
# produces an admin-access rule that doesn't mean what the operator typed).
is_valid_ip_or_cidr() {
  local ip="$1"
  if [[ "$ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?$ ]]; then
    local IFS='.' octets
    read -ra octets <<< "${ip%%/*}"
    for o in "${octets[@]}"; do [ "$o" -le 255 ] || return 1; done
    return 0
  fi
  [[ "$ip" == *:* ]] && [[ "$ip" =~ ^[0-9a-fA-F:]+$ ]]
}

# ── Settings ──────────────────────────────────────────────────────────────────
# APP_DIR is where the app actually runs from (venv, config.yml, data, systemd
# WorkingDirectory all live here).
APP_DIR="${APP_DIR:-/opt/reola-support}"
SERVICE="reola-support"
SERVICE_USER="reola-support"
SERVICE_GROUP="reola-support"

DOMAIN="${DOMAIN:-}"
ADMIN_PASS="${ADMIN_PASS:-}"
SITE_NAME="${SITE_NAME:-}"
EMAIL="${EMAIL:-}"
LANG_CHOICE="${LANG_CHOICE:-}"
ADMIN_IP="${ADMIN_IP:-}"        # optional: comma-separated IPs to restrict /admin
SKIP_PROXY="${SKIP_PROXY:-}"    # set to "yes" to skip web server setup entirely
APP_PORT="${APP_PORT:-8000}"    # port the app listens on
EXTRA_PORTS="${EXTRA_PORTS:-}"  # comma-separated extra TCP ports to keep open in ufw

# Where to fetch the application source from when there's no local checkout
# to run from (see Step 3). Defaults to this project's own public GitHub
# repository; override REPO_REF to pin a specific tag/branch/commit instead
# of tracking the default branch.
REPO_URL="${REPO_URL:-https://github.com/cruciblelab/Reola-Support.git}"
REPO_REF="${REPO_REF:-main}"

GENERATED_PASS=0

# Re-running on a directory that already has a .env means this is an update,
# not a fresh install — the password prompt and blank-input behavior differ
# below (blank should mean "keep current", not "generate/clear").
IS_UPDATE=0
if [ -f "$APP_DIR/.env" ] || { [ -f "$(pwd)/server/main.py" ] && [ -f "$(pwd)/.env" ]; }; then
  IS_UPDATE=1
fi

# ── 0. Pre-checks ─────────────────────────────────────────────────────────────
step "Pre-checks"
if [ "$(id -u)" -ne 0 ]; then
  err "This script must be run as root. Try:  sudo bash reola-support.sh"
  exit 1
fi
if ! grep -qi "ubuntu\|debian" /etc/os-release 2>/dev/null; then
  warn "This script is written for Ubuntu/Debian. Other distributions may have issues."
fi
ok "Running as root"

# ── 1. Collect information ────────────────────────────────────────────────────
step "Setup information"
if [ -z "$LANG_CHOICE" ]; then
  echo "  Choose admin panel language:"
  echo "  1) English (default)"
  echo "  2) Turkish (Türkçe)"
  read -rp "  Selection [1/2]: " _lang_sel
  case "$_lang_sel" in
    2) LANG_CHOICE="tr" ;;
    *) LANG_CHOICE="en" ;;
  esac
fi
ok "Language: $LANG_CHOICE"

if [ -z "$DOMAIN" ]; then
  read -rp "Your domain (e.g. chat.yoursite.com) — leave blank to skip: " DOMAIN
fi
if [ -n "$DOMAIN" ]; then
  DOMAIN="$(normalize_domain "$DOMAIN")"
  if ! is_valid_domain "$DOMAIN"; then
    err "'$DOMAIN' doesn't look like a valid domain name."
    err "Re-run with a correct domain, or leave it blank to configure the web server manually."
    exit 1
  fi
fi
if [ -z "$SITE_NAME" ]; then
  read -rp "Company / site name [Support Desk]: " SITE_NAME
  SITE_NAME="${SITE_NAME:-Support Desk}"
fi
if [ -z "$ADMIN_PASS" ]; then
  if [ "$IS_UPDATE" = "1" ]; then
    read -rsp "Admin password (leave blank to keep the current one): " ADMIN_PASS; echo
  else
    read -rsp "Admin password (leave blank to auto-generate): " ADMIN_PASS; echo
  fi
fi
if [ -z "$ADMIN_PASS" ] && [ "$IS_UPDATE" = "0" ]; then
  ADMIN_PASS="$(head -c 9 /dev/urandom | base64 | tr -d '/+=' | head -c 12)"
  GENERATED_PASS=1
fi
if [ -n "$DOMAIN" ] && [ -z "$EMAIL" ]; then
  read -rp "Email for SSL certificate (Let's Encrypt) — leave blank to skip: " EMAIL
fi
if [ -z "$ADMIN_IP" ]; then
  read -rp "Restrict admin panel to specific IPs (comma-separated) — leave blank to allow from anywhere: " ADMIN_IP
fi
if [ -n "$ADMIN_IP" ]; then
  _clean_ips=""
  IFS=',' read -ra _ip_check_arr <<< "$ADMIN_IP"
  for _ip in "${_ip_check_arr[@]}"; do
    _ip="${_ip// /}"
    [ -z "$_ip" ] && continue
    if is_valid_ip_or_cidr "$_ip"; then
      _clean_ips="${_clean_ips:+$_clean_ips,}$_ip"
    else
      warn "Ignoring invalid admin IP entry: $_ip"
    fi
  done
  ADMIN_IP="$_clean_ips"
fi
SECRET_KEY="$(head -c 48 /dev/urandom | base64 | tr -d '/+=' | head -c 48)"
DATA_ENCRYPTION_KEY="$(head -c 48 /dev/urandom | base64 | tr -d '/+=' | head -c 48)"
ok "Information collected"

# ── 2. System packages ────────────────────────────────────────────────────────
# NOTE: web server packages are installed later after detection (Step 7)
step "Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip curl git libmagic1 ufw >/dev/null
ok "python3, curl, git, and dependencies installed"

# ── 3. Download / update application ──────────────────────────────────────────
step "Downloading application"
# Only ever populated below when this script has to fetch its own source (the
# "running from a local checkout" branches skip it entirely) — defaulted here
# so Step 8's rollback-on-failed-health-check logic is never an unbound-
# variable error under `set -u` when running from a checkout.
ROLLBACK_BACKUP_DIR=""
if [ -f "$(pwd)/reola-support/server/main.py" ]; then
  info "Running from inside the repo, using existing files"
  APP_DIR="$(pwd)/reola-support"
elif [ -f "$(pwd)/server/main.py" ]; then
  info "Running from inside reola-support/, using existing files"
  APP_DIR="$(pwd)"
else
  mkdir -p "$APP_DIR"

  # config.yml carries operator-specific settings that Step 5 doesn't fully
  # rewrite — back it up and restore it after refreshing the application
  # files below, since those files get wiped and replaced wholesale.
  CONFIG_BACKUP=""
  if [ -f "$APP_DIR/config.yml" ]; then
    CONFIG_BACKUP="$(mktemp)"
    cp "$APP_DIR/config.yml" "$CONFIG_BACKUP"
  fi

  # On an update (never on a fresh install — there's nothing yet to roll
  # back to), keep a copy of the current application files off to the side
  # before wiping them, so a newly-updated instance that fails its
  # post-restart health check (see Step 8) can be put back exactly as it
  # was. Same exclude set as the wipe below; only code, never runtime state.
  if [ "$IS_UPDATE" = "1" ] && [ -d "$APP_DIR" ]; then
    ROLLBACK_BACKUP_DIR="$(mktemp -d)"
    find "$APP_DIR" -mindepth 1 -maxdepth 1 \
      ! -name data ! -name .env ! -name venv ! -name config.yml \
      -exec cp -a {} "$ROLLBACK_BACKUP_DIR/" \;
  fi

  # Fetch this same project's own source straight from GitHub. A shallow
  # clone gives us content integrity for free (git verifies the objects it
  # receives), so there's no separate checksum step to force in here the way
  # a plain tarball download would need.
  info "Cloning $REPO_URL (ref: $REPO_REF)..."
  TMP_CLONE_DIR="$(mktemp -d)"
  if ! git clone --quiet --depth 1 --branch "$REPO_REF" "$REPO_URL" "$TMP_CLONE_DIR"; then
    err "Failed to clone $REPO_URL (ref $REPO_REF)."
    err "Your existing installation was left untouched — check the URL/ref and try again."
    rm -rf "$TMP_CLONE_DIR"
    exit 1
  fi
  if [ ! -f "$TMP_CLONE_DIR/reola-support/server/main.py" ]; then
    err "Cloned repository doesn't contain a reola-support/ application — unexpected repo layout."
    rm -rf "$TMP_CLONE_DIR"
    exit 1
  fi

  # Clear out the previous install's application files before copying in the
  # fresh clone. An in-place overwrite would leave stale files on disk that
  # no longer exist upstream. Runtime state survives untouched.
  find "$APP_DIR" -mindepth 1 -maxdepth 1 \
    ! -name data ! -name .env ! -name venv ! -name config.yml \
    -exec rm -rf {} +

  cp -a "$TMP_CLONE_DIR/reola-support/." "$APP_DIR/"
  rm -rf "$TMP_CLONE_DIR"

  if [ -n "$CONFIG_BACKUP" ]; then
    mv "$CONFIG_BACKUP" "$APP_DIR/config.yml"
  fi

  ok "Application downloaded from $REPO_URL ($REPO_REF)"
fi
cd "$APP_DIR"
ok "Application ready: $APP_DIR"

# ── 4. Python environment ─────────────────────────────────────────────────────
step "Setting up Python environment"
python3 -m venv venv
# shellcheck disable=SC1091
source venv/bin/activate
pip install --upgrade pip -q
pip install -r requirements.txt -q
ok "Dependencies installed"

# ── 5. Configuration: secrets → .env, non-secrets → config.yml ────────────────
step "Writing configuration"
PUBLIC_URL="${DOMAIN:+https://$DOMAIN}"; PUBLIC_URL="${PUBLIC_URL:-http://localhost:$APP_PORT}"

# Secrets live in .env (chmod 600), never in config.yml / version control.
# DATA_ENCRYPTION_KEY is kept separate from SECRET_KEY so the JWT key can be
# rotated without losing the ability to decrypt stored data.
if [ -f "$APP_DIR/.env" ]; then
  info ".env already exists — keeping existing secrets"
  # Reuse existing keys so we never re-encrypt data with a different key.
  # shellcheck disable=SC1091
  set -a; . "$APP_DIR/.env"; set +a
  # A blank prompt above means "keep current"; a non-blank ADMIN_PASS means
  # the operator typed a new one and expects it to actually take effect.
  if [ -n "$ADMIN_PASS" ]; then
    if grep -q '^ADMIN_PASSWORD=' "$APP_DIR/.env"; then
      sed -i "s/^ADMIN_PASSWORD=.*/ADMIN_PASSWORD=$ADMIN_PASS/" "$APP_DIR/.env"
    else
      echo "ADMIN_PASSWORD=$ADMIN_PASS" >> "$APP_DIR/.env"
    fi
    export ADMIN_PASSWORD="$ADMIN_PASS"
    ok "Admin password updated"
  fi
else
  cat > "$APP_DIR/.env" <<EOF
# Reola Support secrets — keep this file private (chmod 600).
# These override config.yml. Do NOT commit this file.
SECRET_KEY=$SECRET_KEY
DATA_ENCRYPTION_KEY=$DATA_ENCRYPTION_KEY
ADMIN_PASSWORD=$ADMIN_PASS
# AI_API_KEY=sk-...
EOF
  ok ".env created with generated secrets"
fi
chmod 600 "$APP_DIR/.env"

# config.yml holds only non-secret settings.
python3 - "$SITE_NAME" "$PUBLIC_URL" "$LANG_CHOICE" <<'PY'
import re, sys
import yaml

name, domain, lang = sys.argv[1:4]

with open("config.yml", encoding="utf-8") as f:
    c = f.read()

def repl_line(pattern, replacement_prefix, value):
    """Replace a YAML line safely — re.escape prevents backslash/group issues
    in the replacement string when value comes from user input."""
    global c
    def _replacer(m):
        return replacement_prefix + '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
    c = re.sub(pattern, _replacer, c, count=1, flags=re.M)

repl_line(r'^(\s*name:\s*).*$',             '  name: ',             name)
repl_line(r'^(\s*domain:\s*).*$',           '  domain: ',           domain)
repl_line(r'^(\s*language:\s*).*$',         '  language: ',         lang)
# Scrub secrets from config.yml — they now come from .env.
c = re.sub(r'^(\s*secret_key:\s*).*$',       r'\g<1>""  # set via .env (SECRET_KEY)',  c, count=1, flags=re.M)
c = re.sub(r'^(\s*default_password:\s*).*$', r'\g<1>""  # set via .env (ADMIN_PASSWORD)', c, count=1, flags=re.M)

# Documents (doesn't enforce — this is a plain YAML comment, not a config
# value) the attribution term this install is licensed under. Prepended once;
# left alone on repeat runs (e.g. updates) so it's never duplicated.
SEP = "# " + ("─" * 47)
ATTRIBUTION_NOTICE = (
    SEP + "\n"
    "#  Licensing: Apache License 2.0 + attribution (LICENSE §10)\n"
    "#  The \"Powered by Reola Support\" credit and link to\n"
    "#  https://github.com/cruciblelab/Reola-Support must stay visible in\n"
    "#  the admin panel, and the same credit is required on any public\n"
    "#  redistribution or reuse of this project. See LICENSE for details.\n"
    + SEP + "\n\n"
)
if not c.startswith(ATTRIBUTION_NOTICE):
    c = ATTRIBUTION_NOTICE + c

with open("config.yml", "w", encoding="utf-8") as f:
    f.write(c)
print("config.yml updated")
PY
ok "config.yml written (site name, language); secrets stored in .env"

# Encrypt any pre-existing plaintext data (idempotent; no-op on fresh installs).
step "Encrypting existing data at rest"
if [ -f "$APP_DIR/data/support.db" ]; then
  ( set -a; . "$APP_DIR/.env"; set +a; "$APP_DIR/venv/bin/python" migrate_encrypt.py ) || warn "Encryption migration skipped"
else
  ok "Fresh install — data is encrypted automatically as it is written"
fi

# The terminal control panel (`python -m server.console control`) can ban
# IPs, close conversations, and lock the entire web admin panel, so it asks
# for its own password rather than trusting server shell access alone (see
# server/console_password.py for why that's worth having even though it's
# not a hard boundary). Generating it here — once, idempotently — means an
# operator gets a working credential on day one instead of hitting a blank
# "set a password" prompt the first time they reach for the panel during an
# incident, which is exactly the wrong moment to be inventing one.
step "Setting terminal control-panel password"
CONSOLE_PW_OUTPUT="$( set -a; . "$APP_DIR/.env"; set +a; "$APP_DIR/venv/bin/python" - <<'PY'
from server.database import init_db
from server import console_password
import secrets

init_db()
if console_password.is_set():
    print("ALREADY_SET")
else:
    pw = secrets.token_urlsafe(18)
    console_password.set_password(pw)
    print("GENERATED:" + pw)
PY
)" || warn "Could not set the control-panel password automatically — it'll be requested on first \`console control\` launch instead"

case "$CONSOLE_PW_OUTPUT" in
  GENERATED:*)
    CONSOLE_PW="${CONSOLE_PW_OUTPUT#GENERATED:}"
    echo
    echo "  ${Y}${B}Terminal control-panel password:${X} ${B}${CONSOLE_PW}${X}"
    echo "  ${Y}Save this now — it will not be shown again.${X}"
    echo "  Launch the panel with: ${APP_DIR}/venv/bin/python -m server.console control"
    echo
    ;;
  ALREADY_SET)
    ok "Control-panel password already set — leaving it as-is"
    ;;
  *)
    ;;
esac

# ── 6. Systemd service ────────────────────────────────────────────────────────
step "Setting up auto-start service"

# Run as a dedicated, unprivileged system account rather than root — a
# compromise of the app (or one of its dependencies) shouldn't hand over the
# whole machine. Idempotent: a re-run on an existing install just reuses it.
if ! getent group "$SERVICE_GROUP" >/dev/null 2>&1; then
  groupadd --system "$SERVICE_GROUP"
fi
if ! getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --gid "$SERVICE_GROUP" --no-create-home \
    --shell /usr/sbin/nologin --home-dir "$APP_DIR" "$SERVICE_USER"
fi

# Lock down data directory and DB file (defense-in-depth alongside encryption),
# then hand the whole app directory — venv, code, data, .env — to the service
# account. Covers fresh installs and upgrades of a previously root-run install.
mkdir -p "$APP_DIR/data"
chmod 700 "$APP_DIR/data"
[ -f "$APP_DIR/data/support.db" ] && chmod 600 "$APP_DIR/data/support.db"
[ -f "$APP_DIR/.env" ] && chmod 600 "$APP_DIR/.env"
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$APP_DIR"

cat > "/etc/systemd/system/${SERVICE}.service" <<EOF
[Unit]
Description=Reola Support Live Chat
After=network.target

[Service]
User=$SERVICE_USER
Group=$SERVICE_GROUP
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/venv/bin/uvicorn server.main:app --host 127.0.0.1 --port $APP_PORT --loop uvloop --http httptools
Restart=always
RestartSec=5
# Hardening — runs unprivileged, with most of the filesystem and kernel
# surface locked down. ReadWritePaths is required because ProtectSystem=strict
# would otherwise make even \$APP_DIR read-only (it needs to write data/).
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=$APP_DIR
ProtectHome=true
ProtectKernelModules=true
ProtectKernelTunables=true
ProtectControlGroups=true
RestrictSUIDSGID=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1
systemctl restart "$SERVICE"

# Actively poll /health rather than just checking systemd's own "active"
# state — a process can stay "active" while every request fails (e.g. a
# broken migration on boot), which `systemctl is-active` alone would miss.
# Bounded at 30s so a genuinely slow first boot isn't mistaken for a crash.
HEALTH_OK=0
for _ in $(seq 1 30); do
  if curl -fsS --max-time 2 "http://127.0.0.1:${APP_PORT}/health" >/dev/null 2>&1; then
    HEALTH_OK=1
    break
  fi
  sleep 1
done

if [ "$HEALTH_OK" = "1" ]; then
  ok "Service is running as unprivileged user '$SERVICE_USER' (auto-start enabled)"
  [ -n "$ROLLBACK_BACKUP_DIR" ] && rm -rf "$ROLLBACK_BACKUP_DIR" 2>/dev/null || true
elif [ "$IS_UPDATE" = "1" ] && [ -n "$ROLLBACK_BACKUP_DIR" ]; then
  err "Updated service failed its health check within 30s — rolling back to the previous version."
  if rollback_application_files; then
    systemctl restart "$SERVICE"
    sleep 2
    if systemctl is-active --quiet "$SERVICE"; then
      ok "Rolled back successfully — the previous version is running again."
    else
      err "Rollback restart also failed. Check logs:  journalctl -u $SERVICE -n 40"
    fi
  else
    err "No rollback backup was available — cannot automatically revert. Check logs:  journalctl -u $SERVICE -n 40"
  fi
  rm -rf "$ROLLBACK_BACKUP_DIR" 2>/dev/null || true
  exit 1
else
  err "Service failed to start. Check logs:  journalctl -u $SERVICE -n 40"
  exit 1
fi

# Optional CPU/RAM cap, driven by config.yml (server.resource_limits).
# Disabled by default; off unless the user turns it on and reruns this script
# (or apply-resource-limits.sh directly after editing config.yml).
if [ -f "$APP_DIR/apply-resource-limits.sh" ]; then
  bash "$APP_DIR/apply-resource-limits.sh" || warn "Resource-limit step skipped (see output above)"
fi

# ── 7. Web Server Detection + Configuration ───────────────────────────────────

# Detect which web server is active or installed
detect_webserver() {
  if systemctl is-active --quiet nginx 2>/dev/null; then echo "nginx"
  elif systemctl is-active --quiet apache2 2>/dev/null; then echo "apache2"
  elif systemctl is-active --quiet caddy 2>/dev/null; then echo "caddy"
  elif command -v nginx &>/dev/null; then echo "nginx"
  elif command -v apache2 &>/dev/null; then echo "apache2"
  elif command -v caddy &>/dev/null; then echo "caddy"
  else echo "none"
  fi
}

# Build nginx allow/deny lines for a given set of IPs
# Usage: build_nginx_ip_block "1.2.3.4,5.6.7.8" "        "
build_nginx_ip_block() {
  local ips="$1"
  local indent="${2:-        }"
  local block=""
  IFS=',' read -ra _ip_arr <<< "$ips"
  for _ip in "${_ip_arr[@]}"; do
    _ip="${_ip// /}"  # strip spaces
    [ -z "$_ip" ] && continue
    block+="${indent}allow ${_ip};"$'\n'
  done
  block+="${indent}deny all;"
  echo "$block"
}

# Build Apache Allow/Deny directives
build_apache_ip_block() {
  local ips="$1"
  local indent="${2:-        }"
  local block="${indent}Require ip"
  IFS=',' read -ra _ip_arr <<< "$ips"
  for _ip in "${_ip_arr[@]}"; do
    _ip="${_ip// /}"
    [ -z "$_ip" ] && continue
    block+=" ${_ip}"
  done
  echo "$block"
}

# Print a manual nginx snippet and exit the proxy-setup section
print_manual_snippet() {
  echo
  echo "${Y}Manual proxy configuration — copy and paste this into your web server:${X}"
  echo
  echo "─── nginx ────────────────────────────────────────────────────────────────────"
  cat <<SNIPPET
server {
    listen 80;
    server_name YOUR_DOMAIN;
    client_max_body_size 25M;

    location / {
        proxy_pass http://127.0.0.1:${APP_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 3600;
    }
}
SNIPPET
  echo "──────────────────────────────────────────────────────────────────────────────"
  echo
}

# Configure nginx as reverse proxy
configure_nginx() {
  local domain="$1"
  local port="$2"
  local admin_ip="$3"
  local cfg_site="/etc/nginx/sites-available/reola-support"
  local cfg_http="/etc/nginx/conf.d/reola-support.conf"

  if [ -f "$cfg_site" ]; then
    warn "Existing nginx config found at $cfg_site — updating it."
  fi

  # rate-limit zone must live in the http{} context
  # /etc/nginx/conf.d/ files are included inside http{} by Ubuntu's nginx.conf
  cat > "$cfg_http" <<'NGXHTTP'
# Reola Support — rate-limit zone (http context)
limit_req_zone $binary_remote_addr zone=st_login:10m rate=10r/m;
NGXHTTP

  # Build the admin IP block for nginx (or empty string if no restriction)
  local admin_block=""
  if [ -n "$admin_ip" ]; then
    admin_block="$(build_nginx_ip_block "$admin_ip" "        ")"$'\n'
  fi

  # Proxy header snippet (reused in multiple locations)
  local proxy_headers
  proxy_headers='        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;'

  cat > "$cfg_site" <<NGXEOF
# Reola Support — reverse proxy
# Generated by reola-support.sh on $(date -u +"%Y-%m-%d %T UTC")

server {
    listen 80;
    server_name ${domain};
    client_max_body_size 25M;

    # Hide nginx version
    server_tokens off;

    # Security headers
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    add_header X-XSS-Protection "1; mode=block" always;

    # Cache static assets served by the app
    location /static/ {
        proxy_pass http://127.0.0.1:${port};
        proxy_set_header Host \$host;
        expires 7d;
        add_header Cache-Control "public, max-age=604800";
    }

    # Rate-limit the login endpoint (zone defined in /etc/nginx/conf.d/reola-support.conf)
    location /api/admin/login {
        limit_req zone=st_login burst=5 nodelay;
        proxy_pass http://127.0.0.1:${port};
${proxy_headers}
    }

    # Admin panel — optional IP restriction
    location /admin {
${admin_block}        proxy_pass http://127.0.0.1:${port};
${proxy_headers}
    }

    # Admin API — optional IP restriction
    location /api/admin {
${admin_block}        proxy_pass http://127.0.0.1:${port};
${proxy_headers}
    }

    # Everything else (WebSocket-capable)
    location / {
        proxy_pass http://127.0.0.1:${port};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 3600;
    }
}
NGXEOF

  ln -sf "$cfg_site" "/etc/nginx/sites-enabled/reola-support"

  if nginx -t >/dev/null 2>&1; then
    systemctl reload nginx
    ok "nginx configured ($domain → 127.0.0.1:$port)"
  else
    err "nginx configuration test failed. Review:  nginx -t"
    exit 1
  fi
}

# Configure apache2 as reverse proxy
configure_apache() {
  local domain="$1"
  local port="$2"
  local admin_ip="$3"
  local cfg="/etc/apache2/sites-available/reola-support.conf"

  if [ -f "$cfg" ]; then
    warn "Existing apache2 config found at $cfg — updating it."
  fi

  # Enable required modules
  a2enmod proxy proxy_http rewrite headers >/dev/null 2>&1
  ok "Apache modules enabled: proxy proxy_http rewrite headers"

  local admin_block_text
  if [ -n "$admin_ip" ]; then
    admin_block_text="$(build_apache_ip_block "$admin_ip" "            ")"
  else
    admin_block_text="            Require all granted"
  fi

  cat > "$cfg" <<APACHEEOF
# Reola Support — reverse proxy
# Generated by reola-support.sh on $(date -u +"%Y-%m-%d %T UTC")

<VirtualHost *:80>
    ServerName ${domain}

    ProxyPreserveHost On
    ProxyPass        / http://127.0.0.1:${port}/
    ProxyPassReverse / http://127.0.0.1:${port}/

    RequestHeader set X-Forwarded-Proto "http"

    # Admin panel — optional IP restriction
    <Location /admin>
${admin_block_text}
    </Location>

    # Admin API — optional IP restriction
    <Location /api/admin>
${admin_block_text}
    </Location>
</VirtualHost>
APACHEEOF

  a2ensite reola-support >/dev/null 2>&1
  systemctl reload apache2
  ok "apache2 configured ($domain → 127.0.0.1:$port)"
}

# Configure Caddy as reverse proxy
configure_caddy() {
  local domain="$1"
  local port="$2"
  local admin_ip="$3"

  # Caddy handles SSL automatically — no certbot needed
  local caddy_conf_dir="/etc/caddy/conf.d"
  local caddy_target
  if [ -d "$caddy_conf_dir" ]; then
    caddy_target="$caddy_conf_dir/reola-support.conf"
  else
    caddy_target="/etc/caddy/Caddyfile"
    warn "No /etc/caddy/conf.d/ found — appending to $caddy_target"
  fi

  # Build admin IP restriction block for Caddy
  local ip_restriction=""
  if [ -n "$admin_ip" ]; then
    local allow_list=""
    IFS=',' read -ra _ip_arr <<< "$admin_ip"
    for _ip in "${_ip_arr[@]}"; do
      _ip="${_ip// /}"
      [ -z "$_ip" ] && continue
      allow_list+=" ${_ip}"
    done
    ip_restriction="
    # Admin IP restriction
    @admin_blocked {
        path /admin* /api/admin*
        not remote_ip${allow_list}
    }
    respond @admin_blocked 403"
  fi

  # Note: caddy-ratelimit is a third-party plugin; we include the config
  # but note it requires the plugin to be compiled in.
  local caddy_block
  caddy_block="
# Reola Support — generated by reola-support.sh on $(date -u +"%Y-%m-%d %T UTC")
${domain} {
    reverse_proxy 127.0.0.1:${port}
${ip_restriction}

    # Rate limiting on login requires the caddy-ratelimit plugin.
    # If not installed, remove this block.
    # rate_limit {
    #     zone st_login {
    #         match path /api/admin/login
    #         key {remote_host}
    #         events 10
    #         window 1m
    #     }
    # }
}
"

  if [ "$caddy_target" = "/etc/caddy/Caddyfile" ]; then
    echo "$caddy_block" >> "$caddy_target"
  else
    echo "$caddy_block" > "$caddy_target"
  fi

  systemctl reload caddy 2>/dev/null || systemctl restart caddy 2>/dev/null || true
  ok "Caddy configured ($domain → 127.0.0.1:$port) — SSL handled automatically by Caddy"
}

# Obtain SSL via certbot (nginx or apache only; caddy handles it natively)
get_ssl() {
  local webserver="$1"   # "nginx" or "apache2" / "apache"
  local domain="$2"
  local email="$3"

  if [ -z "$email" ]; then
    warn "No email provided — SSL skipped. Run later:"
    warn "  certbot --${webserver} -d ${domain}"
    return
  fi

  step "Obtaining SSL certificate (Let's Encrypt)"

  # certbot uses --apache flag for apache2
  local certbot_plugin="--${webserver}"
  [ "$webserver" = "apache2" ] && certbot_plugin="--apache"

  if certbot "$certbot_plugin" -d "$domain" \
      --non-interactive --agree-tos -m "$email" --redirect >/dev/null 2>&1; then
    ok "HTTPS enabled (certificate auto-renews)"
  else
    warn "SSL certificate failed. Is your domain's DNS pointing to this server?"
    warn "Run manually once DNS propagates:  certbot ${certbot_plugin} -d ${domain}"
  fi
}

# ── Main proxy-setup logic ────────────────────────────────────────────────────
step "Web server detection + configuration"

if [ "${SKIP_PROXY:-}" = "yes" ] || [ -z "$DOMAIN" ]; then
  if [ "${SKIP_PROXY:-}" = "yes" ]; then
    info "SKIP_PROXY=yes — skipping web server setup."
  else
    info "No domain provided — skipping web server setup."
  fi
  print_manual_snippet
else
  WEB_SERVER="$(detect_webserver)"
  info "Detected web server: ${WEB_SERVER:-none}"

  if [ "$WEB_SERVER" = "none" ]; then
    echo
    read -rp "  No web server found. Install nginx for automatic HTTPS setup? [Y/n]: " _install_nginx
    _install_nginx="${_install_nginx:-Y}"
    if [[ "$_install_nginx" =~ ^[Yy]$ ]]; then
      apt-get install -y -qq nginx certbot python3-certbot-nginx >/dev/null
      ok "nginx and certbot installed"
      WEB_SERVER="nginx"
      systemctl enable nginx >/dev/null 2>&1
      systemctl start nginx
    else
      warn "Skipping web server installation."
      print_manual_snippet
      WEB_SERVER=""
    fi
  fi

  case "$WEB_SERVER" in
    nginx)
      # Install certbot for nginx if not already present
      if ! command -v certbot &>/dev/null; then
        apt-get install -y -qq certbot python3-certbot-nginx >/dev/null
      fi
      configure_nginx "$DOMAIN" "$APP_PORT" "$ADMIN_IP"
      get_ssl "nginx" "$DOMAIN" "$EMAIL"
      ;;
    apache2|apache)
      if ! command -v certbot &>/dev/null; then
        apt-get install -y -qq certbot python3-certbot-apache >/dev/null
      fi
      configure_apache "$DOMAIN" "$APP_PORT" "$ADMIN_IP"
      get_ssl "apache2" "$DOMAIN" "$EMAIL"
      ;;
    caddy)
      # Caddy manages its own SSL — no certbot
      configure_caddy "$DOMAIN" "$APP_PORT" "$ADMIN_IP"
      ;;
    *)
      # User declined nginx install — snippet already printed above
      ;;
  esac
fi

# ── 8. Firewall ───────────────────────────────────────────────────────────────
step "Configuring firewall"

fw_ports=(22 80 443)
if [ -n "$EXTRA_PORTS" ]; then
  IFS=',' read -ra _extra_arr <<< "$EXTRA_PORTS"
  for p in "${_extra_arr[@]}"; do
    p="$(echo "$p" | tr -d '[:space:]')"
    [ -n "$p" ] && fw_ports+=("$p")
  done
fi

# If ufw is still inactive, enabling it below closes every externally-reachable
# port on this machine except the ones in fw_ports — including any *other*
# project already running on this shared VDS. Detect that case and warn before
# it happens instead of silently cutting another service off the network;
# EXTRA_PORTS is how an operator keeps it open (loopback-only ports are never
# externally reachable regardless of ufw, so they're excluded from the check).
if ! ufw status 2>/dev/null | grep -q "Status: active"; then
  unknown_ports=()
  while read -r addr; do
    [ -z "$addr" ] && continue
    case "$addr" in 127.0.0.1:*|\[::1\]:*) continue ;; esac
    p="${addr##*:}"
    known=0
    for kp in "${fw_ports[@]}" "$APP_PORT"; do [ "$p" = "$kp" ] && known=1 && break; done
    [ "$known" -eq 0 ] && unknown_ports+=("$p")
  done < <(ss -tln 2>/dev/null | awk 'NR>1 {print $4}' | sort -u)

  if [ "${#unknown_ports[@]}" -gt 0 ]; then
    joined=$(printf '%s,' "${unknown_ports[@]}"); joined="${joined%,}"
    warn "ufw is currently inactive, and something else on this server is listening on: ${unknown_ports[*]}"
    warn "Enabling ufw now will block those ports externally unless you list them. If that's"
    warn "another project on this shared VDS, press Ctrl+C and re-run with:"
    warn "  EXTRA_PORTS=$joined bash reola-support.sh"
    warn "Continuing in 8s — Ctrl+C to abort..."
    sleep 8
  fi
fi

for p in "${fw_ports[@]}"; do
  ufw allow "$p" >/dev/null 2>&1 || true
done
yes | ufw enable >/dev/null 2>&1 || true
ok "Ports opened (${fw_ports[*]})"

# ── 9. Fail2ban — ban IPs that brute-force the admin login ─────────────────────
step "Configuring Fail2ban for login protection"
if apt-get install -y -qq fail2ban >/dev/null 2>&1; then
  # Filter: match the AUTH_FAIL lines written by the app's security log.
  cat > /etc/fail2ban/filter.d/reola-support.conf <<'F2BFILTER'
[Definition]
failregex = ^.*AUTH_FAIL ip=<HOST> user=.*$
ignoreregex =
F2BFILTER

  # Jail: 5 failures within 10 min → ban for 1 hour.
  cat > /etc/fail2ban/jail.d/reola-support.conf <<F2BJAIL
[reola-support]
enabled  = true
filter   = reola-support
logpath  = $APP_DIR/data/security.log
maxretry = 5
findtime = 600
bantime  = 3600
F2BJAIL

  # Ensure the log file exists so fail2ban can start watching it. The app
  # itself (running as $SERVICE_USER, see step 6) usually creates this file
  # first, but chown explicitly so it's writable by the app either way.
  mkdir -p "$APP_DIR/data"
  touch "$APP_DIR/data/security.log"
  chown "$SERVICE_USER:$SERVICE_GROUP" "$APP_DIR/data/security.log" 2>/dev/null || true
  systemctl enable fail2ban >/dev/null 2>&1 || true
  systemctl restart fail2ban >/dev/null 2>&1 || true
  if systemctl is-active --quiet fail2ban; then
    ok "Fail2ban active (5 failed logins in 10 min → 1 hour ban)"
  else
    warn "Fail2ban installed but not running. Check:  systemctl status fail2ban"
  fi
else
  warn "Fail2ban could not be installed — login brute-force protection skipped."
fi

# ── Summary ───────────────────────────────────────────────────────────────────
SERVER_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
PANEL_URL="${DOMAIN:+https://$DOMAIN/admin}"; PANEL_URL="${PANEL_URL:-http://$SERVER_IP:$APP_PORT/admin}"
echo
echo "${G}${W}════════════════════════════════════════════════${X}"
echo "${G}${W}   Reola Support installed and running!${X}"
echo "${G}${W}════════════════════════════════════════════════${X}"
echo
echo "  ${W}Admin panel:${X}   $PANEL_URL"
echo "  ${W}Username:${X}      admin"
if [ "${GENERATED_PASS:-0}" = "1" ]; then
  echo "  ${W}Password:${X}      ${Y}$ADMIN_PASS${X}   ${R}← save this! auto-generated${X}"
elif [ -n "$ADMIN_PASS" ]; then
  echo "  ${W}Password:${X}      (the password you set)"
else
  echo "  ${W}Password:${X}      (unchanged)"
fi
echo "  ${W}Language:${X}      $LANG_CHOICE"
if [ -n "$ADMIN_IP" ]; then
  echo "  ${W}Admin IP restriction:${X} $ADMIN_IP"
fi
echo
echo "  ${C}Security:${X}"
echo "    • Messages, names, emails & notes encrypted at rest (AES)"
echo "    • Secrets stored in $APP_DIR/.env (chmod 600)"
echo "    • Runs as unprivileged system user '$SERVICE_USER' (not root)"
echo "    • Security headers + login rate limiting via reverse proxy"
echo "    • Fail2ban bans brute-force login attempts"
if [ -n "$ADMIN_IP" ]; then
  echo "    • Admin panel restricted to: $ADMIN_IP"
fi
echo
echo "  ${C}Using the e-mail sign-up / marketing feature?${X}"
echo "    • Turning it on (Admin → E-mail) sends real mail from whatever"
echo "      address you configure there. Before you do, ask whoever manages"
echo "      that address's domain DNS to add SPF, DKIM and DMARC records —"
echo "      without them, mail lands in spam (or gets rejected outright) no"
echo "      matter how correctly SMTP is configured here."
echo "    • This installer can't set those records up for you — it only"
echo "      configures the reverse proxy/TLS for $([ -n "$DOMAIN" ] && echo "$DOMAIN" || echo "your web domain"), which is unrelated DNS. Your SMTP"
echo "      provider's dashboard will give you the exact values to publish."
echo
echo "  ${C}Useful commands:${X}"
echo "    Status:     systemctl status $SERVICE"
echo "    Logs:       journalctl -u $SERVICE -f"
echo "    Restart:    systemctl restart $SERVICE"
echo "    Update:     re-run the same install command you used (or re-run this script directly)"
echo "    Banned IPs: fail2ban-client status reola-support"
echo
if [ -z "$DOMAIN" ]; then
  warn "No domain provided. Access the panel via IP for now:"
  warn "  http://$SERVER_IP:$APP_PORT/admin   (re-run with a domain for HTTPS)"
fi
echo
