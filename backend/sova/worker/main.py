"""Worker entrypoint: runs the scheduler and registered agent jobs.

Supervision (docs/operations.md "Start, stop, pause"): the process is meant to run under
`docker compose up -d worker` (restart: unless-stopped) or the cron watchdog
(scripts/worker-watchdog.sh). It therefore

- waits for Postgres at startup (`worker_db_wait_s`, default 5 min) instead of dying on the
  `depends_on` race after a reboot, and exits 1 only when the wait runs out — so the
  supervisor starts it again;
- survives a database outage while running: `_record_run` logs an unreachable database
  and the scheduler keeps ticking, the next fire of each job tries again;
- writes `data/worker-heartbeat.json` every minute from the main thread
  (sova.worker.heartbeat) for the compose healthcheck and `sova worker status`, and one
  `system.heartbeat` agent run every 5 minutes for the dashboard's freshness view. Each
  beat carries the worker's own health verdict (`health_problems`): `unhealthy` when the
  scheduler has a job overdue by more than 5 minutes (stalled thread) or an `agent_runs`
  row has been `running` for over 3 hours (wedged job); the compose healthcheck then fails
  and the watchdog restarts the container.

Every job registers the same way, at frequencies from Settings (`SOVA_CRON_*`; standard
crontab syntax incl. weekday numbering 0/7 = Sunday - providers/scheduler/local.py).
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from sova.config import get_settings
from sova.db import get_engine, session_scope
from sova.models import Agent, AgentRun
from sova.providers.base import SchedulerPort
from sova.providers.scheduler.local import LocalScheduler
from sova.services import audit
from sova.worker.heartbeat import (
    STALL_GRACE_S,
    STUCK_RUN_S,
    heartbeat_path,
    write_heartbeat,
)

log = logging.getLogger("sova.worker")

HEARTBEAT_AGENT_KEY = "system.heartbeat"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def _ensure_heartbeat_agent(session) -> Agent:
    agent = session.execute(
        select(Agent).where(Agent.key == HEARTBEAT_AGENT_KEY)
    ).scalar_one_or_none()
    if agent is None:
        agent = Agent(
            key=HEARTBEAT_AGENT_KEY,
            name="System heartbeat",
            kind="ingest",
            config={"schedule": "*/5 * * * *"},
        )
        session.add(agent)
        session.flush()
        audit.record(
            session,
            actor_kind="system",
            action="agent.created",
            object_type="agent",
            object_id=HEARTBEAT_AGENT_KEY,
        )
    return agent


def db_heartbeat() -> None:
    """One `system.heartbeat` agent run every 5 minutes (dashboard freshness). A database
    outage is logged in one line, never raised: the scheduler must keep running."""
    try:
        with session_scope() as session:
            agent = _ensure_heartbeat_agent(session)
            session.add(
                AgentRun(
                    agent_id=agent.id,
                    trigger="schedule",
                    status="succeeded",
                    finished_at=datetime.now(UTC),
                    output={"note": "worker alive"},
                )
            )
            audit.record(
                session,
                actor_kind="system",
                actor_id=HEARTBEAT_AGENT_KEY,
                action="agent.run.heartbeat",
                object_type="agent_run",
            )
    except OperationalError as exc:
        log.error("heartbeat run not recorded; database unreachable: %s", _one_line(exc))
        return
    log.info("heartbeat recorded")


def _one_line(exc: BaseException, limit: int = 200) -> str:
    return f"{type(exc).__name__}: {exc}".splitlines()[0][:limit]


def ping_db() -> None:
    """Raise unless Postgres answers `SELECT 1`."""
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))


def wait_for_db(
    timeout_s: float = 300,
    interval_s: float = 5,
    *,
    ping: Callable[[], None] = ping_db,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Retry `ping` every `interval_s` until it succeeds (True) or `timeout_s` elapses
    (False). Startup only: a `depends_on` race or a db container still booting after a host
    reboot must not kill the worker. Logs once per attempt, one line each."""
    deadline = clock() + timeout_s
    attempt = 0
    while True:
        attempt += 1
        try:
            ping()
        except Exception as exc:
            remaining = deadline - clock()
            if remaining <= 0:
                log.error(
                    "database still unreachable after %ss (%d attempts): %s",
                    int(timeout_s),
                    attempt,
                    _one_line(exc),
                )
                return False
            log.warning(
                "database unreachable (attempt %d, %s); retrying in %ss",
                attempt,
                _one_line(exc),
                interval_s,
            )
            sleep(min(interval_s, remaining))
            continue
        if attempt > 1:
            log.info("database reachable after %d attempts", attempt)
        return True


class _OneOfEach(SchedulerPort):
    """The scheduler, refusing a job key it already has: APScheduler would replace the first."""

    def __init__(self, inner: SchedulerPort):
        self._inner, self._keys = inner, set()

    def add_cron_job(self, key: str, cron: str, fn: Callable[[], None]) -> None:
        if key in self._keys:
            raise ValueError(f"there is already a job {key}")
        self._inner.add_cron_job(key, cron, fn)
        self._keys.add(key)

    def start(self) -> None:
        self._inner.start()

    def shutdown(self) -> None:
        self._inner.shutdown()


def register_jobs(scheduler: SchedulerPort) -> None:
    """Every scheduled job, in one place (imports stay lazy: each module pulls in its
    strategy / provider code)."""
    scheduler = _OneOfEach(scheduler)
    scheduler.add_cron_job("heartbeat", "*/5 * * * *", db_heartbeat)
    from sova.worker.jobs import register_ingestion_jobs, register_intelligence_jobs

    register_ingestion_jobs(scheduler)
    register_intelligence_jobs(scheduler)
    from sova.worker.execution_jobs import register_execution_jobs

    register_execution_jobs(scheduler)
    from sova.worker.intraday_jobs import register_intraday_jobs

    register_intraday_jobs(scheduler)
    # P5 M5. Only a worker rebuilt from this code has it: the compose image is baked.
    from sova.worker.review_jobs import register_review_jobs

    register_review_jobs(scheduler)
    from sova.worker.manual_jobs import register_manual_jobs

    register_manual_jobs(scheduler)
    # Last: a job of a strategy may not take the name of one of the core's.
    from sova.worker.strategy_jobs import register_strategy_jobs

    register_strategy_jobs(scheduler)


def stuck_runs(session, now: datetime, max_age_s: int = STUCK_RUN_S) -> list[tuple[str, datetime]]:
    """(agent key, started_at) of every `agent_runs` row still `running` after `max_age_s`
    - a wedged job (a crashed process also leaves these behind; the next worker start sees
    them and reports unhealthy until they are cleaned up or finish)."""
    cutoff = now - timedelta(seconds=max_age_s)
    stmt = (
        select(Agent.key, AgentRun.started_at)
        .join(AgentRun, AgentRun.agent_id == Agent.id)
        .where(AgentRun.status == "running", AgentRun.started_at < cutoff)
        .order_by(AgentRun.started_at)
    )
    return [(key, started) for key, started in session.execute(stmt)]


def stuck_runs_db(now: datetime) -> list[tuple[str, datetime]]:
    with session_scope() as session:
        return stuck_runs(session, now)


def strategy_faults_db() -> dict[str, dict]:
    from sova.worker.strategy_jobs import strategy_faults

    with session_scope() as session:
        return {key: asdict(fault) for key, fault in strategy_faults(session).items()}


def health_problems(
    now: datetime,
    next_runs: list[tuple[str, datetime | None]],
    scheduler_running: bool,
    stuck: list[tuple[str, datetime]],
    *,
    stall_grace_s: int = STALL_GRACE_S,
) -> list[str]:
    """The worker's verdict on itself (pure). Empty = healthy.

    - scheduler stalled: the soonest `next_run_time` is more than `stall_grace_s` in the
      past. APScheduler advances a job's next fire as soon as it is due (even when the
      previous instance is still running), so a due time that stays in the past means the
      scheduler thread is no longer ticking.
    - wedged job: an `agent_runs` row `running` for more than STUCK_RUN_S (3 h).
    - scheduler not running at all (shutdown while the beat loop lives on).
    """
    problems: list[str] = []
    if not scheduler_running:
        problems.append("scheduler not running")
    due = [(at, key) for key, at in next_runs if at is not None]
    if due:
        soonest_at, soonest_key = min(due)
        overdue = (now - soonest_at).total_seconds()
        if overdue > stall_grace_s:
            problems.append(
                f"scheduler stalled: {soonest_key} was due {int(overdue // 60)} min ago "
                f"({soonest_at.isoformat(timespec='seconds')})"
            )
    for key, started in stuck:
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        hours = (now - started).total_seconds() / 3600
        problems.append(
            f"job {key} running for {hours:.1f} h since {started.isoformat(timespec='seconds')}"
        )
    return problems


def beat(
    path,
    started_at: datetime,
    scheduler: LocalScheduler,
    *,
    ping=ping_db,
    stuck=stuck_runs_db,
    faults=strategy_faults_db,
    now: datetime | None = None,
) -> dict | None:
    """Write one heartbeat with the worker's own health verdict (never raises: a full disk
    or a permissions problem is logged). With the database down the wedged-job check is
    skipped (the beat already says `db: down`); the stall check needs no database."""
    now = now or datetime.now(UTC)
    stuck_rows: list[tuple[str, datetime]] = []
    found: dict[str, dict] = {}
    try:
        ping()
        db_status = "up"
        try:
            stuck_rows = stuck(now)
        except Exception as exc:
            log.warning("heartbeat: wedged-job check skipped: %s", _one_line(exc))
        try:
            found = faults()
        except Exception as exc:
            log.warning("heartbeat: strategy check skipped: %s", _one_line(exc))
    except Exception as exc:
        db_status = f"down: {_one_line(exc, 120)}"
        log.warning("heartbeat: database unreachable: %s", _one_line(exc))
    next_runs = scheduler.next_runs()
    problems = health_problems(now, next_runs, scheduler.running, stuck_rows)
    for problem in problems:
        log.error("heartbeat: UNHEALTHY - %s", problem)
    try:
        return write_heartbeat(
            path,
            now=now,
            started_at=started_at,
            db_status=db_status,
            next_runs=next_runs,
            scheduler_running=scheduler.running,
            problems=problems,
            strategy_faults=found,
        )
    except Exception as exc:
        log.error("heartbeat file %s not written: %s", path, _one_line(exc))
        return None


@dataclass
class WorkerHandle:
    """A started in-process worker: the scheduler with every job registered, when it started
    and where its heartbeat goes. Returned by `start_worker`, consumed by `run_heartbeat_loop`
    and `stop_worker`; `sova gateway` holds one next to its API server."""

    scheduler: LocalScheduler
    started_at: datetime
    heartbeat_file: Path
    problems: list[str] = field(default_factory=list)

    def next_runs(self) -> list[tuple[str, datetime | None]]:
        return self.scheduler.next_runs()


def configure_logging() -> None:
    """INFO logs in the worker format; APScheduler's per-job "Adding job tentatively" /
    "Added job" chatter (46 lines at startup) is silenced - the "N jobs registered" line
    below replaces it; job executions still log at INFO."""
    # force=True: `sova gateway` arrives here after cli.main() already called basicConfig at
    # WARNING with the bare default format; without it this call would be a silent no-op.
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, force=True)
    logging.getLogger("apscheduler.scheduler").setLevel(logging.WARNING)


def start_worker(
    scheduler: LocalScheduler | None = None,
    *,
    settings=None,
    register: Callable[[SchedulerPort], None] | None = None,
) -> WorkerHandle:
    """Ensure the heartbeat agent row, register every job on `scheduler` (a fresh
    `LocalScheduler` by default) and start it. Does not block and does not wait for the
    database - callers run `wait_for_db` first (`main` below, `sova gateway`). An
    unreachable database at this point is logged, not raised: the 5-minute heartbeat job
    creates the agent row lazily and every job retries on its next fire."""
    settings = settings or get_settings()
    started_at = datetime.now(UTC)
    path = heartbeat_path(settings)
    handle = WorkerHandle(scheduler or LocalScheduler(), started_at, path)
    try:
        with session_scope() as session:
            _ensure_heartbeat_agent(session)
    except OperationalError as exc:  # the 5-minute job creates it lazily
        log.error("heartbeat agent not ensured; database unreachable: %s", _one_line(exc))
        handle.problems.append("heartbeat agent not ensured (database unreachable at start)")
    (register or register_jobs)(handle.scheduler)
    handle.scheduler.start()
    jobs = handle.next_runs()
    log.info(
        "worker started; %d jobs registered: %s", len(jobs), ", ".join(sorted(k for k, _ in jobs))
    )
    for key, at in jobs[:5]:
        log.info("next: %s at %s", key, at.isoformat(timespec="seconds") if at else "paused")
    return handle


def run_heartbeat_loop(
    handle: WorkerHandle,
    stop: threading.Event,
    interval_s: int | float,
    *,
    beat_fn: Callable[..., object] | None = None,
) -> None:
    """Write a heartbeat now and then every `interval_s` seconds (never below 5) until
    `stop` is set. Blocks the calling thread: the worker's main thread, or a daemon thread
    next to the API server in `sova gateway`."""
    do_beat = beat_fn or beat
    interval = max(5, int(interval_s))
    while True:
        do_beat(handle.heartbeat_file, handle.started_at, handle.scheduler)
        if stop.wait(interval):
            return


def stop_worker(handle: WorkerHandle, *, final_beat: bool = True) -> None:
    """Shut the scheduler down (running jobs finish, nothing new fires) and, by default,
    write one last heartbeat that says `scheduler_running: false` - so `sova worker status`
    reports the stop as a problem instead of a stale beat, and `sova gateway`'s
    schedule-owner guard does not mistake a worker that just exited cleanly for a live one."""
    handle.scheduler.shutdown()
    if final_beat:
        beat(handle.heartbeat_file, handle.started_at, handle.scheduler)


def main() -> int:
    configure_logging()
    settings = get_settings()
    path = heartbeat_path(settings)
    log.info("worker starting; heartbeat file %s; waiting for the database", path)
    if not wait_for_db(settings.worker_db_wait_s):
        log.error("exiting so the supervisor (compose restart policy / cron watchdog) retries")
        return 1
    handle = start_worker(settings=settings)

    stop = threading.Event()

    def _handle_signal(signum, frame):  # noqa: ARG001
        log.info("signal %s received; stopping", signum)
        stop.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    run_heartbeat_loop(handle, stop, settings.worker_heartbeat_interval_s)
    stop_worker(handle)
    log.info("worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
