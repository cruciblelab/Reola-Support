#!/usr/bin/env bash
#
# Reola Support — apply CPU/RAM caps from config.yml to the running service.
#
# systemd does not read config.yml itself, so a plain `systemctl restart`
# will NOT pick up changes to limits.resource_limits below — it just
# restarts with whatever limits are already on disk. Run this script
# instead after editing config.yml; it regenerates the systemd drop-in
# from config.yml and restarts the service for you.
#
# Usage (as root, from the app directory):
#   sudo bash apply-resource-limits.sh
#
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE="${SERVICE:-reola-support}"
CONFIG_FILE="${REOLA_SUPPORT_CONFIG:-$APP_DIR/config.yml}"
DROPIN_DIR="/etc/systemd/system/${SERVICE}.service.d"
DROPIN_FILE="$DROPIN_DIR/resource-limits.conf"

if [ "$EUID" -ne 0 ]; then
  echo "Run this as root (sudo bash apply-resource-limits.sh)" >&2
  exit 1
fi

PYTHON="$APP_DIR/venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"

read -r ENABLED CPU_PERCENT MEMORY_MB <<EOF
$("$PYTHON" - "$CONFIG_FILE" <<'PY'
import sys, yaml
path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
except FileNotFoundError:
    raw = {}
rl = ((raw.get("server") or {}).get("resource_limits") or {})
enabled = bool(rl.get("enabled", False))
cpu = rl.get("cpu_percent", "")
mem = rl.get("memory_mb", "")
print(enabled, cpu if cpu != "" else "-", mem if mem != "" else "-")
PY
)
EOF

mkdir -p "$DROPIN_DIR"

if [ "$ENABLED" != "True" ]; then
  rm -f "$DROPIN_FILE"
  echo "resource_limits disabled in config.yml — no CPU/RAM cap applied (drop-in removed if it existed)"
else
  {
    echo "[Service]"
    if [ "$CPU_PERCENT" != "-" ] && [ -n "$CPU_PERCENT" ]; then
      echo "CPUQuota=${CPU_PERCENT}%"
    fi
    if [ "$MEMORY_MB" != "-" ] && [ -n "$MEMORY_MB" ]; then
      echo "MemoryMax=${MEMORY_MB}M"
    fi
  } > "$DROPIN_FILE"
  echo "Wrote $DROPIN_FILE (CPUQuota=${CPU_PERCENT}%, MemoryMax=${MEMORY_MB}M)"
fi

systemctl daemon-reload
systemctl restart "$SERVICE"
sleep 1
if systemctl is-active --quiet "$SERVICE"; then
  echo "✓ $SERVICE restarted with current config.yml resource limits"
else
  echo "✗ $SERVICE failed to start. Check: journalctl -u $SERVICE -n 40" >&2
  exit 1
fi
