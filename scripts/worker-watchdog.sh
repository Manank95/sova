#!/usr/bin/env bash
# Sova worker watchdog (fallback for hosts that run the worker from the host venv instead of
# `docker compose up -d worker`). Installed into the user's crontab by
# `make worker-watchdog-install` as `*/5 * * * *` + `@reboot`:
#
#   - if the compose `worker` service is running, do nothing (never a second worker);
#   - if a `sova.worker.main` process is alive, do nothing;
#   - otherwise start `make worker` under nohup, appending to data/worker.log.
#
# Cron runs with a minimal PATH and no shell profile, so uv/docker are located explicitly.
# Remove with `make worker-watchdog-remove`. Logs: data/worker.log (gitignored).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="${SOVA_WORKER_LOG:-$REPO/data/worker.log}"
# Extend (not override) PATH: cron gives /usr/bin:/bin only, uv lives in ~/.local/bin.
export PATH="${PATH:-/usr/bin:/bin}:$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin"

mkdir -p "$(dirname "$LOG")"
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# 1. The compose worker owns the job when it is running.
if command -v docker >/dev/null 2>&1; then
  if docker compose -f "$REPO/compose.yaml" ps --status running --services 2>/dev/null \
      | grep -qx worker; then
    exit 0
  fi
fi

# 2. A host-venv worker is already alive (pgrep -f matches the python -m module path).
if pgrep -f "sova\.worker\.main" >/dev/null 2>&1; then
  exit 0
fi

# 3. Nothing is running: start one. nohup + setsid detaches it from cron's session.
echo "$(stamp) watchdog: no worker running; starting \`make worker\` (log: $LOG)" >> "$LOG"
cd "$REPO"
setsid nohup make worker >> "$LOG" 2>&1 < /dev/null &
echo "$(stamp) watchdog: started pid $!" >> "$LOG"
