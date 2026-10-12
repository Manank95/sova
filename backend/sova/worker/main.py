"""Worker entrypoint: runs the scheduler and registered agent jobs.

Phase 0 registers a single heartbeat job that proves the loop end to end:
scheduler -> agent_run row -> audit entry. Phase 1 ingestion jobs and Phase 2
research agents register the same way, at frequencies from agents.config.
"""

import logging
import signal
import threading
from datetime import UTC, datetime

from sqlalchemy import select

from sova.db import session_scope
from sova.models import Agent, AgentRun
from sova.providers.scheduler.local import LocalScheduler
from sova.services import audit

log = logging.getLogger("sova.worker")

HEARTBEAT_AGENT_KEY = "system.heartbeat"


def _ensure_heartbeat_agent() -> None:
    with session_scope() as session:
        existing = session.execute(
            select(Agent).where(Agent.key == HEARTBEAT_AGENT_KEY)
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                Agent(
                    key=HEARTBEAT_AGENT_KEY,
                    name="System heartbeat",
                    kind="ingest",
                    config={"schedule": "*/5 * * * *"},
                )
            )
            audit.record(
                session,
                actor_kind="system",
                action="agent.created",
                object_type="agent",
                object_id=HEARTBEAT_AGENT_KEY,
            )


def heartbeat() -> None:
    with session_scope() as session:
        agent = session.execute(select(Agent).where(Agent.key == HEARTBEAT_AGENT_KEY)).scalar_one()
        run = AgentRun(
            agent_id=agent.id,
            trigger="schedule",
            status="succeeded",
            finished_at=datetime.now(UTC),
            output={"note": "worker alive"},
        )
        session.add(run)
        audit.record(
            session,
            actor_kind="system",
            actor_id=HEARTBEAT_AGENT_KEY,
            action="agent.run.heartbeat",
            object_type="agent_run",
        )
    log.info("heartbeat recorded")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    _ensure_heartbeat_agent()

    scheduler = LocalScheduler()
    scheduler.add_cron_job("heartbeat", "*/5 * * * *", heartbeat)
    from sova.worker.jobs import register_ingestion_jobs, register_intelligence_jobs

    register_ingestion_jobs(scheduler)
    register_intelligence_jobs(scheduler)
    from sova.worker.execution_jobs import register_execution_jobs

    register_execution_jobs(scheduler)
    from sova.worker.strategy_jobs import register_strategy_jobs

    register_strategy_jobs(scheduler)
    from sova.worker.intraday_jobs import register_intraday_jobs

    register_intraday_jobs(scheduler)

    register_long_term_jobs(scheduler)

    from sova.worker.jobs import register_decision_jobs

    register_decision_jobs(scheduler)
    scheduler.start()
    log.info("worker started; heartbeat every 5 minutes; ingestion jobs registered")

    stop = threading.Event()

    def _handle_signal(signum, frame):  # noqa: ARG001
        stop.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    stop.wait()
    scheduler.shutdown()
    log.info("worker stopped")


if __name__ == "__main__":
    main()
