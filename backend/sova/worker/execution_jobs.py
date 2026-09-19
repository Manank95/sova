"""Scheduled paper execution (weekdays, UTC):

- `paper.fill`  14:35 — submit orders deferred while the market was closed (the
  strict simulator prices them off the latest stored close + slippage; Alpaca paper
  fills at market). 14:35 UTC is inside the US session in both DST states.
- `paper.run`   21:30 — one `on_schedule` tick per strategy in status 'paper',
  after the 21:15 bars job. Orders it approves are deferred to the next open.

Strategies are looked up at run time, so promoting one needs no restart. Each
strategy runs inside a SAVEPOINT so one failure cannot poison the others.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select

from sova.models import Strategy
from sova.providers.base import SchedulerPort
from sova.worker.jobs import _record_run

log = logging.getLogger("sova.jobs.execution")


def _broker(session, broker_name: str, now: datetime):
    from sova.execution.engine import sim_broker_from_bars

    if broker_name == "sim":
        return sim_broker_from_bars(session, now)
    from sova.config import get_settings
    from sova.providers.broker import build_broker  # brokers stream

    return build_broker(get_settings(), broker_name)


def run_paper_strategies(session, broker_name: str = "sim", now: datetime | None = None) -> dict:
    from sova.execution.engine import ExecutionEngine
    from sova.risk.engine import RiskEngine

    now = now or datetime.now(UTC)
    rows = (
        session.execute(select(Strategy).where(Strategy.status == "paper").order_by(Strategy.key))
        .scalars()
        .all()
    )
    summary: dict = {}
    for row in rows:
        try:
            with session.begin_nested():
                engine = ExecutionEngine(
                    session,
                    _broker(session, broker_name, now),
                    risk_engine=RiskEngine(session),
                    defer_when_closed=(broker_name == "sim"),
                )
                rep = engine.run_schedule(row.key)
            summary[row.key] = {
                k: rep.as_dict()[k]
                for k in (
                    "signals",
                    "approved",
                    "rejected",
                    "filled",
                    "pending",
                    "unfilled",
                    "equity",
                    "cash",
                )
            }
        except Exception as exc:
            log.exception("paper run failed for %s", row.key)
            summary[row.key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"strategies": summary, "count": len(rows)}


def fill_pending_orders(session, broker_name: str = "sim", now: datetime | None = None) -> dict:
    from sova.execution.engine import ExecutionEngine

    now = now or datetime.now(UTC)
    engine = ExecutionEngine(
        session, _broker(session, broker_name, now), risk_engine=None, defer_when_closed=False
    )
    rep = engine.fill_pending()
    return {k: rep.as_dict()[k] for k in ("order_ids", "filled", "unfilled", "equity", "cash")}


def job_paper_run() -> None:
    _record_run("paper.run", "Paper execution tick", lambda session: run_paper_strategies(session))


def job_paper_fill() -> None:
    _record_run("paper.fill", "Paper pending-order fill", lambda s: fill_pending_orders(s))


def register_execution_jobs(scheduler: SchedulerPort) -> None:
    scheduler.add_cron_job("paper.fill", "35 14 * * 1-5", job_paper_fill)
    scheduler.add_cron_job("paper.run", "30 21 * * 1-5", job_paper_run)
