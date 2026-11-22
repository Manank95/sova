"""Scheduled paper execution (weekdays, UTC):

- `paper.fill`  14:35 — first reconcile orders the broker accepted asynchronously
  (Alpaca paper: poll GET /v2/orders/{id}, book new fills, close terminal ones; the
  sim fills synchronously so this is a no-op for it), then submit orders deferred
  while the market was closed (the strict simulator prices them off the latest
  stored close + slippage; Alpaca paper fills at market). On a weekday holiday the
  deferred orders stay pending. 14:35 UTC is inside the US session in both DST states.
  Orders still unsubmitted after `paper_order_max_age_days` are cancelled first (B18).
- `paper.fill.nse`  10:19 and `paper.fill.us`  21:20 — the same job right after each
  market's daily bars are stored. Since 2026-11-22 a deferred sim order fills at the OPEN
  of the first session after the decision (`paper_deferred_fill = next_open`), stamped at
  that open; before, it filled at the last stored close - the price from before the
  decision (ledger B16/B60). Until 2026-11-21 there was no India slot at all and every
  India order was re-deferred forever (lessons/0021).
- `paper.run`   21:30 — reconcile in-flight orders, then one `on_schedule` tick per
  strategy in status 'paper' that does not own its own jobs, after the 21:15 bars
  job. Orders it approves are deferred to the next open (sim) or queued at the
  broker (Alpaca paper). Skipped (reported, never ticked): strategies declaring
  `uses_llm` (briefed by `etf.brief` WITH a provider — this engine has none, and a
  model-less tick once wrote an abstain row that suppressed the real brief) and
  intraday strategies (`intraday_timeframe`; driven by `etf.intraday`/`etf.flatten`).

Strategies are looked up at run time, so promoting one needs no restart. Each
strategy runs inside a SAVEPOINT so one failure cannot poison the others.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from sova.execution.registry import available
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


def owns_its_jobs(row, cls) -> str | None:
    """Why the generic `paper.run` tick must NOT run this strategy (None = run it).
    LLM-operated strategies (`uses_llm`) are briefed by `etf.brief`, which builds the
    provider; ticking them without one is not a brief. Intraday strategies
    (`intraday_timeframe` on the class or in the row's config) are driven bar by bar
    by `etf.intraday` and flattened by `etf.flatten`."""
    cfg = getattr(row, "config", None) or {}
    if getattr(cls, "uses_llm", False):
        return "owns its jobs: uses_llm (briefed by etf.brief with an LLM; not ticked here)"
    if cfg.get("intraday_timeframe") or getattr(cls, "intraday_timeframe", None):
        return "owns its jobs: intraday_timeframe (driven by etf.intraday / etf.flatten)"
    return None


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
    # Book fills the broker completed since the last tick before any strategy sizes new
    # exposure against the ledger (no-op for the synchronous sim).
    recon: dict = {}
    try:
        with session.begin_nested():
            engine = ExecutionEngine(session, _broker(session, broker_name, now), risk_engine=None)
            rep = engine.reconcile_submitted(now)
            recon = {
                k: rep.as_dict()[k]
                for k in ("reconciled", "filled", "partial", "cancelled", "fill_ids", "notes")
            }
    except Exception as exc:
        log.exception("paper reconcile failed")
        recon = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    classes = available()
    skipped = 0
    for row in rows:
        why = owns_its_jobs(row, classes.get(row.key))
        if why:
            skipped += 1
            summary[row.key] = {"skipped": why}
            continue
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
    return {"strategies": summary, "count": len(rows), "skipped": skipped, "reconcile": recon}


def fill_pending_orders(
    session,
    broker_name: str = "sim",
    now: datetime | None = None,
    markets: set[str] | None = None,
) -> dict:
    """Reconcile in-flight orders first (so a fill that landed overnight is booked
    before new exposure is added), then submit the deferred ones."""
    from sova.execution.engine import ExecutionEngine

    now = now or datetime.now(UTC)
    engine = ExecutionEngine(
        session, _broker(session, broker_name, now), risk_engine=None, defer_when_closed=False
    )
    recon = engine.reconcile_submitted(now)
    from sova.config import get_settings

    max_age_days = float(get_settings().paper_order_max_age_days)
    expired = engine.expire_stale_orders(timedelta(days=max_age_days)) if max_age_days > 0 else None
    rep = engine.fill_pending(
        markets=markets, next_open=get_settings().paper_deferred_fill == "next_open"
    )
    out = {
        k: rep.as_dict()[k]
        for k in ("order_ids", "filled", "partial", "unfilled", "pending", "equity", "cash")
    }
    out["expired"] = expired.cancelled if expired else 0
    out["expired_notes"] = expired.notes[:20] if expired else []
    out["reconcile"] = {
        k: recon.as_dict()[k]
        for k in ("reconciled", "filled", "partial", "cancelled", "fill_ids", "notes")
    }
    return out


def job_paper_run() -> None:
    _record_run("paper.run", "Paper execution tick", lambda session: run_paper_strategies(session))


def job_paper_fill() -> None:
    _record_run("paper.fill", "Paper pending-order fill", lambda s: fill_pending_orders(s))


def job_paper_fill_nse() -> None:
    # NSE orders only: US orders placed at 21:30 are still closed at 03:50 and must not
    # collect a deferral audit row here (it would mask a genuine holiday deferral).
    _record_run(
        "paper.fill",
        "Paper pending-order fill",
        lambda s: fill_pending_orders(s, markets={"NSE", "BSE"}),
    )


def register_execution_jobs(scheduler: SchedulerPort) -> None:
    scheduler.add_cron_job("paper.fill", "35 14 * * 1-5", job_paper_fill)
    # NSE opens 03:45 UTC (09:15 IST, no DST); the sim refuses a closed market.
    # Deferred sim orders fill at the NEXT SESSION'S OPEN (`paper_deferred_fill`), which is
    # known once that day's bar is stored: right after `bars.in` (10:15) and `bars.us`
    # (21:15, before the 21:30 `paper.run`). The 14:35 slot still reconciles broker fills
    # and expires stale orders.
    scheduler.add_cron_job("paper.fill.nse", "19 10 * * 1-5", job_paper_fill_nse)
    scheduler.add_cron_job("paper.fill.us", "20 21 * * 1-5", job_paper_fill)
    scheduler.add_cron_job("paper.run", "30 21 * * 1-5", job_paper_run)
