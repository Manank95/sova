#!/usr/bin/env bash
# Sova worker watchdog. Installed into the user's crontab by `make worker-watchdog-install`
# as `*/5 * * * *` + `@reboot` (docs/operations.md "Start, stop, pause"). Every run:
#
#   0. `data/worker.paused` exists (make worker-pause / make worker-down) -> do nothing;
#   1. the compose `worker` service exists in ANY state (created / restarting / running /
#      exited / paused) -> compose owns the job: never start a second worker. If Docker
#      reports its health as `unhealthy` (stale heartbeat, stalled scheduler or a job wedged
#      for > 3 h - sova.worker.heartbeat) run `docker compose restart worker` and log it;
#   2. a `sova gateway` that owns the schedule is alive (data/gateway.json, written by the
#      gateway while it runs, names its pid and whether its in-process worker is on) -> do
#      nothing; likewise when a `sova.worker.main` process is alive on the host;
#   3. otherwise start `make worker` (host venv) under nohup, appending to data/worker.log.
#
# Cron runs with a minimal PATH and no shell profile, so uv/docker are located explicitly.
# Remove with `make worker-watchdog-remove`. Logs: data/worker.log (gitignored).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="${SOVA_WORKER_LOG:-$REPO/data/worker.log}"
PAUSE_FILE="${SOVA_WORKER_PAUSE_FILE:-$REPO/data/worker.paused}"
COMPOSE=(docker compose -f "$REPO/compose.yaml")
# Extend (not override) PATH: cron gives /usr/bin:/bin only, uv lives in ~/.local/bin.
export PATH="${PATH:-/usr/bin:/bin}:$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin"

mkdir -p "$(dirname "$LOG")"
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }
log() { echo "$(stamp) watchdog: $*" >> "$LOG"; }

# 0. Paused on purpose: neither start nor restart anything.
if [ -e "$PAUSE_FILE" ]; then
  exit 0
fi

# 1. The compose worker owns the job when it exists in any state.
if command -v docker >/dev/null 2>&1; then
  if "${COMPOSE[@]}" ps -a --services 2>/dev/null | grep -qx worker; then
    cid="$("${COMPOSE[@]}" ps -aq worker 2>/dev/null | head -n 1 || true)"
    health=""
    if [ -n "$cid" ]; then
      health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$cid" 2>/dev/null || true)"
    fi
    if [ "$health" = "unhealthy" ]; then
      log "compose worker $cid is unhealthy; running \`docker compose restart worker\`"
      if "${COMPOSE[@]}" restart worker >> "$LOG" 2>&1; then
        log "compose worker restarted"
      else
        log "compose worker restart FAILED (see above)"
      fi
    fi
    exit 0
  fi
fi

# 2. A gateway with its in-process worker owns the schedule (sova.gateway writes
#    data/gateway.json while running and removes it on exit; a stale file from a crash is
#    ignored once its pid is gone), or a host-venv worker is already alive (pgrep -f matches
#    the python -m module path).
GATEWAY_FILE="${SOVA_GATEWAY_FILE:-$REPO/data/gateway.json}"
if [ -f "$GATEWAY_FILE" ]; then
  gw_pid="$(sed -n 's/^[[:space:]]*"pid":[[:space:]]*\([0-9]*\).*/\1/p' "$GATEWAY_FILE" | head -n 1)"
  gw_worker="$(sed -n 's/^[[:space:]]*"worker":[[:space:]]*\(true\|false\).*/\1/p' "$GATEWAY_FILE" | head -n 1)"
  if [ -n "$gw_pid" ] && [ "$gw_worker" = "true" ] && kill -0 "$gw_pid" 2>/dev/null; then
    exit 0
  fi
fi
if pgrep -f "sova\.worker\.main" >/dev/null 2>&1; then
  exit 0
fi

# 3. Nothing is running: start one. nohup + setsid detaches it from cron's session.
log "no worker running; starting \`make worker\` (log: $LOG)"
cd "$REPO"
setsid nohup make worker >> "$LOG" 2>&1 < /dev/null &
log "started pid $!"
