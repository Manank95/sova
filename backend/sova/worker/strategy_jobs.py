"""Jobs of the strategies (UTC):

- `predictions.dispatch`  every 15 min — claim `prediction.registered` bus messages and
  call `on_event(ctx, evidence_event)` on every strategy in status 'paper' that
  declares `subscribes_to = ("prediction.registered",)`. Messages are only claimed when at
  least one such strategy is in paper; otherwise the queue is left untouched so promoting a
  strategy later still sees them.
- every job a strategy folder asks for (`schedule:` in its strategy.yaml): its own function, or
  `run: tick`, one `on_schedule` pass like the evening's `paper.run` at another time. Orders
  for a closed market wait for its next open.

Every tick runs only while the strategy row is in status 'paper' (the risk engine's
`strategy_status` check would reject anything else anyway); each strategy runs inside
a SAVEPOINT so one failure cannot poison the others.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select

from sova.execution import manifest
from sova.execution.manifest import Fault
from sova.execution.registry import available
from sova.models import AgentMessage, Event, Prediction, PredictionEvidence, Strategy
from sova.providers.base import SchedulerPort
from sova.worker.execution_jobs import _broker
from sova.worker.jobs import _record_run

log = logging.getLogger("sova.jobs.strategy")

PREDICTION_TOPIC = "prediction.registered"


def _paper_row(session, key: str) -> Strategy | None:
    return session.execute(
        select(Strategy).where(Strategy.key == key, Strategy.status == "paper")
    ).scalar_one_or_none()


def subscribed_paper_strategies(session) -> list[tuple[Strategy, object]]:
    """(row, instance) for every registered strategy in status 'paper' that subscribes
    to `prediction.registered`."""
    out: list[tuple[Strategy, object]] = []
    classes = available()
    rows = (
        session.execute(select(Strategy).where(Strategy.status == "paper").order_by(Strategy.key))
        .scalars()
        .all()
    )
    for row in rows:
        cls = classes.get(row.key)
        if cls is None or PREDICTION_TOPIC not in (getattr(cls, "subscribes_to", ()) or ()):
            continue
        out.append((row, cls()))
    return out


def run_strategy_tick(
    session, key: str, broker_name: str = "sim", now: datetime | None = None
) -> dict:
    """One `on_schedule` tick for `key` if it is in paper; a no-op report otherwise."""
    from sova.execution.engine import ExecutionEngine
    from sova.risk.engine import RiskEngine

    now = now or datetime.now(UTC)
    row = _paper_row(session, key)
    if row is None:
        status = session.execute(
            select(Strategy.status).where(Strategy.key == key)
        ).scalar_one_or_none()
        return {"strategy": key, "skipped": f"status {status or 'missing'} (not paper)"}
    with session.begin_nested():
        engine = ExecutionEngine(
            session,
            _broker(session, broker_name, now),
            risk_engine=RiskEngine(session),
            defer_when_closed=(broker_name == "sim"),
        )
        rep = engine.run_schedule(row.key)
    return {
        "strategy": key,
        **{
            k: rep.as_dict()[k]
            for k in ("signals", "approved", "rejected", "filled", "pending", "unfilled")
        },
    }


def _evidence_events(session, pred: Prediction) -> list[Event]:
    return list(
        session.execute(
            select(Event)
            .join(PredictionEvidence, PredictionEvidence.event_id == Event.id)
            .where(PredictionEvidence.prediction_id == pred.id)
            .order_by(Event.discovered_at)
        )
        .scalars()
        .all()
    )


def dispatch_prediction_events(
    session, broker_name: str = "sim", now: datetime | None = None, limit: int = 50
) -> dict:
    """Claim `prediction.registered` messages and fan each one out to the subscribed
    paper strategies' `on_event`. Signals are processed after every `on_event` call so
    a prediction citing two events cannot open the same position twice."""
    from sova.execution.engine import ExecutionEngine
    from sova.intelligence.agents import take_messages
    from sova.risk.engine import RiskEngine

    now = now or datetime.now(UTC)
    subs = subscribed_paper_strategies(session)
    if not subs:
        pending = session.execute(
            select(func.count(AgentMessage.id)).where(
                AgentMessage.topic == PREDICTION_TOPIC, AgentMessage.processed_at.is_(None)
            )
        ).scalar_one()
        return {
            "skipped": "no paper strategy subscribes to prediction.registered",
            "pending": int(pending),
        }
    results: list[dict] = []
    for msg in take_messages(session, PREDICTION_TOPIC, limit=limit):
        pid = (msg.body or {}).get("prediction_id")
        pred = None
        try:
            pred = session.get(Prediction, uuid.UUID(str(pid))) if pid else None
        except ValueError:
            pred = None
        if pred is None:
            results.append({"message_id": str(msg.id), "error": f"unknown prediction {pid!r}"})
            continue
        events = _evidence_events(session, pred)
        item: dict = {"prediction_id": str(pred.id), "events": len(events), "strategies": {}}
        for row, strategy in subs:
            try:
                with session.begin_nested():
                    engine = ExecutionEngine(
                        session,
                        _broker(session, broker_name, now),
                        risk_engine=RiskEngine(session),
                        defer_when_closed=(broker_name == "sim"),
                    )
                    totals = {"signals": 0, "approved": 0, "rejected": 0, "filled": 0}
                    for ev in events:
                        ctx = engine.build_context(row)
                        signals = list(strategy.on_event(ctx, ev))
                        if not signals:
                            continue
                        rep = engine.process(row, signals)
                        for k in totals:
                            totals[k] += getattr(rep, k)
                item["strategies"][row.key] = totals
            except Exception as exc:  # savepoint rolled back; message stays processed
                log.exception("on_event failed for %s / %s", row.key, pred.id)
                item["strategies"][row.key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        results.append(item)
    return {"dispatched": results, "count": len(results)}


def job_dispatch_predictions() -> None:
    _record_run(
        "predictions.dispatch",
        "Prediction event dispatcher",
        lambda session: dispatch_prediction_events(session),
    )


def job_strategy_tick(key: str) -> None:
    _record_run(f"strategy.{key}", f"Strategy tick {key}", lambda s: run_strategy_tick(s, key))


def strategy_faults(session) -> dict[str, Fault]:
    """What is wrong with the strategies in this process: a folder that could not be loaded, a
    job that could not be set up, or a strategy in paper with no folder here (a private folder
    that is not where this process looks)."""
    classes = available()
    out = manifest.faults()
    for key in session.execute(
        select(Strategy.key).where(Strategy.status.in_(("paper", "live"))).order_by(Strategy.key)
    ).scalars():
        if key not in classes:
            out.setdefault(key, Fault(True, "it is trading on paper but has no folder here"))
    return out


def register_strategy_jobs(scheduler: SchedulerPort) -> None:
    """The dispatcher, then every job the strategy folders ask for (`schedule:` in their
    strategy.yaml). A job that cannot be set up is reported and the rest still run."""
    scheduler.add_cron_job("predictions.dispatch", "*/15 * * * *", job_dispatch_predictions)
    classes = available()  # imports every strategy: a broken one has no jobs
    for m in manifest.manifests().values():
        for job in m.schedule if m.key in classes else ():
            try:
                scheduler.add_cron_job(job.job, job.when, manifest.runner(m, job))
            except (Exception, SystemExit) as exc:  # noqa: BLE001
                manifest.fault(m.key, f"its job {job.job} is not running: {exc}", out=False)
