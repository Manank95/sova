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
  `system.heartbeat` agent run every 5 minutes for the dashboard's freshness view.

Every job registers the same way, at frequencies from Settings (`SOVA_CRON_*`).
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from sova.config import get_settings
from sova.db import get_engine, session_scope
from sova.models import Agent, AgentRun
from sova.providers.base import SchedulerPort
from sova.providers.scheduler.local import LocalScheduler
from sova.services import audit
from sova.worker.heartbeat import heartbeat_path, write_heartbeat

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


def register_jobs(scheduler: SchedulerPort) -> None:
    """Every scheduled job, in one place (imports stay lazy: each module pulls in its
    strategy / provider code)."""
    scheduler.add_cron_job("heartbeat", "*/5 * * * *", db_heartbeat)
    from sova.worker.jobs import (
        register_decision_jobs,
        register_ingestion_jobs,
        register_intelligence_jobs,
    )

    register_ingestion_jobs(scheduler)
    register_intelligence_jobs(scheduler)
    from sova.worker.execution_jobs import register_execution_jobs

    register_execution_jobs(scheduler)
    from sova.worker.strategy_jobs import register_strategy_jobs

    register_strategy_jobs(scheduler)
    from sova.worker.intraday_jobs import register_intraday_jobs

    register_intraday_jobs(scheduler)

    register_long_term_jobs(scheduler)

    from sova.worker.forecast_jobs import register_forecast_jobs

    register_forecast_jobs(scheduler)
    register_decision_jobs(scheduler)


def beat(path, started_at: datetime, scheduler: LocalScheduler, *, ping=ping_db) -> dict | None:
    """Write one heartbeat (never raises: a full disk or a permissions problem is logged)."""
    try:
        ping()
        db_status = "up"
    except Exception as exc:
        db_status = f"down: {_one_line(exc, 120)}"
        log.warning("heartbeat: database unreachable: %s", _one_line(exc))
    try:
        return write_heartbeat(
            path,
            started_at=started_at,
            db_status=db_status,
            next_runs=scheduler.next_runs(),
            scheduler_running=scheduler.running,
        )
    except Exception as exc:
        log.error("heartbeat file %s not written: %s", path, _one_line(exc))
        return None


def main() -> int:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    # One "N jobs registered" line below replaces APScheduler's 46 lines of "Adding job
    # tentatively" / "Added job <lambda>"; job executions still log at INFO.
    logging.getLogger("apscheduler.scheduler").setLevel(logging.WARNING)
    settings = get_settings()
    started_at = datetime.now(UTC)
    path = heartbeat_path(settings)
    log.info("worker starting; heartbeat file %s; waiting for the database", path)
    if not wait_for_db(settings.worker_db_wait_s):
        log.error("exiting so the supervisor (compose restart policy / cron watchdog) retries")
        return 1
    try:
        with session_scope() as session:
            _ensure_heartbeat_agent(session)
    except OperationalError as exc:  # the 5-minute job creates it lazily
        log.error("heartbeat agent not ensured; database unreachable: %s", _one_line(exc))

    scheduler = LocalScheduler()
    register_jobs(scheduler)
    scheduler.start()
    jobs = scheduler.next_runs()
    log.info(
        "worker started; %d jobs registered: %s", len(jobs), ", ".join(sorted(k for k, _ in jobs))
    )
    for key, at in jobs[:5]:
        log.info("next: %s at %s", key, at.isoformat(timespec="seconds") if at else "paused")

    stop = threading.Event()

    def _handle_signal(signum, frame):  # noqa: ARG001
        log.info("signal %s received; stopping", signum)
        stop.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    interval = max(5, int(settings.worker_heartbeat_interval_s))
    while True:
        beat(path, started_at, scheduler)
        if stop.wait(interval):
            break
    scheduler.shutdown()
    log.info("worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
