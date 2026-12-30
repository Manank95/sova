"""Scheduled intraday paper execution for hour-scale strategies (weekdays, UTC):

- `etf.brief`    13:46 and 14:46 UTC — one model call for each strategy that asks before it
  trades. Two slots, because New York is an hour closer to UTC in summer; a guard lets only the
  one after the open run (the other is a no-op), and a strategy is idempotent per session. The
  day's 5m bars and the futures 1h bars are refreshed first. It is an LLM call, so it consults
  `sova.intelligence.cost.budget_guard` (skipped, audited once a day, when the daily LLM budget
  is spent; `force=True` bypasses the guard for manual runs). It consumes the 11:05 UTC triage
  pass and the 11:20 embeddings (docs/operations.md).
- `etf.intraday` every 5 minutes 13:30-20:55 UTC — skipped when the US calendar says
  closed (both DST states are covered; the guard does the rest). Refreshes today's
  5m bars for the strategies' symbols through the market-data chain (Alpaca IEX
  first), then `ExecutionEngine.run_intraday` per strategy, which dispatches only
  bars newer than the last processed one and applies the flatten rules.
- `etf.flatten`  19:45 and 20:45 UTC — 15:45 ET in either DST state: `flat_by`
  deadline for every intraday strategy plus the structural leveraged
  `max_holding_days` guard across the whole portfolio (whichever strategy holds it).

Only strategies in status 'paper' (or 'live', which cannot exist yet) are ticked; one in
'backtest' stays idle until the owner promotes it. Strategies declaring `owns_intraday_jobs`
(driven by the jobs of their own folder) are never ticked or briefed here. Each strategy runs
inside a SAVEPOINT so one failure cannot poison the others.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from sova.execution import intraday
from sova.knowledge import calendar as mcal
from sova.models import Strategy
from sova.providers.base import SchedulerPort
from sova.worker.jobs import _record_run

log = logging.getLogger("sova.jobs.intraday")

ACTIVE_STATUSES = ("paper", "live")
US_TZ = intraday.market_tz("US")


def _broker(session, broker_name: str, engine_now, timeframe: str):
    """sim: strict market-hours broker priced from the latest KNOWN bar (5m during the
    session, 1d before the first bar) and following the engine's clock; others via
    the brokers stream's build_broker."""
    from sova.execution.engine import sim_broker_from_bars

    if broker_name == "sim":
        return sim_broker_from_bars(session, now_fn=engine_now, timeframes=("1d", timeframe))
    from sova.config import get_settings
    from sova.providers.broker import build_broker

    return build_broker(get_settings(), broker_name)


def intraday_strategies(session) -> list[tuple[Strategy, Any]]:
    """(row, implementation) for deployable strategies that declare intraday hooks
    (`intraday_timeframe` or `flat_by` on the class or in the row's config)."""
    from sova.execution.registry import available

    classes = available()
    rows = (
        session.execute(
            select(Strategy).where(Strategy.status.in_(ACTIVE_STATUSES)).order_by(Strategy.key)
        )
        .scalars()
        .all()
    )
    out = []
    for row in rows:
        cls = classes.get(row.key)
        if cls is None:
            continue
        if getattr(cls, "owns_intraday_jobs", False):
            continue  # driven by its own jobs, not etf.*
        cfg = row.config or {}
        if (
            cfg.get("intraday_timeframe")
            or cfg.get("flat_by")
            or getattr(cls, "intraday_timeframe", None)
            or getattr(cls, "flat_by", None)
        ):
            out.append((row, cls()))
    return out


def _timeframe(row, impl) -> str:
    return (row.config or {}).get("intraday_timeframe") or getattr(impl, "intraday_timeframe", "5m")


def _engine(session, broker_name: str, timeframe: str, llm=None, risk=True):
    from sova.execution.engine import ExecutionEngine
    from sova.risk.engine import RiskEngine

    holder: dict[str, Any] = {}

    def clock():
        eng = holder.get("engine")
        return eng.now() if eng is not None else datetime.now(UTC)

    engine = ExecutionEngine(
        session,
        _broker(session, broker_name, clock, timeframe),
        risk_engine=RiskEngine(session) if risk else None,
        llm=llm,
        mark_timeframes=("1d", timeframe),
    )
    holder["engine"] = engine
    return engine


def run_intraday_tick(session, broker_name: str = "sim", now: datetime | None = None) -> dict:
    """Refresh today's intraday bars, then `run_intraday` for every deployable
    intraday strategy. No-op (reported) while the US market is closed."""
    now = now or datetime.now(UTC)
    if not mcal.is_open("US", now):
        return {"skipped": f"US closed at {now.isoformat(timespec='minutes')}"}
    strategies = intraday_strategies(session)
    if not strategies:
        return {"strategies": {}, "count": 0, "note": "no deployable intraday strategies"}
    from sova.config import get_settings
    from sova.ingestion.marketdata.intraday_service import fetch_intraday_bars
    from sova.ingestion.registry import build_market_data

    chain = build_market_data(get_settings())
    fetched: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    for row, impl in strategies:
        tf = _timeframe(row, impl)
        try:
            with session.begin_nested():
                engine = _engine(session, broker_name, tf)
                ctx = engine.build_context(row, now=now)
                watch_fn = getattr(impl, "intraday_symbols", None)
                symbols = list(watch_fn(ctx) if watch_fn else impl.universe(ctx))
                rep_f = fetch_intraday_bars(session, chain, symbols, tf, now=now)
                fetched[row.key] = {
                    "written": rep_f.written,
                    "errors": rep_f.errors,
                    "skipped": rep_f.skipped,
                }
                rep = engine.run_intraday(row, now=now, timeframe=tf, impl=impl)
            summary[row.key] = {
                k: rep.as_dict()[k]
                for k in ("signals", "approved", "rejected", "filled", "unfilled", "notes")
            }
        except Exception as exc:
            log.exception("intraday tick failed for %s", row.key)
            summary[row.key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"strategies": summary, "bars": fetched, "count": len(strategies)}


def run_briefs(session, now: datetime | None = None, force: bool = False) -> dict:
    """The morning step (`on_schedule`) for LLM-operated intraday strategies: the call for
    the rest of the day. Guarded to 09:45-10:15 New York time unless `force`."""
    now = now or datetime.now(UTC)
    local = now.astimezone(US_TZ)
    if not force and not 585 <= local.hour * 60 + local.minute <= 615:
        return {"skipped": f"not the morning slot (local {local.strftime('%H:%M %Z')})"}
    if not force and intraday.current_session("US", now) is None:
        return {"skipped": f"US has no session on {local.date()}"}
    if not force:
        from sova.intelligence.cost import budget_guard

        if not budget_guard(session, "etf.brief"):
            return {"skipped": "llm daily budget exceeded (llm.budget_exceeded audited)"}
    strategies = [(r, i) for r, i in intraday_strategies(session) if getattr(i, "uses_llm", False)]
    if not strategies:
        return {"strategies": {}, "count": 0, "note": "no deployable LLM intraday strategies"}
    from sova.config import get_settings
    from sova.ingestion.marketdata.intraday_service import fetch_intraday_bars
    from sova.ingestion.registry import build_market_data
    from sova.providers.llm import get_llm_provider

    settings = get_settings()
    chain = build_market_data(settings)
    llm = get_llm_provider(settings)
    summary: dict[str, Any] = {}
    for row, impl in strategies:
        try:
            with session.begin_nested():
                futures = list((row.config or {}).get("futures") or [])
                ftf = (row.config or {}).get("futures_timeframe", "1h")
                if futures:
                    fetch_intraday_bars(session, chain, futures, ftf, now=now, sessions=2)
                tf = _timeframe(row, impl)
                engine = _engine(session, "sim", tf, llm=llm)
                watched = list((row.config or {}).get("underlyings") or [])
                if watched:  # the first minutes of today, which the brief is built on
                    fetch_intraday_bars(session, chain, watched, tf, now=now)
                rep = engine.process(row, impl.on_schedule(engine.build_context(row, now=now)))
            summary[row.key] = {k: rep.as_dict()[k] for k in ("signals", "notes")}
        except Exception as exc:
            log.exception("brief failed for %s", row.key)
            summary[row.key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"strategies": summary, "count": len(strategies)}


def run_flatten(session, broker_name: str = "sim", now: datetime | None = None) -> dict:
    """`flat_by` for every intraday strategy whose deadline has passed, then the
    structural leveraged holding-limit guard over the whole portfolio."""
    now = now or datetime.now(UTC)
    if not mcal.is_open("US", now):
        return {"skipped": f"US closed at {now.isoformat(timespec='minutes')}"}
    summary: dict[str, Any] = {}
    engine = _engine(session, broker_name, "5m")
    sess = intraday.current_session("US", now)
    for row, impl in intraday_strategies(session):
        flat_by = (row.config or {}).get("flat_by") or getattr(impl, "flat_by", None)
        if not flat_by or sess is None:
            continue
        deadline = intraday.flatten_deadline(sess, str(flat_by))
        if now < deadline:
            summary[row.key] = {"skipped": f"flat_by {flat_by} due {deadline.isoformat()}"}
            continue
        try:
            with session.begin_nested():
                rep = engine.flatten(row, now=now, reason=f"flat_by {flat_by}")
            summary[row.key] = {k: rep.as_dict()[k] for k in ("signals", "filled", "notes")}
        except Exception as exc:
            log.exception("flatten failed for %s", row.key)
            summary[row.key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    try:
        with session.begin_nested():
            rep = engine.enforce_holding_limits(now=now)
        summary["holding_limits"] = {k: rep.as_dict()[k] for k in ("signals", "filled", "notes")}
    except Exception as exc:
        log.exception("holding-limit enforcement failed")
        summary["holding_limits"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"strategies": summary}


def job_etf_brief() -> None:
    _record_run("etf.brief", "Intraday strategies: the morning call", lambda s: run_briefs(s))


def job_etf_intraday() -> None:
    _record_run("etf.intraday", "Intraday paper tick", lambda s: run_intraday_tick(s))


def job_etf_flatten() -> None:
    _record_run("etf.flatten", "Intraday flatten", lambda s: run_flatten(s))


def register_intraday_jobs(scheduler: SchedulerPort) -> None:
    scheduler.add_cron_job("etf.brief", "46 13,14 * * 1-5", job_etf_brief)
    scheduler.add_cron_job("etf.intraday", "*/5 13-20 * * 1-5", job_etf_intraday)
    scheduler.add_cron_job("etf.flatten", "45 19,20 * * 1-5", job_etf_flatten)
