"""Equity and P&L curves from stored history only (P5 plan §6.2, §6.3).

What is stored: `portfolio_snapshots` (written by the engine after a run that filled an
order: equity, cash and every position's base-currency value at that moment), `fills`
(append-only) and daily bars. What is not stored: a mark for every day. So:

- The portfolio curve is the snapshot equity, the last snapshot of each UTC day, plus one
  point for "now" from the ledger. Days on which nothing filled have no point; the chart
  draws a line across them and `notes` says how many days are covered.
- A strategy's curve uses the identity the ledger itself rests on: its contribution to
  equity is the value of what it holds minus the net cash it has spent. The value at a
  snapshot is the sum of that strategy's positions in the snapshot; the cash is every
  fill of the strategy up to the snapshot (buys cost notional + fee, sells yield notional
  - fee). No lot or average-cost arithmetic is involved, so partial closes and splits
  cannot bend it. The last point is `ledger.strategy_pnl(...).total`, the exact figure.
  Foreign cash is converted at the FX rate recorded in the same snapshot when one of its
  positions carries that currency, else at today's rate (constant-currency, ledger B13).

Nothing here is interpolated or invented: a series with too few points has few points.
"""

from __future__ import annotations

import bisect
import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal, ledger_text, money
from sova.api.v1.schemas import CurvePoint, Performance, PerformanceStats
from sova.execution import portfolio as ledger
from sova.execution.fx import FxCache
from sova.models import Bar, Fill, Instrument, Lot, Order, Portfolio, PortfolioSnapshot, Strategy

RANGE_DAYS = {"1m": 30, "3m": 91, "6m": 182}
RANGES = ("1m", "3m", "6m", "ytd", "all")
SPARK_POINTS = 30
SHARPE_MIN_RETURNS = 20
SHARPE_MAX_GAP = timedelta(days=4)  # a weekend plus a holiday; longer gaps are not "daily"
ZERO = Decimal("0")
DEFAULT_BENCHMARK = "SPY"


class BadRange(ValueError):
    pass


def range_start(key: str, now: datetime) -> datetime | None:
    """Start of a named range; None for `all`."""
    if key not in RANGES:
        raise BadRange(f"range must be one of {', '.join(RANGES)}")
    if key == "all":
        return None
    if key == "ytd":
        return datetime(now.year, 1, 1, tzinfo=UTC)
    return now - timedelta(days=RANGE_DAYS[key])


@dataclass
class Snap:
    ts: datetime
    equity: Decimal
    positions: dict[str, Any] = field(default_factory=dict)


def daily_snapshots(
    session: Session,
    portfolio: Portfolio,
    since: datetime | None,
    now: datetime,
    with_positions: bool = False,
) -> list[Snap]:
    """The last snapshot of each UTC day, oldest first."""
    day = func.date(func.timezone("UTC", PortfolioSnapshot.ts))
    cols = [PortfolioSnapshot.ts, PortfolioSnapshot.equity]
    if with_positions:
        cols.append(PortfolioSnapshot.positions)
    stmt = select(*cols).where(
        PortfolioSnapshot.portfolio_id == portfolio.id, PortfolioSnapshot.ts <= now
    )
    if since is not None:
        stmt = stmt.where(PortfolioSnapshot.ts >= since)
    rows = session.execute(stmt.distinct(day).order_by(day, PortfolioSnapshot.ts.desc())).all()
    return [Snap(r[0], Decimal(r[1]), (r[2] or {}) if with_positions else {}) for r in rows]


# ------------------------------------------------------------------------- benchmark
def benchmark_closes(
    session: Session, symbol: str | None, since: datetime, now: datetime
) -> tuple[list[datetime], list[Decimal]]:
    """Daily closes of the benchmark from a week before `since` (so the first point has
    a close behind it even after a holiday)."""
    inst = ledger.resolve_symbol(session, symbol) if symbol else None
    if inst is None:
        return [], []
    rows = session.execute(
        select(Bar.ts, Bar.close)
        .where(
            Bar.instrument_id == inst.id,
            Bar.timeframe == "1d",
            Bar.ts >= since - timedelta(days=7),
            Bar.ts <= now,
        )
        .order_by(Bar.ts)
    ).all()
    return [r[0] for r in rows], [Decimal(r[1]) for r in rows]


def _close_at(ts_list: list[datetime], closes: list[Decimal], at: datetime) -> Decimal | None:
    i = bisect.bisect_right(ts_list, at)
    return closes[i - 1] if i else None


def _benchmark_pct(ts_list, closes, start: datetime, at: datetime) -> float | None:
    first, last = _close_at(ts_list, closes, start), _close_at(ts_list, closes, at)
    if not first or last is None:
        return None
    return round(float((last / first - 1) * 100), 2)


# ----------------------------------------------------------------------------- stats
def _pct(part: Decimal | None, whole: Decimal | None) -> float | None:
    if part is None or not whole:
        return None
    return round(float(part / whole * 100), 2) + 0.0  # + 0.0: never "-0.0"


def _sharpe(points: list[tuple[datetime, float]]) -> tuple[float | None, int]:
    """Annualised Sharpe of the returns between consecutive stored points no more than
    `SHARPE_MAX_GAP` apart, against a zero (cash) null. (None, n) below the minimum."""
    rets = [
        r for (t0, _), (t1, r) in zip(points, points[1:], strict=False) if t1 - t0 <= SHARPE_MAX_GAP
    ]
    n = len(rets)
    if n < SHARPE_MIN_RETURNS:
        return None, n
    mean = sum(rets) / n
    std = math.sqrt(sum((r - mean) ** 2 for r in rets) / (n - 1))
    if std == 0:
        return None, n
    return round(mean / std * math.sqrt(252), 2), n


def _trade_stats(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None | object,
    since: datetime | None,
    fx: FxCache,
) -> tuple[int, Decimal, Decimal, float | None, int]:
    """(fills, traded notional, fees) in the range and (hit rate, closed lots) all time,
    money in the base currency at today's rate."""
    stmt = (
        select(
            Instrument.currency,
            func.count(Fill.id),
            func.coalesce(func.sum(Fill.quantity * Fill.price), 0),
            func.coalesce(func.sum(Fill.fee), 0),
        )
        .select_from(Fill)
        .join(Order, Order.id == Fill.order_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id == portfolio.id)
        .group_by(Instrument.currency)
    )
    lots = select(func.count(Lot.id), func.count(Lot.id).filter(Lot.realized_pnl > 0)).where(
        Lot.portfolio_id == portfolio.id, Lot.closed_at.is_not(None)
    )
    if strategy_id is not ...:
        stmt = stmt.where(Order.strategy_id == strategy_id)
        lots = lots.where(Lot.strategy_id == strategy_id)
    if since is not None:
        stmt = stmt.where(Fill.filled_at >= since)
    trades, traded, fees = 0, ZERO, ZERO
    for ccy, n, notional, fee in session.execute(stmt):
        rate, _ = fx.rate(ccy)
        trades += int(n)
        if rate is not None:
            traded += Decimal(notional) * rate
            fees += Decimal(fee) * rate
    closed, wins = session.execute(lots).one()
    return trades, traded, fees, (round(wins / closed, 4) if closed else None), int(closed)


# ------------------------------------------------------------------- portfolio curve
def portfolio_equity(
    session: Session, p: Principal, portfolio: Portfolio, range_key: str, now: datetime
) -> Performance:
    since = range_start(range_key, now)
    base = portfolio.base_currency
    initial = Decimal(portfolio.initial_capital)
    snaps = daily_snapshots(session, portfolio, since, now)
    series = [(s.ts, s.equity) for s in snaps]
    notes: list[str] = []
    try:
        series.append((now, ledger.valuation(session, portfolio, now).equity))
    except (ledger.FxRateMissing, ledger.LedgerError) as exc:
        notes.append(f"no point for now: the book cannot be valued ({ledger_text(p, exc)})")
    start = series[0][0] if series else now
    bench_ts, bench = benchmark_closes(session, DEFAULT_BENCHMARK, start, now)
    # The range's own base: the first stored point in it (for `all`, the first snapshot).
    first = series[0][1] if series else None
    points: list[CurvePoint] = []
    peak: Decimal | None = None
    worst = 0.0
    for ts, equity in series:
        peak = equity if peak is None else max(peak, equity)
        dd = round(float((equity / peak - 1) * 100), 2) if peak else None
        worst = min(worst, dd or 0.0)
        points.append(
            CurvePoint(
                t=ts,
                value=money(p, equity, base),
                return_pct=_pct(equity - initial, initial),
                rebased_pct=_pct(equity - first, first),
                benchmark_pct=_benchmark_pct(bench_ts, bench, start, ts),
                drawdown_pct=dd,
            )
        )
    fx = FxCache(session, base, now)
    trades, traded, fees, hit_rate, closed = _trade_stats(session, portfolio, ..., since, fx)
    rets = [(series[0][0], 0.0)] if series else []
    rets += [
        (t1, float(e1 / e0 - 1))
        for (_, e0), (t1, e1) in zip(series, series[1:], strict=False)
        if e0
    ]
    sharpe, n = _sharpe(rets)
    notes += _coverage_notes(series, since, now, n, sharpe)
    return Performance(
        scope="portfolio",
        range=range_key,
        value_kind="equity",
        basis=(
            "Equity recorded in portfolio_snapshots (the last snapshot of each UTC day; one "
            "is written after a run that fills an order), plus the ledger's equity now. "
            "The chart and the return over the range are measured from the first point of "
            "the range, on the same footing as the benchmark; the table also gives the "
            "return since inception, against initial capital."
        ),
        base_currency=base,
        benchmark=DEFAULT_BENCHMARK if bench else None,
        denominator=money(p, first, base),
        points=points,
        stats=PerformanceStats(
            return_pct=points[-1].rebased_pct if points else None,
            max_drawdown_pct=round(worst, 2) if points else None,
            hit_rate=hit_rate,
            closed_lots=closed,
            trades=trades,
            turnover_pct=_pct(traded, initial),
            traded=money(p, traded, base),
            fees=money(p, fees, base),
            sharpe=sharpe,
            sharpe_n=n,
        ),
        notes=notes,
    )


def _coverage_notes(series, since, now, n: int, sharpe) -> list[str]:
    if not series:
        return ["no stored history in this range"]
    span = max(1, (now - (since or series[0][0])).days)
    out = [
        f"{len(series)} points over {span} days: a day has a point only when an order "
        "filled on it (plus now)"
    ]
    if sharpe is None:
        out.append(
            f"Sharpe not shown: {n} daily returns between stored points at most "
            f"{SHARPE_MAX_GAP.days} days apart, {SHARPE_MIN_RETURNS} needed"
        )
    else:
        out.append(
            f"Sharpe from {n} returns between stored points at most {SHARPE_MAX_GAP.days} "
            "days apart, annualised by sqrt(252), against cash at 0 %"
        )
    return out


# -------------------------------------------------------------------- strategy curves
def _snapshot_rates(positions: dict[str, Any]) -> dict[str, Decimal]:
    rates: dict[str, Decimal] = {}
    for entry in positions.values():
        ccy, rate = entry.get("currency"), entry.get("fx_rate")
        if ccy and rate not in (None, "", "None", "0"):
            try:
                rates.setdefault(ccy, Decimal(str(rate)))
            except ArithmeticError:
                continue
    return rates


def strategy_curves(
    session: Session,
    portfolio: Portfolio,
    since: datetime | None,
    now: datetime,
    only: uuid.UUID | None = None,
) -> dict[uuid.UUID, list[tuple[datetime, Decimal]]]:
    """strategy id -> [(snapshot time, cumulative P&L in the base currency)], oldest
    first, starting at the strategy's first fill. One read of the daily snapshots and
    one of the fills for every strategy (the board calls this once)."""
    snaps = daily_snapshots(session, portfolio, since, now, with_positions=True)
    if not snaps:
        return {}
    stmt = (
        select(
            Order.strategy_id,
            Fill.filled_at,
            Order.side,
            Fill.quantity,
            Fill.price,
            Fill.fee,
            Instrument.currency,
        )
        .select_from(Fill)
        .join(Order, Order.id == Fill.order_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id == portfolio.id, Order.strategy_id.is_not(None))
        .order_by(Fill.filled_at)
    )
    if only is not None:
        stmt = stmt.where(Order.strategy_id == only)
    flows: dict[uuid.UUID, list[tuple[datetime, str, Decimal]]] = {}
    for sid, at, side, quantity, px, fee, ccy in session.execute(stmt):
        notional = Decimal(quantity) * Decimal(px)
        spent = notional + Decimal(fee) if side == "buy" else -(notional - Decimal(fee))
        flows.setdefault(sid, []).append((at, ccy, spent))
    today = FxCache(session, portfolio.base_currency, now)
    out: dict[uuid.UUID, list[tuple[datetime, Decimal]]] = {sid: [] for sid in flows}
    for snap in snaps:
        rates = _snapshot_rates(snap.positions)
        value: dict[str, Decimal] = {}
        for entry in snap.positions.values():
            sid = entry.get("strategy_id")
            if sid:
                value[sid] = value.get(sid, ZERO) + Decimal(str(entry.get("notional") or 0))
        for sid, rows in flows.items():
            if rows[0][0] > snap.ts:
                continue  # not trading yet
            spent = ZERO
            usable = True
            for at, ccy, amount in rows:
                if at > snap.ts:
                    break
                rate = rates.get(ccy) or today.rate(ccy)[0]
                if rate is None:
                    usable = False
                    break
                spent += amount * rate
            if usable:
                out[sid].append((snap.ts, value.get(str(sid), ZERO) - spent))
    return out


def sparkline(
    curve: list[tuple[datetime, Decimal]], total_now: Decimal | None, denominator: Decimal
) -> list[float]:
    """Cumulative P&L as % of `denominator`, the last SPARK_POINTS stored days plus now."""
    if not denominator:
        return []
    values = [pnl for _, pnl in curve][-(SPARK_POINTS - 1) :]
    if total_now is not None:
        values.append(total_now)
    return [round(float(v / denominator * 100), 3) for v in values] if len(values) > 1 else []


def strategy_performance(
    session: Session,
    p: Principal,
    portfolio: Portfolio,
    strategy: Strategy,
    denominator: Decimal | None,
    range_key: str,
    now: datetime,
) -> Performance:
    since = range_start(range_key, now)
    base = portfolio.base_currency
    notes: list[str] = []
    series = list(
        strategy_curves(session, portfolio, since, now, only=strategy.id).get(strategy.id, [])
    )
    fx = FxCache(session, base, now)
    try:
        total = ledger.strategy_pnl(session, portfolio, strategy.id, now, fx=fx).total
        series.append((now, total))
    except (ledger.FxRateMissing, ledger.LedgerError, ValueError) as exc:
        notes.append(f"no point for now: P&L unavailable ({ledger_text(p, exc)})")
    if denominator is None:
        notes.append("no allocation target: returns are not expressed as a % of a bucket")
    symbol = (strategy.config or {}).get("benchmark") or DEFAULT_BENCHMARK
    start = series[0][0] if series else now
    bench_ts, bench = benchmark_closes(session, symbol, start, now)
    # The range's own base: the first stored point in it (for `all`, the strategy's first
    # snapshot after it started trading).
    first = series[0][1] if series else ZERO
    points: list[CurvePoint] = []
    peak: Decimal | None = None
    worst: float | None = None
    for ts, pnl in series:
        peak = pnl if peak is None else max(peak, pnl)
        dd = _pct(pnl - peak, denominator)
        worst = dd if worst is None or (dd is not None and dd < worst) else worst
        points.append(
            CurvePoint(
                t=ts,
                value=money(p, pnl, base),
                return_pct=_pct(pnl, denominator),
                rebased_pct=_pct(pnl - first, denominator),
                benchmark_pct=_benchmark_pct(bench_ts, bench, start, ts),
                drawdown_pct=dd,
            )
        )
    trades, traded, fees, hit_rate, closed = _trade_stats(
        session, portfolio, strategy.id, since, fx
    )
    rets: list[tuple[datetime, float]] = []
    if denominator:
        rets = [(series[0][0], 0.0)] if series else []
        rets += [
            (t1, float((v1 - v0) / denominator))
            for (_, v0), (t1, v1) in zip(series, series[1:], strict=False)
        ]
    sharpe, n = _sharpe(rets)
    notes += _coverage_notes(series, since, now, n, sharpe)
    if bench and symbol != DEFAULT_BENCHMARK:
        notes.append(f"benchmark {symbol} is the strategy's own (config.benchmark), price return")
    return Performance(
        scope="strategy",
        key=strategy.key,
        range=range_key,
        value_kind="pnl",
        basis=(
            "Cumulative P&L = value of the strategy's positions in each stored snapshot (the "
            "last of each UTC day) minus the net cash of its fills up to that snapshot; the "
            "last point is the ledger's P&L now. Percentages are P&L over initial capital x "
            "the current target %. The chart and the return over the range are measured "
            "from the first point of the range, on the same footing as the benchmark; the "
            "table also gives the figure since inception."
        ),
        base_currency=base,
        benchmark=symbol if bench else None,
        denominator=money(p, denominator, base),
        points=points,
        stats=PerformanceStats(
            return_pct=points[-1].rebased_pct if points else None,
            max_drawdown_pct=worst,
            hit_rate=hit_rate,
            closed_lots=closed,
            trades=trades,
            turnover_pct=_pct(traded, denominator),
            traded=money(p, traded, base),
            fees=money(p, fees, base),
            sharpe=sharpe,
            sharpe_n=n,
        ),
        notes=notes,
    )
