"""The operating picture: book summary, the strategy board and what needs the owner
(P5 plan §6.1). Read-only; every number comes from the ledger module the engine, the risk
engine and the allocator already share (sova.execution.portfolio), never recomputed here.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1 import wording
from sova.api.v1.access import Principal, free_text, ledger_text, money, visible_before
from sova.api.v1.schemas import (
    AttentionItem,
    Benchmark,
    CallStats,
    DeskSummary,
    LastDecision,
    StrategyRow,
)
from sova.config import Settings
from sova.execution import manifest, yardsticks
from sova.execution import portfolio as ledger
from sova.models import (
    Agent,
    AgentRun,
    Allocation,
    AuditLog,
    Bar,
    Decision,
    Instrument,
    Order,
    Portfolio,
    Prediction,
    Signal,
    Strategy,
)

BENCHMARK_SYMBOL = "SPY"
TRADING_STATUSES = ("paper", "live")
HIDDEN_STATUSES = ("retired", "draft")
OPEN_ORDER_STATUSES = ("new", "submitted", "partially_filled")
SPARK_WINDOW = timedelta(days=60)  # ~30 stored days: a snapshot exists only on fill days
GUARDED_ACTIONS = ("risk_limit.changed", "allocation.bounds_changed")


def _pct(part: Decimal | None, whole: Decimal | None) -> float | None:
    if part is None or not whole:
        return None
    return round(float(part / whole * 100), 2) + 0.0  # + 0.0: never "-0.0"


def _benchmark(session: Session, since: datetime, now: datetime) -> Benchmark | None:
    inst = (
        session.execute(select(Instrument).where(Instrument.symbol == BENCHMARK_SYMBOL))
        .scalars()
        .first()
    )
    if inst is None:
        return None
    first = session.execute(
        select(Bar)
        .where(Bar.instrument_id == inst.id, Bar.timeframe == "1d", Bar.ts >= since)
        .order_by(Bar.ts)
        .limit(1)
    ).scalar_one_or_none()
    last = ledger.latest_close(session, inst, now)
    if first is None or last is None or not first.close:
        return Benchmark(symbol=BENCHMARK_SYMBOL, return_pct=None, since=None)
    return Benchmark(
        symbol=BENCHMARK_SYMBOL,
        return_pct=round(float((last / Decimal(first.close) - 1) * 100), 2),
        since=first.ts,
    )


def strategies_trading(session: Session, portfolio: Portfolio) -> int:
    """Strategies that trade with money of their own. One that only advises
    has the status `paper` and no allocation, and is not counted."""
    return session.execute(
        select(func.count(Strategy.id.distinct()))
        .join(Allocation, Allocation.strategy_id == Strategy.id)
        .where(
            Allocation.portfolio_id == portfolio.id,
            Allocation.effective_to.is_(None),
            Allocation.target_pct > 0,
            Strategy.status.in_(TRADING_STATUSES),
        )
    ).scalar_one()


def summary(
    session: Session, p: Principal, portfolio: Portfolio, now: datetime | None = None
) -> DeskSummary:
    now = now or datetime.now(UTC)
    base = portfolio.base_currency
    notes: list[str] = []
    val = ledger.valuation(session, portfolio, now)
    see_positions, see_calls = p.can_see("positions"), p.can_see("calls")
    if val.unpriced and see_positions:
        notes.append("carried at cost, no price bar: " + ", ".join(sorted(set(val.unpriced))))
    day_total: Decimal | None = None
    try:
        day = ledger.daily_pnl(session, portfolio, now)
        day_total = day.total
        notes += day.notes if see_positions else []
    except ledger.LedgerError as exc:
        notes.append(f"day P&L unavailable: {ledger_text(p, exc)}")
    initial = Decimal(portfolio.initial_capital)
    total = val.equity - initial
    previous = val.equity - day_total if day_total is not None else None
    from sova.api.v1.calls import open_calls_clause

    calls_open = session.execute(
        select(func.count())
        .select_from(Prediction)
        .where(*open_calls_clause(visible_before(p, now)))
    ).scalar_one()
    return DeskSummary(
        as_of=now,
        portfolio=portfolio.name,
        base_currency=base,
        equity=money(p, val.equity, base),
        cash=money(p, val.cash, base),
        reserve=money(p, portfolio.reserved_capital, base),
        initial_capital=money(p, initial, base),
        day_pnl=money(p, day_total, base),
        day_pnl_pct=_pct(day_total, previous),
        total_pnl=money(p, total, base),
        total_return_pct=_pct(total, initial),
        deployed_pct=_pct(Decimal(val.exposure.get("gross", "0")), val.equity),
        reserve_pct=_pct(Decimal(portfolio.reserved_capital), val.equity),
        positions_open=len(val.positions) if see_positions else None,
        calls_open=calls_open if see_calls else None,
        strategies_trading=strategies_trading(session, portfolio),
        benchmark=_benchmark(session, portfolio.created_at, now),
        notes=notes,
    )


def _last_decisions(session: Session, portfolio: Portfolio) -> dict:
    """Latest approved/executed/rejected decision per strategy in this portfolio."""
    latest = (
        select(Signal.strategy_id, func.max(Decision.created_at).label("at"))
        .join(Signal, Signal.id == Decision.signal_id)
        .where(
            Decision.portfolio_id == portfolio.id,
            Decision.status.in_(("approved", "executed", "rejected")),
        )
        .group_by(Signal.strategy_id)
        .subquery()
    )
    rows = session.execute(
        select(Decision, Signal.strategy_id, Instrument.symbol)
        .join(Signal, Signal.id == Decision.signal_id)
        .join(Instrument, Instrument.id == Decision.instrument_id)
        .join(
            latest,
            (latest.c.strategy_id == Signal.strategy_id) & (latest.c.at == Decision.created_at),
        )
        .where(Decision.portfolio_id == portfolio.id)
        .order_by(Decision.id)
    )
    out: dict = {}
    for d, strategy_id, symbol in rows:
        out[strategy_id] = LastDecision(
            id=str(d.id),
            at=d.created_at,
            action=d.action,
            symbol=symbol,
            status="rejected" if d.status == "rejected" else "approved",
            failed_checks=[
                c.get("check", "?") for c in (d.risk_checks or []) if not c.get("passed", True)
            ],
        )
    return out


def strategy_board(
    session: Session, p: Principal, portfolio: Portfolio, now: datetime | None = None
) -> list[StrategyRow]:
    from sova.api.v1 import history
    from sova.api.v1.strategies import next_run, scheduled_jobs
    from sova.config import get_settings
    from sova.intelligence.scorer import calibration_table
    from sova.risk.allocation import Allocator
    from sova.worker.status import repeated_rejections

    now = now or datetime.now(UTC)
    base = portfolio.base_currency
    strategies = list(
        session.execute(
            select(Strategy)
            # The yardsticks of every backtest are in each strategy's Backtests tab; as rows
            # here they only read as two idle strategies.
            .where(Strategy.status.notin_(HIDDEN_STATUSES), Strategy.key.notin_(yardsticks.KEYS))
            .order_by(Strategy.key)
        ).scalars()
    )
    allocator = Allocator(session)
    allocations = allocator.current_rows(portfolio, now)
    # One marking feeds the valuation, every strategy's P&L and its exposure (the board
    # used to mark the book twice, a bar query per position each time).
    marks = ledger.mark_positions(session, portfolio, now, strict=False)
    equity = ledger.valuation(session, portfolio, now, marks=marks).equity
    # `target_pct` is the owner's BASE target, as on the allocation view, the strategy page
    # and the weekly review's facts: one meaning everywhere. The stored row in force can
    # be a tilted system copy, so the base is read from the allocator's report.
    # `effective_pct` beside it is base plus the live tilt, inside the bounds, scaled to
    # the budget (`StrategyAllocation.effective_pct`): what the bucket is sized from
    # (ledger B72). When the allocator cannot say, the stored row's target is shown as
    # the base and there is no effective figure.
    try:
        report = {r.strategy_id: r for r in allocator.target_report(portfolio, now, equity)}
    except (ledger.LedgerError, ValueError):
        report = {}
    initial = Decimal(portfolio.initial_capital)
    jobs = scheduled_jobs(get_settings())
    curves = history.strategy_curves(session, portfolio, now - SPARK_WINDOW, now)
    day: dict | None = None
    day_error = ""
    try:
        day = ledger.daily_pnl_by_strategy(session, portfolio, now)
    except ledger.LedgerError as exc:
        day_error = ledger_text(p, exc)
    pending = dict(
        session.execute(
            select(Order.strategy_id, func.count())
            .where(Order.portfolio_id == portfolio.id, Order.status.in_(OPEN_ORDER_STATUSES))
            .group_by(Order.strategy_id)
        ).all()
    )
    see_positions, see_calls = p.can_see("positions"), p.can_see("calls")
    last = _last_decisions(session, portfolio) if see_positions else {}
    # Under a plan delay the board shows the scores as they stood at the cutoff.
    calls = {
        r["strategy"]: r
        for r in calibration_table(session, group_by="strategy", as_of=visible_before(p, now))
    }
    stuck = {r["strategy"] for r in repeated_rejections(session)} if see_positions else set()
    rows: list[StrategyRow] = []
    for s in strategies:
        mine = [m for m in marks if m.position.strategy_id == s.id]
        unconverted = [m.instrument.symbol for m in mine if m.fx is None]
        exposure = sum((m.exposure_base for m in mine if m.fx is not None), Decimal("0"))
        alloc = allocations.get(s.id)
        target = Decimal(alloc.target_pct) if alloc is not None else None
        planned = report.get(s.id) if alloc is not None else None
        if planned is not None:
            target = Decimal(planned.base_pct)
        flags: list[str] = []
        total: Decimal | None = None
        try:
            total = ledger.strategy_pnl(session, portfolio, s.id, now, marks=marks).total
        except (ledger.LedgerError, ValueError) as exc:
            flags.append(f"P&L unavailable: {ledger_text(p, exc)}")
        if s.status == "paused":
            flags.append("paused")
        if s.key in stuck:
            flags.append("repeated risk rejections")
        if unconverted:
            flags.append(
                "no FX rate: " + ", ".join(sorted(unconverted)) if see_positions else "no FX rate"
            )
        if any(m.mark_source == "cost" for m in mine):
            flags.append("position carried at cost")
        stats = calls.get(s.key)
        bucket = initial * target / 100 if target else None
        if day is None and mine:
            flags.append(f"day P&L unavailable: {day_error}")
        day_total = (day[s.id].total if s.id in day else Decimal("0")) if day is not None else None
        rows.append(
            StrategyRow(
                key=s.key,
                name=s.name,
                family=s.family,
                markets=list(s.markets or []),
                status=s.status,
                target_pct=float(target) if target is not None else None,
                effective_pct=float(planned.effective_pct) if planned is not None else None,
                min_pct=float(alloc.min_pct)
                if alloc is not None and alloc.min_pct is not None
                else None,
                max_pct=float(alloc.max_pct)
                if alloc is not None and alloc.max_pct is not None
                else None,
                used_pct=_pct(exposure, equity),
                exposure=money(p, exposure, base),
                total_pnl=money(p, total, base),
                return_on_bucket_pct=_pct(total, bucket),
                positions_open=len(mine) if see_positions else None,
                pending_orders=int(pending.get(s.id, 0)) if see_positions else None,
                last_decision=last.get(s.id),
                calls=CallStats(
                    agent=s.key,
                    scored=stats["n"],
                    hit_rate=stats["hit_rate"],
                    brier=stats["mean_brier"],
                )
                if stats and see_calls
                else None,
                flags=flags,
                day_pnl=money(p, day_total, base) if day_total is not None else None,
                sparkline=history.sparkline(curves.get(s.id, []), total, bucket or initial),
                next_run=next_run(s, jobs),
            )
        )
    # Trading strategies first, then paused, then the ones only backtested so far.
    rank = {"live": 0, "paper": 0, "paused": 1}
    rows.sort(key=lambda r: (rank.get(r.status, 2), -(r.target_pct or 0), r.key))
    return rows


def attention(
    session: Session, p: Principal, settings: Settings, now: datetime | None = None
) -> list[AttentionItem]:
    """What needs the viewer. Operational items (worker, jobs, spend, keys) are for an
    admin only; a family viewer sees paused strategies and nothing about the machinery."""
    from sova.worker import heartbeat as hb
    from sova.worker.status import repeated_rejections

    now = now or datetime.now(UTC)
    items: list[AttentionItem] = []
    for s in session.execute(select(Strategy).where(Strategy.status == "paused")).scalars():
        items.append(
            AttentionItem(
                severity="warn",
                kind="strategy.paused",
                title=f"{s.key} is paused",
                ref={"kind": "strategy", "id": s.key},
            )
        )
    if p.can_see("positions") and p.portfolio_ids:
        # repeated_rejections reads every portfolio; only the owner's view is unscoped today.
        for r in repeated_rejections(session) if p.is_admin else []:
            items.append(
                AttentionItem(
                    severity="warn",
                    kind="risk.repeated_rejection",
                    title=f"{r['strategy']}: {r['action']} {r['symbol']} refused "
                    f"{r['count']} times in 24 h",
                    detail=f"failing check: {r['checks']}",
                    ref={"kind": "strategy", "id": r["strategy"]},
                )
            )
        cutoff = now - timedelta(days=float(settings.paper_order_max_age_days))
        stale = session.execute(
            select(func.count())
            .select_from(Order)
            .where(
                Order.portfolio_id.in_(p.portfolio_ids),
                Order.status.in_(OPEN_ORDER_STATUSES),
                Order.placed_at < cutoff,
            )
        ).scalar_one()
        if stale:
            items.append(
                AttentionItem(
                    severity="warn",
                    kind="orders.stale",
                    title=f"{stale} order(s) open for more than "
                    f"{settings.paper_order_max_age_days:g} days",
                )
            )
        items += _past_horizon(session, p, now)
    if not p.is_admin:
        return items
    items += _calendar_coverage(settings, now) + _limits_changed(session, now)
    beat = hb.read_heartbeat(hb.heartbeat_path(settings))
    if not hb.is_fresh(beat, now=now):
        age = hb.heartbeat_age(beat, now)
        items.insert(
            0,
            AttentionItem(
                severity="fault",
                kind="worker.down",
                title="Worker heartbeat is missing or stale",
                detail=(f"last beat {int(age.total_seconds() // 60)} min ago. " if age else "")
                + "Start it with `make worker-up`.",
                since=hb.heartbeat_time(beat),
            ),
        )
    here = {key: (f.out, f.why) for key, f in manifest.faults().items()}
    for key, (out, why) in {**here, **hb.strategy_faults(beat)}.items():
        items.insert(
            0,
            AttentionItem(
                severity="fault" if out else "warn",
                kind="strategy.left_out" if out else "strategy.fault",
                title=f"{key} is not running, and what it holds is not being managed"
                if out
                else f"Part of {key} is not running",
                detail=why,
            ),
        )
    for problem in hb.problems_of(beat):
        items.insert(0, AttentionItem(severity="fault", kind="worker.unhealthy", title=problem))
    failed = session.execute(
        select(Agent.key, func.count(), func.max(AgentRun.finished_at))
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(AgentRun.status == "failed", AgentRun.started_at > now - timedelta(hours=24))
        .group_by(Agent.key)
    ).all()
    for key, count, at in failed:
        items.append(
            AttentionItem(
                severity="warn",
                kind="job.failed",
                title=f"{key} failed {count} time(s) in 24 h",
                since=at,
                ref={"kind": "job", "id": key},
            )
        )
    items += _spend_and_keys(session, settings, now)
    return items


def _past_horizon(session: Session, p: Principal, now: datetime) -> list[AttentionItem]:
    """call_follower positions still open after their call's horizon ended: the doctor's
    `follower` row as data, with the doctor's own rule for what is merely waiting (an
    approved exit waits for the next fill slot, under 96 h across a long weekend; an exit
    not yet proposed waits for the next paper run, under 24 h)."""
    from sova.api.v1.access import portfolio_for
    from sova.strategies import call_follower

    try:
        # In a savepoint: if the report fails on a database error, only the savepoint is
        # rolled back and the rest of this request's reads go on (lessons/0012). Without
        # it the session would be left in a failed transaction.
        with session.begin_nested():
            rows = call_follower.overdue_for(session, portfolio_for(session, p), now=now)
    except Exception:  # the report is a convenience here, never a reason to fail the Desk
        return []
    late = [
        r
        for r in rows
        if not (
            ("waiting for a fill" in str(r["exit"]) and float(r["hours_past"]) < 96)
            or ("no exit decision" in str(r["exit"]) and float(r["hours_past"]) < 24)
        )
    ]
    late.sort(key=lambda r: -float(r["hours_past"]))
    return [
        AttentionItem(
            severity="warn",
            kind="position.past_horizon",
            title=f"{r['symbol']}: held {float(r['hours_past']):.0f} h past its call's horizon",
            detail=free_text(p, f"exit {r['exit']}"),
            ref={"kind": "prediction", "id": str(r["prediction_id"])},
        )
        for r in late[:8]
    ]


def _holidays_title(detail: str) -> str:
    """The doctor's "XBOM (NSE) holidays are recorded only through 2026-12-31 (3 days left)"."""
    known = r"\w+ \((\w+)\) holidays are recorded only through (\S+?)(?: \((-?\d+) days|:)"
    m = re.match(known, detail)
    if m is None:
        return detail[:200]
    left = f" ({m[3]} {'day' if m[3] == '1' else 'days'} left)" if m[3] else ""
    return f"{m[1]} holidays are known only until {wording.day(m[2])}{left}"


def _calendar_coverage(settings: Settings, now: datetime) -> list[AttentionItem]:
    """The doctor's `calendar` row: a precomputed exchange calendar that ends soon, after
    which every weekday counts as a session (lessons/0024)."""
    from sova.ops import doctor

    try:
        checks = doctor.check_calendars(doctor.DoctorContext(settings=settings, now=now))
    except Exception:
        return []
    return [
        AttentionItem(
            severity="warn",
            kind="calendar.coverage",
            title=_holidays_title(c.detail),
            detail="After that a holiday would count as a trading day. Add the new year's list "
            "to holidays.yaml (the steps are in the file).",
        )
        for c in checks
        if c.status == doctor.WARN
    ]


def _limits_changed(session: Session, now: datetime) -> list[AttentionItem]:
    """Risk limits or allocation bounds changed in the last 24 h (plan §5): the change
    stays in front of the owner for a day."""
    rows = session.execute(
        select(AuditLog)
        .where(AuditLog.action.in_(GUARDED_ACTIONS), AuditLog.ts > now - timedelta(hours=24))
        .order_by(AuditLog.ts.desc())
        .limit(10)
    ).scalars()
    return [
        AttentionItem(
            severity="info",
            kind="limits.changed",
            title=(
                f"Risk limit {r.object_id} changed"
                if r.action == "risk_limit.changed"
                else f"Allocation bounds of {(r.context or {}).get('strategy', '?')} changed"
            ),
            detail=str((r.context or {}).get("reason") or ""),
            since=r.ts,
            ref={"kind": "audit", "id": str(r.id)},
        )
        for r in rows
    ]


def _spend_and_keys(session: Session, settings: Settings, now: datetime) -> list[AttentionItem]:
    from sova.intelligence.cost import spend_today

    out: list[AttentionItem] = []
    budget = float(settings.llm_daily_budget_usd or 0)
    spent = float(spend_today(session, now, settings=settings).total_usd)
    if budget and spent >= 0.8 * budget:
        out.append(
            AttentionItem(
                severity="fault" if spent >= budget else "warn",
                kind="llm.budget",
                title=f"LLM spend today ${spent:.2f} of ${budget:.2f}",
                detail="hard stop is on" if settings.llm_budget_hard_stop else "hard stop is off",
            )
        )
    expires = (settings.anthropic_key_expires or "").strip()
    if expires:
        try:
            days = (datetime.fromisoformat(expires).date() - now.date()).days
        except ValueError:
            days = None
        if days is not None and days <= 14:
            out.append(
                AttentionItem(
                    severity="fault" if days <= 3 else "warn",
                    kind="llm.key_expiry",
                    title="Anthropic API key has expired"
                    if days < 0
                    else f"Anthropic API key expires in {days} {'day' if days == 1 else 'days'}",
                    detail="Chat uses its backup model after that. Renew it in the Claude Console.",
                )
            )
    return out
