#!/usr/bin/env bash
# Sova gateway watchdog. Installed into the user's crontab by `sova service install`
# (`make service-install`) as `*/5 * * * *` + `@reboot`. systemd user services are not
# available on this host (lessons/0014), so cron owns the host gateway's lifecycle the way
# scripts/worker-watchdog.sh backs up the worker. Every run:
#
#   0. `data/gateway.paused` exists (`sova service pause`) -> do nothing;
#   1. a gateway is alive (the pid in data/gateway.json is a running `sova gateway`, or a
#      `sova gateway` process is found) -> do nothing;
#   2. otherwise start `sova gateway --host 127.0.0.1` under nohup, appending to
#      data/gateway.log. The gateway starts the compose `db` container itself when the
#      database is down, and waits for it.
#
# The bind is ALWAYS 127.0.0.1: the flag is passed here on purpose, so a non-loopback
# SOVA_API_HOST in .env cannot make an unattended start reachable from another machine.
# Reach it from elsewhere with `ssh -L 8000:127.0.0.1:8000 <host>`.
#
# `--dry-run` (or SOVA_GATEWAY_WATCHDOG_DRY_RUN=1) prints what it would do and starts
# nothing. Cron runs with a minimal PATH and no shell profile, so uv is located explicitly.
# Remove with `sova service remove`. Logs: data/gateway.log (gitignored), rotated to
# gateway.log.1 at 5 MiB whenever this script starts a gateway.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The data directory is the one the gateway and `sova service` use: SOVA_DATA_DIR from the
# environment, else from <repo>/.env (only that one line is read), else <repo>/data. A
# relative value is taken from the repository root (sova.ops.service.service_dir does the
# same), so `sova service pause` and this script always mean the same file.
DATA_DIR="${SOVA_DATA_DIR:-}"
if [ -z "$DATA_DIR" ] && [ -r "$REPO/.env" ]; then
  DATA_DIR="$(sed -n 's/^SOVA_DATA_DIR=//p' "$REPO/.env" | tail -n 1 | tr -d "\"'" | tr -d '\r')"
fi
DATA_DIR="${DATA_DIR:-$REPO/data}"
case "$DATA_DIR" in
  /*) ;;
  *) DATA_DIR="$REPO/$DATA_DIR" ;;
esac
LOG="${SOVA_GATEWAY_LOG:-$DATA_DIR/gateway.log}"
LOG_MAX_BYTES="${SOVA_GATEWAY_LOG_MAX_BYTES:-5242880}"  # 5 MiB, then one .1 copy is kept
PAUSE_FILE="${SOVA_GATEWAY_PAUSE_FILE:-$DATA_DIR/gateway.paused}"
STATE_FILE="${SOVA_GATEWAY_STATE_FILE:-$DATA_DIR/gateway.json}"
BIND_HOST="127.0.0.1"  # not configurable: see the header
DRY_RUN="${SOVA_GATEWAY_WATCHDOG_DRY_RUN:-0}"
if [ "${1:-}" = "--dry-run" ]; then
  DRY_RUN=1
fi
# Extend (not override) PATH: cron gives /usr/bin:/bin only, uv lives in ~/.local/bin.
# SOVA_GATEWAY_WATCHDOG_PATH_EXTRA replaces the extension (tests set it empty so that no
# real `uv` can be found and nothing can be started).
PATH_EXTRA="${SOVA_GATEWAY_WATCHDOG_PATH_EXTRA-$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin}"
export PATH="${PATH:-/usr/bin:/bin}${PATH_EXTRA:+:$PATH_EXTRA}"

stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }
log() {
  if [ "$DRY_RUN" = "1" ]; then
    echo "watchdog (dry run): $*"
  else
    mkdir -p "$(dirname "$LOG")"
    echo "$(stamp) watchdog: $*" >> "$LOG"
  fi
}

# 0. Paused on purpose: start nothing.
if [ -e "$PAUSE_FILE" ]; then
  [ "$DRY_RUN" = "1" ] && echo "watchdog (dry run): paused ($PAUSE_FILE); nothing to do"
  exit 0
fi

# 1. A gateway is alive. The state file's pid must still be a gateway: after a reboot the
#    number can belong to something else.
if [ -r "$STATE_FILE" ]; then
  pid="$(sed -n 's/.*"pid"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$STATE_FILE" | head -n 1)"
  if [ -n "$pid" ] && [ -r "/proc/$pid/cmdline" ] \
     && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -Eq "sova(\.cli)? gateway"; then
    [ "$DRY_RUN" = "1" ] && echo "watchdog (dry run): gateway pid $pid is alive; nothing to do"
    exit 0
  fi
fi
if [ "${SOVA_GATEWAY_WATCHDOG_SKIP_PGREP:-0}" != "1" ] \
   && pgrep -f "sova gateway" >/dev/null 2>&1; then
  [ "$DRY_RUN" = "1" ] && echo "watchdog (dry run): a 'sova gateway' process is alive; nothing to do"
  exit 0
fi

# 2. Nothing is serving: start one, bound to loopback.
CMD=(uv run --project "$REPO/backend" sova gateway --host "$BIND_HOST")
if [ "$DRY_RUN" = "1" ]; then
  echo "watchdog (dry run): would start: ${CMD[*]} (log: $LOG)"
  exit 0
fi
if ! command -v uv >/dev/null 2>&1; then
  log "cannot start the gateway: 'uv' is not on PATH ($PATH)"
  exit 1
fi
# Keep the log bounded: past LOG_MAX_BYTES the file becomes gateway.log.1 (one copy) and a
# new one is started. The gateway started below opens the new file.
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt "$LOG_MAX_BYTES" ]; then
  mv -f "$LOG" "$LOG.1"
  log "log rotated (previous: $LOG.1)"
fi
log "no gateway running; starting \`${CMD[*]}\` (log: $LOG)"
cd "$REPO"
setsid nohup "${CMD[@]}" >> "$LOG" 2>&1 < /dev/null &
log "started pid $!"
