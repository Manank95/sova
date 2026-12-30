"""Worker liveness file (`data/worker-heartbeat.json`).

The worker's main thread rewrites this small JSON document every minute (`sova.worker.main`):
when it was written, the process and host, when the process started, whether the database
answered `SELECT 1`, and the next fire time of every scheduled job. Two readers:

- the compose healthcheck: `python -m sova.worker.heartbeat` exits 0 while the file is
  younger than `DEFAULT_MAX_AGE_S` (three missed beats) AND its `health` is `ok`; 1 when
  the beat is missing/stale or the worker itself reported `unhealthy` (`problems` says why:
  the scheduler has a job overdue by more than `STALL_GRACE_S`, or an `agent_runs` row has
  been `running` for longer than `STUCK_RUN_S` - a wedged job). The watchdog
  (scripts/worker-watchdog.sh) restarts an `unhealthy` compose worker;
- `sova worker status` (sova.worker.status), which also joins the last `agent_runs` row per job.

A file, not a DB row, so a database outage never makes the worker look dead and the host
can read the container's heartbeat through the `./data` bind mount. The write is atomic
(temp file + rename) so a reader never sees a half-written document.
"""

from __future__ import annotations

import json
import os
import socket
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

HEARTBEAT_FILENAME = "worker-heartbeat.json"
DEFAULT_INTERVAL_S = 60
DEFAULT_MAX_AGE_S = 180  # three missed beats -> unhealthy
STALL_GRACE_S = 300  # a job overdue by more than this -> the scheduler thread is stalled
STUCK_RUN_S = 3 * 3600  # an agent_runs row `running` longer than this -> a wedged job


def data_dir(settings=None) -> Path:
    """`SOVA_DATA_DIR`, else `<repo>/data` (gitignored). Inside the compose image the repo
    root is /app, so this is /app/data — bind-mounted from ./data on the host."""
    from sova.config import REPO_ROOT, get_settings

    s = settings or get_settings()
    configured = getattr(s, "data_dir", "") or ""
    return Path(configured) if configured else REPO_ROOT / "data"


def heartbeat_path(settings=None) -> Path:
    return data_dir(settings) / HEARTBEAT_FILENAME


def write_heartbeat(
    path: Path,
    *,
    now: datetime | None = None,
    started_at: datetime | None = None,
    db_status: str = "unknown",
    next_runs=(),
    scheduler_running: bool | None = None,
    problems: list[str] | tuple[str, ...] = (),
    strategy_faults: dict[str, dict] | None = None,
) -> dict:
    """Atomically write the liveness document and return it. `problems` is the worker's
    own verdict on itself (stalled scheduler, wedged job); non-empty -> `health: unhealthy`."""
    now = now or datetime.now(UTC)
    payload = {
        "ts": now.isoformat(timespec="seconds"),
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "started_at": started_at.isoformat(timespec="seconds") if started_at else None,
        "uptime_s": int((now - started_at).total_seconds()) if started_at else None,
        "db": db_status,
        "scheduler_running": scheduler_running,
        "health": "unhealthy" if problems else "ok",
        "problems": [str(p) for p in problems],
        # What is wrong with strategies in this worker ({key: {out, why}}). Not a health problem:
        # a restart does not mend a folder.
        "strategy_faults": dict(strategy_faults or {}),
        "next_runs": [
            {"job": key, "at": at.isoformat(timespec="seconds") if at else None}
            for key, at in next_runs
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)  # works even when a previous beat was written by another uid
    return payload


def read_heartbeat(path: Path) -> dict | None:
    """The last beat, or None when the file is missing or unreadable."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "ts" in data else None


def heartbeat_time(beat: dict | None) -> datetime | None:
    if not beat:
        return None
    try:
        ts = datetime.fromisoformat(str(beat["ts"]))
    except (KeyError, ValueError):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def heartbeat_age(beat: dict | None, now: datetime | None = None) -> timedelta | None:
    ts = heartbeat_time(beat)
    if ts is None:
        return None
    return (now or datetime.now(UTC)) - ts


def is_fresh(
    beat: dict | None, max_age_s: int = DEFAULT_MAX_AGE_S, now: datetime | None = None
) -> bool:
    age = heartbeat_age(beat, now)
    return age is not None and timedelta(0) <= age <= timedelta(seconds=max_age_s)


def problems_of(beat: dict | None) -> list[str]:
    """The worker's self-reported problems (empty for a healthy beat or a pre-health beat)."""
    if not beat:
        return []
    listed = beat.get("problems") or []
    if beat.get("health") == "unhealthy" and not listed:
        listed = ["worker reported unhealthy without detail"]
    return [str(p) for p in listed]


def strategy_faults(beat: dict | None) -> dict[str, tuple[bool, str]]:
    """{strategy: (it does not run at all, why)} as the worker last reported it."""
    listed = (beat or {}).get("strategy_faults")
    return {
        str(key): (bool(f.get("out", True)), str(f.get("why", "")))
        for key, f in (listed if isinstance(listed, dict) else {}).items()
        if isinstance(f, dict)
    }


def check(path: Path | None = None, max_age_s: int = DEFAULT_MAX_AGE_S) -> int:
    """Healthcheck entry point: 0 when the heartbeat is fresh and the worker reports
    `health: ok`, 1 otherwise (one line out: stale/missing, or the worker's own problems)."""
    path = path or heartbeat_path()
    beat = read_heartbeat(path)
    age = heartbeat_age(beat)
    if beat is None:
        print(f"UNHEALTHY no heartbeat at {path}")
        return 1
    if not is_fresh(beat, max_age_s):
        print(f"UNHEALTHY heartbeat {int(age.total_seconds())}s old (> {max_age_s}s) at {path}")
        return 1
    problems = problems_of(beat)
    if problems:
        age_s = int(age.total_seconds())
        print(f"UNHEALTHY worker reports: {'; '.join(problems)} (beat {age_s}s old)")
        return 1
    print(f"OK heartbeat {int(age.total_seconds())}s old, db={beat.get('db')}")
    return 0


if __name__ == "__main__":
    sys.exit(check())
