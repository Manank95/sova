"""Deterministic 1d backtest loop (nautilus fallback; P4 acceptance harness).

For each session date t: mark to market at t's close, build a StrategyContext
whose `bars()` cannot see anything closing after t, call `on_schedule`, and
execute the resulting signals at the NEXT session's open through
`SimulatedPaperBroker` (slippage in bps). Sizing uses t's close (the latest
known price), never t+1's: marks are strict, so a symbol with no close known at t
(first bar is t+1) cannot be priced and its signal is recorded as rejected instead
of being sized off a close that had not happened yet. For 24/7 markets the "next
session open" is the next bar's own timestamp. Metrics include Sharpe against the null baselines
(buy-and-hold benchmark, seeded random direction). Writes a `backtests` row;
the portfolio and its chain live in a SAVEPOINT that is rolled back unless
`persist=True`.

A completed run is 'succeeded' only when it is evidence: at least one trade, bars for
every universe symbol and at least `settings.backtest_min_sessions` sessions.
Otherwise the row is 'degraded' with `metrics.gate_reasons` (a 0-signal run over a
window with no data is a valid execution, not a validation) and `sova paper promote`
refuses it unless the owner passes --force (audited). See `promotion_blockers`.
"""

from __future__ import annotations

import logging
import math
import statistics
import uuid
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, select

from sova.execution import portfolio as pf
from sova.execution.engine import ExecutionEngine
from sova.execution.registry import ensure_strategy_row, load_strategy
from sova.execution.strategy import SignalSpec
from sova.execution.yardsticks import random_direction_series
from sova.ingestion.marketdata.service import resolve_instrument, upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import Backtest, Bar, Fill, Instrument, Lot, Order, Portfolio
from sova.providers.broker.sim import SimulatedPaperBroker
from sova.services import audit

log = logging.getLogger("sova.backtest")

TRADING_DAYS = 252
DEFAULT_HISTORY_DAYS = (
    450  # calendar days of history loaded before `start` (12-1 momentum needs ~390)
)
DEFAULT_MIN_SESSIONS = 60  # only when settings cannot be read (matches config default)


def min_sessions_default() -> int:
    try:
        from sova.config import get_settings

        return int(get_settings().backtest_min_sessions)
    except Exception:  # pragma: no cover - settings unreadable
        return DEFAULT_MIN_SESSIONS


def gate_reasons(
    trades: int, missing_bars: list[str], sessions: list[date], min_sessions: int
) -> list[str]:
    """Why a completed run is 'degraded' rather than 'succeeded' (promotion evidence).
    Empty means the run passes the gate."""
    reasons: list[str] = []
    if int(trades) == 0:
        reasons.append("no trades")
    if missing_bars:
        reasons.append("no bars: " + ", ".join(sorted(missing_bars)))
    if len(sessions) < int(min_sessions):
        reasons.append(f"sessions {len(sessions)} < {int(min_sessions)}")
    return reasons


def latest_backtest(session, strategy_id) -> Backtest | None:
    """The most recent backtests row for a strategy, whatever its status — the gate
    judges the LATEST run, so a degraded re-run after a good one blocks promotion."""
    return session.execute(
        select(Backtest)
        .where(Backtest.strategy_id == strategy_id)
        .order_by(Backtest.finished_at.desc().nulls_last(), Backtest.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def promotion_blockers(bt: Backtest | None) -> list[str]:
    """Why `sova paper promote` must refuse (empty = clear): the latest row must be
    'succeeded' with metrics present and at least one trade. A degraded row carries
    its own reasons."""
    if bt is None:
        return ["no backtests row"]
    out: list[str] = []
    metrics = bt.metrics or {}
    if bt.status != "succeeded":
        out.append(f"latest backtest status {bt.status!r}")
        out.extend(r for r in (metrics.get("gate_reasons") or []) if r not in out)
    if not metrics:
        out.append("no metrics")
    elif int(metrics.get("trades") or 0) <= 0 and "no trades" not in out:
        out.append("no trades")
    return out


@dataclass
class BacktestResult:
    backtest_id: uuid.UUID | None
    strategy_key: str
    start: date
    end: date
    universe: list[str]
    metrics: dict[str, Any]
    equity_curve: list[tuple[date, Decimal]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    persisted: bool = False
    status: str = "succeeded"  # 'succeeded' | 'degraded' (see metrics["gate_reasons"])


class _History:
    """In-memory bars per symbol with a hard `known_at <= now` cutoff."""

    def __init__(self, market: str):
        self.market = market
        self._bars: dict[str, list[Bar]] = {}
        self._known: dict[str, list[datetime]] = {}
        self.by_date: dict[str, dict[date, Bar]] = {}

    def add(self, symbol: str, rows: list[Bar]) -> None:
        rows = sorted(rows, key=lambda b: b.ts)
        self._bars[symbol] = rows
        known = [mcal.bar_close_time(self.market, b.ts) for b in rows]
        self._known[symbol] = known
        self.by_date[symbol] = {k.date(): b for k, b in zip(known, rows, strict=True)}

    def bars(self, symbol: str, n: int, now: datetime, timeframe: str = "1d") -> list[Bar]:
        if timeframe != "1d" or symbol not in self._bars:
            return []
        idx = bisect_right(self._known[symbol], now)
        rows = self._bars[symbol][:idx]
        return rows[-n:] if n else rows

    def coverage(self, symbol: str) -> tuple[date | None, date | None]:
        rows = self._bars.get(symbol) or []
        if not rows:
            return None, None
        return rows[0].ts.date(), rows[-1].ts.date()


def _load_history(session, inst: Instrument, start: datetime, end: datetime) -> list[Bar]:
    return list(
        session.execute(
            select(Bar)
            .where(
                Bar.instrument_id == inst.id,
                Bar.timeframe == "1d",
                Bar.ts >= start,
                Bar.ts <= end,
            )
            .order_by(Bar.ts)
        )
        .scalars()
        .all()
    )


def _backfill(session, chain, inst: Instrument, start: datetime, end: datetime, notes: list[str]):
    rows = _load_history(session, inst, start, end)
    have_start = rows[0].ts.date() if rows else None
    have_end = rows[-1].ts.date() if rows else None
    need = (
        not rows
        or have_start > start.date() + timedelta(days=10)
        or have_end < end.date() - timedelta(days=6)
    )
    if need and chain is not None:
        try:
            fetched = chain.get_bars(
                inst.symbol, "1d", start, end + timedelta(days=1), asset_class=inst.asset_class
            )
            written = upsert_bars(
                session, inst, "1d", fetched, getattr(chain, "last_source", None) or "backtest"
            )
            session.flush()
            notes.append(
                f"{inst.symbol}: backfilled {written} bars via {getattr(chain, 'last_source', '?')}"
            )
            session.expire_all()
            rows = _load_history(session, inst, start, end)
        except Exception as exc:
            notes.append(f"{inst.symbol}: backfill failed ({type(exc).__name__}: {exc})")
    return rows


def _series_metrics(equity: list[float], initial: float) -> dict[str, Any]:
    if not equity:
        return {"total_return_pct": 0.0, "sharpe": 0.0, "max_drawdown_pct": 0.0}
    rets = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity)) if equity[i - 1] > 0]
    if len(rets) >= 2 and statistics.stdev(rets) > 0:
        sharpe = statistics.mean(rets) / statistics.stdev(rets) * math.sqrt(TRADING_DAYS)
        vol = statistics.stdev(rets) * math.sqrt(TRADING_DAYS) * 100
    else:
        sharpe, vol = 0.0, 0.0
    peak, max_dd = -math.inf, 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            max_dd = min(max_dd, e / peak - 1)
    return {
        "total_return_pct": round((equity[-1] / initial - 1) * 100, 4) if initial else 0.0,
        "sharpe": round(sharpe, 4),
        "volatility_pct": round(vol, 4),
        "max_drawdown_pct": round(max_dd * 100, 4),
    }


def _cagr_pct(initial: float, final: float, start: date, end: date) -> float:
    years = (end - start).days / 365.25
    if years <= 0 or initial <= 0 or final <= 0:
        return 0.0
    return round(((final / initial) ** (1 / years) - 1) * 100, 4)


def run_backtest(
    session,
    strategy_key: str,
    start: date,
    end: date,
    universe: list[str] | None = None,
    chain=None,
    persist: bool = False,
    initial_capital: Decimal = Decimal("100000"),
    reserved_capital: Decimal = Decimal("0"),
    slippage_bps: Decimal = Decimal("5"),
    fee_per_order: Decimal = Decimal("0"),
    market: str | None = None,
    benchmark: str | None = None,
    seed: int = 42,
    config_overrides: dict[str, Any] | None = None,
    history_days: int = DEFAULT_HISTORY_DAYS,
    min_sessions: int | None = None,
) -> BacktestResult:
    notes: list[str] = []
    strategy = load_strategy(strategy_key)
    row = ensure_strategy_row(session, type(strategy))
    # The backtest evaluates the strategy on the whole (throwaway) portfolio unless the
    # caller says otherwise; the DB row's config is never mutated.
    # `backtest: True` tells LLM-operated strategies to use their documented proxy
    # decision (no model call in a replay); code-only strategies ignore it.
    cfg = {**row.config, "bucket_pct": 100, "backtest": True, **(config_overrides or {})}
    if universe:
        cfg["universe"] = list(universe)
    view = SimpleNamespace(
        id=row.id,
        key=row.key,
        name=row.name,
        family=row.family,
        markets=row.markets,
        status=row.status,
        config=cfg,
    )
    benchmark = benchmark or cfg.get("benchmark") or "SPY"
    # Hour-scale strategies (`flat_by` on the class or in config) never hold overnight:
    # the daily proxy enters at the open and is flattened at that session's close.
    flat_by = cfg.get("flat_by") or getattr(strategy, "flat_by", None)

    # Universe + instruments (resolve seeded rows first so exchanges are kept)
    probe_engine = ExecutionEngine(
        session,
        broker=SimulatedPaperBroker(price_fn=lambda s, at=None: Decimal(0), allow_closed=True),
        risk_engine=None,
        use_allocator=False,
        now_fn=lambda: datetime.now(UTC),
        portfolio=_probe_portfolio(session),
        write_snapshot=False,
    )
    symbols = list(universe or strategy.universe(probe_engine.build_context(view)))
    if not symbols:
        raise ValueError(f"strategy {strategy_key} has an empty universe")
    # The strategy's regime index must be in the harness
    # view too, or `ctx.bars(regime_symbol)` is empty and a fail-closed regime filter
    # never lets a trade through (2026-11-02: every earlier run of one was 0 signals for
    # this reason). It is loaded, never traded.
    regime_symbol = cfg.get("regime_symbol")
    load_symbols = list(
        dict.fromkeys([*symbols, benchmark, *([regime_symbol] if regime_symbol else [])])
    )
    instruments = {
        sym: resolve_instrument(
            session, sym, create=True, asset_class=cfg.get("asset_class", "etf")
        )
        for sym in load_symbols
    }
    first = instruments[symbols[0]]
    market = market or mcal.market_for(first.symbol, first.asset_class, first.exchange)

    sessions = mcal.sessions_between(market, start, end)
    if len(sessions) < 2:
        raise ValueError(f"need at least two {market} sessions between {start} and {end}")

    hist_start = datetime.combine(start - timedelta(days=history_days), time(0), tzinfo=UTC)
    hist_end = datetime.combine(end + timedelta(days=1), time(23, 59), tzinfo=UTC)
    history = _History(market)
    for sym, inst in instruments.items():
        rows = _backfill(session, chain, inst, hist_start, hist_end, notes)
        history.add(sym, rows)
        if not rows:
            notes.append(f"{sym}: no bars available")
    if not history.by_date.get(benchmark):
        notes.append(f"benchmark {benchmark} has no bars; baseline metrics will be empty")

    # ---- throwaway portfolio inside a SAVEPOINT
    sp = session.begin_nested()
    owner = pf.ensure_owner(session)
    bt_portfolio = Portfolio(
        owner_id=owner.id,
        name=f"bt:{strategy_key}:{uuid.uuid4().hex[:8]}",
        base_currency="USD",
        mode="paper",
        initial_capital=Decimal(str(initial_capital)),
        reserved_capital=Decimal(str(reserved_capital)),
    )
    session.add(bt_portfolio)
    session.flush()

    equity_curve: list[tuple[date, Decimal]] = []
    pending: list[SignalSpec] = []
    marks: dict[str, Decimal] = {}
    totals = {"signals": 0, "approved": 0, "rejected": 0, "filled": 0, "unfilled": 0, "noops": 0}
    skipped_no_bar = 0
    flattened = 0
    # Opt-in per strategy (`config.backtest_conditional_fills`): a buy with `target_price`
    # is a buy-stop (filled at max(open, level) only on a session whose high reaches it),
    # a sell/close with `stop_price` a resting stop (filled at min(open, level) only when
    # the low reaches it); either expires otherwise. Off: every signal fills at the open.
    conditional = bool(cfg.get("backtest_conditional_fills"))
    cond_filled = cond_expired = 0

    for day in sessions:
        day_bars = {sym: history.by_date.get(sym, {}).get(day) for sym in load_symbols}
        # (a) execute yesterday's signals at today's open, sized at yesterday's close
        if pending:
            opens = {sym: Decimal(b.open) for sym, b in day_bars.items() if b is not None}
            prices = dict(opens)
            executable = []
            for s in pending:
                if s.symbol not in opens:
                    skipped_no_bar += 1
                    continue
                if conditional:
                    level, is_conditional = _conditional_fill(s, day_bars[s.symbol])
                    if level is None:
                        cond_expired += 1
                        continue
                    if is_conditional:
                        cond_filled += 1
                        prices[s.symbol] = level
                executable.append(s)
            if executable:
                open_ts = _session_open_ts(market, day, day_bars)
                broker = SimulatedPaperBroker(
                    price_fn=lambda sym, at=None, _o=prices: _o.get(sym),
                    slippage_bps=Decimal(str(slippage_bps)),
                    fee_per_order=Decimal(str(fee_per_order)),
                    allow_closed=True,
                    now_fn=lambda _t=open_ts: _t,
                )
                engine = ExecutionEngine(
                    session,
                    broker,
                    risk_engine=None,
                    use_allocator=False,
                    now_fn=lambda _t=open_ts: _t,
                    portfolio=bt_portfolio,
                    mark_fn=lambda sym, _m=dict(marks): _m.get(sym),
                    strict_marks=True,  # no close known at t -> no price -> rejected
                    write_snapshot=False,
                )
                rep = engine.process(view, executable)
                for k in totals:
                    totals[k] += getattr(rep, k)
            pending = []
        # (b) mark to market at today's close
        for sym, b in day_bars.items():
            if b is not None:
                marks[sym] = Decimal(b.close)
        any_bar = next((b for b in day_bars.values() if b is not None), None)
        close_ts = (
            mcal.bar_close_time(market, any_bar.ts)
            if any_bar is not None
            else mcal.next_close(market, datetime.combine(day, time(0), tzinfo=UTC))
        )
        # (b') daily proxy for intraday strategies: flat at today's close (and any
        # leveraged instrument with max_holding_days, whatever the strategy declared)
        if flat_by or any(
            (inst.constraints or {}).get("max_holding_days") for inst in instruments.values()
        ):
            closes = {sym: Decimal(b.close) for sym, b in day_bars.items() if b is not None}
            flat_engine = ExecutionEngine(
                session,
                SimulatedPaperBroker(
                    price_fn=lambda sym, at=None, _c=closes: _c.get(sym),
                    slippage_bps=Decimal(str(slippage_bps)),
                    fee_per_order=Decimal(str(fee_per_order)),
                    allow_closed=True,
                    now_fn=lambda _t=close_ts: _t,
                ),
                risk_engine=None,
                use_allocator=False,
                now_fn=lambda _t=close_ts: _t,
                portfolio=bt_portfolio,
                mark_fn=lambda sym, _m=dict(marks): _m.get(sym),
                strict_marks=True,
                write_snapshot=False,
            )
            held = pf.positions_by_symbol(session, bt_portfolio, row.id)
            targets = [
                sym
                for sym, qty in held.items()
                if qty > 0
                and (
                    flat_by
                    or (
                        instruments.get(sym) is not None
                        and (instruments[sym].constraints or {}).get("max_holding_days")
                    )
                )
            ]
            if targets:
                rep = flat_engine.flatten(
                    view,
                    now=close_ts,
                    reason=f"daily proxy: flat at the close ({flat_by or 'max_holding_days'})",
                    symbols=targets,
                )
                for k in totals:
                    totals[k] += getattr(rep, k)
                flattened += len(targets)
        snap = pf.snapshot(
            session, bt_portfolio, close_ts, price_fn=lambda sym, _m=dict(marks): _m.get(sym)
        )
        equity_curve.append((day, Decimal(snap.equity)))
        # (c) strategy sees nothing after today's close
        ctx_engine = ExecutionEngine(
            session,
            broker=SimulatedPaperBroker(price_fn=lambda s, at=None: Decimal(0), allow_closed=True),
            risk_engine=None,
            use_allocator=False,
            now_fn=lambda _t=close_ts: _t,
            portfolio=bt_portfolio,
            write_snapshot=False,
        )
        ctx = ctx_engine.build_context(
            view,
            now=close_ts,
            bars_fn=lambda s, n, tf="1d", _t=close_ts: history.bars(s, n, _t, tf),
        )
        pending = list(strategy.on_schedule(ctx))
    if pending:
        notes.append(f"{len(pending)} signals emitted after the last session were not executed")
    if skipped_no_bar:
        notes.append(f"{skipped_no_bar} signals skipped: no bar on the execution day")
    if conditional:
        notes.append(
            f"conditional fills: {cond_filled} stop-entry/resting-stop fills, "
            f"{cond_expired} expired"
        )

    # ---- metrics (computed before the savepoint decision so persist=False still reports)
    fills = session.execute(
        select(func.count(Fill.id), func.coalesce(func.sum(Fill.fee), 0))
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .where(Order.portfolio_id == bt_portfolio.id)
    ).one()
    closed = (
        session.execute(
            select(Lot.realized_pnl).where(
                Lot.portfolio_id == bt_portfolio.id, Lot.closed_at.is_not(None)
            )
        )
        .scalars()
        .all()
    )
    wins = sum(1 for p in closed if p is not None and p > 0)
    initial = float(initial_capital)
    eq = [float(e) for _, e in equity_curve]
    metrics = _series_metrics(eq, initial)
    metrics.update(
        {
            "cagr_pct": _cagr_pct(initial, eq[-1], sessions[0], sessions[-1]) if eq else 0.0,
            "initial_capital": initial,
            "final_equity": round(eq[-1], 2) if eq else initial,
            "sessions": len(sessions),
            "trades": int(fills[0]),
            "fees": float(fills[1]),
            "hit_rate": round(wins / len(closed), 4) if closed else None,
            "closed_lots": len(closed),
            **totals,
            "execution": "next_session_open"
            + (" -> flat at that session's close (daily proxy)" if flat_by else ""),
            "flattened_positions": flattened,
            "flat_by": flat_by,
            "slippage_bps": float(slippage_bps),
        }
    )
    if conditional:
        metrics["conditional_fills"] = {"filled": cond_filled, "expired": cond_expired}
        metrics["execution"] += " (buy-stop entries / resting stops: conditional fills)"
    metrics["baselines"] = _baseline_metrics(history, benchmark, sessions, initial, seed)
    bh, rnd = metrics["baselines"].get("buy_hold"), metrics["baselines"].get("random")
    if bh:
        metrics["sharpe_vs_buy_hold"] = round(metrics["sharpe"] - bh["sharpe"], 4)
        metrics["excess_return_vs_buy_hold_pct"] = round(
            metrics["total_return_pct"] - bh["total_return_pct"], 4
        )
    if rnd:
        metrics["sharpe_vs_random"] = round(metrics["sharpe"] - rnd["sharpe"], 4)
    min_sessions = min_sessions if min_sessions is not None else min_sessions_default()
    missing = [sym for sym in symbols if not history.by_date.get(sym)]
    reasons = gate_reasons(metrics["trades"], missing, sessions, min_sessions)
    metrics["gate_reasons"] = reasons
    metrics["gate_min_sessions"] = min_sessions
    status = "degraded" if reasons else "succeeded"
    if reasons:
        notes.append(f"degraded (not promotion evidence): {'; '.join(reasons)}")

    if persist:
        sp.commit()
        audit.record(
            session,
            actor_kind="system",
            actor_id="execution.backtest",
            action="portfolio.created",
            object_type="portfolio",
            object_id=str(bt_portfolio.id),
            after={"name": bt_portfolio.name, "backtest": True},
        )
    else:
        sp.rollback()

    bt = Backtest(
        strategy_id=row.id,
        period_start=datetime.combine(start, time(0), tzinfo=UTC),
        period_end=datetime.combine(end, time(0), tzinfo=UTC),
        universe={"symbols": symbols, "benchmark": benchmark, "market": market},
        params={
            **{k: v for k, v in cfg.items() if k != "universe"},
            "initial_capital": str(initial_capital),
            "reserved_capital": str(reserved_capital),
            "slippage_bps": str(slippage_bps),
            "fee_per_order": str(fee_per_order),
            "seed": seed,
            "persisted_portfolio": bt_portfolio.name if persist else None,
        },
        metrics=metrics,
        status=status,
        finished_at=datetime.now(UTC),
    )
    session.add(bt)
    session.flush()
    audit.record(
        session,
        actor_kind="system",
        actor_id="execution.backtest",
        action=f"backtest.{status}",
        object_type="backtest",
        object_id=str(bt.id),
        after={
            "strategy": strategy_key,
            "total_return_pct": metrics["total_return_pct"],
            "sharpe": metrics["sharpe"],
            "trades": metrics["trades"],
            "gate_reasons": reasons,
        },
    )
    return BacktestResult(
        backtest_id=bt.id,
        strategy_key=strategy_key,
        start=start,
        end=end,
        universe=symbols,
        metrics=metrics,
        equity_curve=equity_curve,
        notes=notes,
        persisted=persist,
        status=status,
    )


def _conditional_fill(spec: SignalSpec, bar: Bar) -> tuple[Decimal | None, bool]:
    """(fill price, conditional) for `spec` on `bar`'s session under conditional semantics.
    Price is None when the order would not have triggered (expired). Plain signals fill at
    the open with conditional=False; stop-entries / resting stops report conditional=True."""
    open_px = Decimal(bar.open)
    if spec.action == "buy" and spec.target_price is not None:
        level = Decimal(spec.target_price)
        if Decimal(bar.high) < level:
            return None, True
        return max(open_px, level), True
    if spec.action in ("sell", "close") and spec.stop_price is not None:
        level = Decimal(spec.stop_price)
        if Decimal(bar.low) > level:
            return None, True
        return min(open_px, level), True
    return open_px, False


def _session_open_ts(market: str, day: date, day_bars: dict[str, Bar | None]) -> datetime:
    """When `day`'s session opens, i.e. when yesterday's signals get filled. Exchange
    markets: the calendar's next open after midnight UTC (US: 13:30/14:30 UTC).
    24/7 markets (crypto, FX) are already open at the bar's timestamp (vendors stamp
    those bars at 00:00 UTC), so the fill is stamped with the bar's own ts — asking
    the calendar for the "next open" there would answer the following day."""
    day_start = datetime.combine(day, time(0), tzinfo=UTC)
    any_bar = next((b for b in day_bars.values() if b is not None), None)
    if any_bar is not None and mcal.is_open(market, any_bar.ts):
        return any_bar.ts
    return mcal.next_open(market, day_start)


def _probe_portfolio(session) -> Portfolio:
    """A transient Portfolio (never flushed) so `universe()` can be asked before the
    throwaway portfolio exists."""
    return Portfolio(
        owner_id=uuid.uuid4(), name="bt:probe", mode="paper", initial_capital=Decimal(0)
    )


def _baseline_metrics(
    history: _History, benchmark: str, sessions: list[date], initial: float, seed: int
) -> dict[str, Any]:
    by_date = history.by_date.get(benchmark) or {}
    closes = [float(by_date[d].close) for d in sessions if d in by_date]
    if len(closes) < 2:
        return {}
    bh_equity = [initial * c / closes[0] for c in closes]
    bh = {"symbol": benchmark, **_series_metrics(bh_equity, initial)}
    bh["cagr_pct"] = _cagr_pct(initial, bh_equity[-1], sessions[0], sessions[-1])
    # Random direction: decide long/flat at close t (seeded by date), hold through t+1.
    flags = random_direction_series(sessions[: len(closes) - 1], seed)
    rnd_equity = [initial]
    for i in range(1, len(closes)):
        r = closes[i] / closes[i - 1] - 1 if flags[i - 1] else 0.0
        rnd_equity.append(rnd_equity[-1] * (1 + r))
    rnd = {"symbol": benchmark, "seed": seed, **_series_metrics(rnd_equity, initial)}
    rnd["days_long"] = int(sum(flags))
    rnd["cagr_pct"] = _cagr_pct(initial, rnd_equity[-1], sessions[0], sessions[-1])
    return {"buy_hold": bh, "random": rnd}


# ------------------------------------------------------------ intraday replay
def _backfill_intraday(
    session, chain, inst: Instrument, timeframe: str, start: datetime, end: datetime, notes
) -> int:
    """Ensure `timeframe` bars exist for [start, end]; fetch through the chain when the
    stored coverage is thin (fewer than 70% of the sessions have any bar)."""
    market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
    days = mcal.sessions_between(market, start.date(), end.date())
    have = session.execute(
        select(func.count(func.distinct(func.date(Bar.ts)))).where(
            Bar.instrument_id == inst.id,
            Bar.timeframe == timeframe,
            Bar.ts >= start,
            Bar.ts <= end,
        )
    ).scalar_one()
    if days and have >= 0.7 * len(days):
        return int(have)
    if chain is None:
        if not have:
            notes.append(f"{inst.symbol}: no {timeframe} bars stored (no chain to backfill)")
        return int(have)
    try:
        fetched = chain.get_bars(inst.symbol, timeframe, start, end, asset_class=inst.asset_class)
        written = upsert_bars(
            session, inst, timeframe, fetched, getattr(chain, "last_source", None) or "backtest"
        )
        session.flush()
        notes.append(
            f"{inst.symbol}: backfilled {written} {timeframe} bars via "
            f"{getattr(chain, 'last_source', '?')}"
        )
    except Exception as exc:
        notes.append(f"{inst.symbol}: {timeframe} backfill failed: {type(exc).__name__}: {exc}")
    return session.execute(
        select(func.count(func.distinct(func.date(Bar.ts)))).where(
            Bar.instrument_id == inst.id,
            Bar.timeframe == timeframe,
            Bar.ts >= start,
            Bar.ts <= end,
        )
    ).scalar_one()


def run_intraday_backtest(
    session,
    strategy_key: str,
    start: date,
    end: date,
    timeframe: str = "5m",
    universe: list[str] | None = None,
    chain=None,
    persist: bool = False,
    initial_capital: Decimal = Decimal("100000"),
    reserved_capital: Decimal = Decimal("0"),
    slippage_bps: Decimal = Decimal("5"),
    fee_per_order: Decimal = Decimal("0"),
    market: str | None = None,
    benchmark: str | None = None,
    seed: int = 42,
    config_overrides: dict[str, Any] | None = None,
    decision_time: str = "08:30",
    history_days: int = 60,
    min_sessions: int | None = None,
) -> BacktestResult:
    """Replay stored intraday bars session by session through `ExecutionEngine.
    run_intraday`: at `decision_time` (market-local) the strategy's `on_schedule` runs
    with `backtest: True` (proxy decision, registered as a retrodiction prediction so
    `on_bar` finds it), then every bar of the session is dispatched with the clock
    pinned to its close, fills at the bar close +/- slippage, and the engine's flatten
    rules close the day. Marks come from the latest KNOWN 5m/1d close. Same metrics,
    baselines and `backtests` row as the daily harness (`execution` says so)."""
    from sova.execution import intraday
    from sova.execution.engine import sim_broker_from_bars

    notes: list[str] = []
    strategy = load_strategy(strategy_key)
    row = ensure_strategy_row(session, type(strategy))
    cfg = {
        **row.config,
        "bucket_pct": 100,
        "backtest": True,
        "intraday_backtest": True,
        "register_backtest_predictions": True,
        "intraday_timeframe": timeframe,
        **(config_overrides or {}),
    }
    if universe:
        cfg["universe"] = list(universe)
    view = SimpleNamespace(
        id=row.id,
        key=row.key,
        name=row.name,
        family=row.family,
        markets=row.markets,
        status=row.status,
        config=cfg,
    )
    benchmark = benchmark or cfg.get("benchmark") or "SPY"
    probe_engine = ExecutionEngine(
        session,
        broker=SimulatedPaperBroker(price_fn=lambda s, at=None: Decimal(0), allow_closed=True),
        risk_engine=None,
        use_allocator=False,
        now_fn=lambda: datetime.now(UTC),
        portfolio=_probe_portfolio(session),
        write_snapshot=False,
    )
    symbols = list(universe or strategy.universe(probe_engine.build_context(view)))
    if not symbols:
        raise ValueError(f"strategy {strategy_key} has an empty universe")
    # The strategy's regime index must be in the harness
    # view too, or `ctx.bars(regime_symbol)` is empty and a fail-closed regime filter
    # never lets a trade through (2026-11-02: every earlier run of one was 0 signals for
    # this reason). It is loaded, never traded.
    regime_symbol = cfg.get("regime_symbol")
    load_symbols = list(
        dict.fromkeys([*symbols, benchmark, *([regime_symbol] if regime_symbol else [])])
    )
    instruments = {
        sym: resolve_instrument(
            session, sym, create=True, asset_class=cfg.get("asset_class", "etf")
        )
        for sym in load_symbols
    }
    first = instruments[symbols[0]]
    market = market or mcal.market_for(first.symbol, first.asset_class, first.exchange)
    sessions = mcal.sessions_between(market, start, end)
    if not sessions:
        raise ValueError(f"no {market} sessions between {start} and {end}")

    hist_start = datetime.combine(start - timedelta(days=history_days), time(0), tzinfo=UTC)
    hist_end = datetime.combine(end + timedelta(days=1), time(23, 59), tzinfo=UTC)
    history = _History(market)  # 1d bars: benchmark baselines
    for sym, inst in instruments.items():
        history.add(sym, _backfill(session, chain, inst, hist_start, hist_end, notes))
    day_start = datetime.combine(start, time(0), tzinfo=UTC) - timedelta(days=1)
    day_end = datetime.combine(end, time(23, 59), tzinfo=UTC) + timedelta(days=1)
    covered = {
        sym: _backfill_intraday(session, chain, inst, timeframe, day_start, day_end, notes)
        for sym, inst in instruments.items()
        if sym in symbols
    }
    if not any(covered.values()):
        raise ValueError(
            f"no {timeframe} bars for {symbols} between {start} and {end}; run "
            f"`sova intraday bars {','.join(symbols)} --timeframe {timeframe}` or pass a chain"
        )

    sp = session.begin_nested()
    owner = pf.ensure_owner(session)
    bt_portfolio = Portfolio(
        owner_id=owner.id,
        name=f"bt:{strategy_key}:{timeframe}:{uuid.uuid4().hex[:8]}",
        base_currency="USD",
        mode="paper",
        initial_capital=Decimal(str(initial_capital)),
        reserved_capital=Decimal(str(reserved_capital)),
    )
    session.add(bt_portfolio)
    session.flush()

    clock = {"t": datetime.combine(start, time(0), tzinfo=UTC)}
    engine = ExecutionEngine(
        session,
        broker=SimulatedPaperBroker(price_fn=lambda s, at=None: Decimal(0), allow_closed=True),
        risk_engine=None,
        use_allocator=False,
        now_fn=lambda: clock["t"],
        portfolio=bt_portfolio,
        write_snapshot=False,
        mark_timeframes=("1d", timeframe),
    )
    engine.broker = sim_broker_from_bars(
        session,
        now_fn=engine.now,
        timeframes=("1d", timeframe),
        slippage_bps=Decimal(str(slippage_bps)),
        fee_per_order=Decimal(str(fee_per_order)),
    )
    equity_curve: list[tuple[date, Decimal]] = []
    totals = {"signals": 0, "approved": 0, "rejected": 0, "filled": 0, "unfilled": 0, "noops": 0}
    briefs = 0
    for day in sessions:
        sess = intraday.session_for_day(market, day)
        if sess is None:
            continue
        clock["t"] = sess.local(decision_time)
        ctx = engine.build_context(view, now=clock["t"])
        try:
            pre = list(strategy.on_schedule(ctx) or [])
            briefs += 1
        except Exception as exc:
            notes.append(f"{day}: on_schedule failed: {type(exc).__name__}: {exc}")
            pre = []
        if pre:  # a daily-proxy strategy answering with entries: execute at the open
            clock["t"] = sess.open + intraday.timeframe_span(timeframe)
            rep = engine.process(view, pre, now=clock["t"])
            for k in totals:
                totals[k] += getattr(rep, k)
        clock["t"] = sess.close
        rep = engine.run_intraday(view, now=sess.close, timeframe=timeframe, impl=strategy)
        for k in totals:
            totals[k] += getattr(rep, k)
        snap = pf.snapshot(session, bt_portfolio, sess.close, price_fn=engine.mark)
        equity_curve.append((day, Decimal(snap.equity)))

    fills = session.execute(
        select(func.count(Fill.id), func.coalesce(func.sum(Fill.fee), 0))
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .where(Order.portfolio_id == bt_portfolio.id)
    ).one()
    closed = (
        session.execute(
            select(Lot.realized_pnl).where(
                Lot.portfolio_id == bt_portfolio.id, Lot.closed_at.is_not(None)
            )
        )
        .scalars()
        .all()
    )
    open_at_end = pf.positions_by_symbol(session, bt_portfolio, row.id)
    wins = sum(1 for p in closed if p is not None and p > 0)
    initial = float(initial_capital)
    eq = [float(e) for _, e in equity_curve]
    metrics = _series_metrics(eq, initial)
    metrics.update(
        {
            "cagr_pct": _cagr_pct(initial, eq[-1], sessions[0], sessions[-1]) if eq else 0.0,
            "initial_capital": initial,
            "final_equity": round(eq[-1], 2) if eq else initial,
            "sessions": len(sessions),
            "briefs": briefs,
            "trades": int(fills[0]),
            "fees": float(fills[1]),
            "hit_rate": round(wins / len(closed), 4) if closed else None,
            "closed_lots": len(closed),
            "open_positions_at_end": {k: str(v) for k, v in open_at_end.items()},
            **totals,
            "execution": f"intraday {timeframe} replay: fills at bar close, flat by rule",
            "slippage_bps": float(slippage_bps),
            "intraday_coverage_days": covered,
        }
    )
    metrics["baselines"] = _baseline_metrics(history, benchmark, sessions, initial, seed)
    bh, rnd = metrics["baselines"].get("buy_hold"), metrics["baselines"].get("random")
    if bh:
        metrics["sharpe_vs_buy_hold"] = round(metrics["sharpe"] - bh["sharpe"], 4)
        metrics["excess_return_vs_buy_hold_pct"] = round(
            metrics["total_return_pct"] - bh["total_return_pct"], 4
        )
    if rnd:
        metrics["sharpe_vs_random"] = round(metrics["sharpe"] - rnd["sharpe"], 4)
    if open_at_end:
        notes.append(f"positions still open at the end: {open_at_end} (flatten rule missed?)")
    min_sessions = min_sessions if min_sessions is not None else min_sessions_default()
    missing = [sym for sym in symbols if not covered.get(sym)]
    reasons = gate_reasons(metrics["trades"], missing, sessions, min_sessions)
    metrics["gate_reasons"] = reasons
    metrics["gate_min_sessions"] = min_sessions
    status = "degraded" if reasons else "succeeded"
    if reasons:
        notes.append(f"degraded (not promotion evidence): {'; '.join(reasons)}")

    if persist:
        sp.commit()
    else:
        sp.rollback()
    bt = Backtest(
        strategy_id=row.id,
        period_start=datetime.combine(start, time(0), tzinfo=UTC),
        period_end=datetime.combine(end, time(0), tzinfo=UTC),
        universe={"symbols": symbols, "benchmark": benchmark, "market": market},
        params={
            **{k: v for k, v in cfg.items() if k != "universe"},
            "timeframe": timeframe,
            "decision_time": decision_time,
            "initial_capital": str(initial_capital),
            "reserved_capital": str(reserved_capital),
            "slippage_bps": str(slippage_bps),
            "fee_per_order": str(fee_per_order),
            "seed": seed,
            "persisted_portfolio": bt_portfolio.name if persist else None,
        },
        metrics=metrics,
        status=status,
        finished_at=datetime.now(UTC),
    )
    session.add(bt)
    session.flush()
    audit.record(
        session,
        actor_kind="system",
        actor_id="execution.backtest",
        action=f"backtest.{status}",
        object_type="backtest",
        object_id=str(bt.id),
        after={
            "strategy": strategy_key,
            "mode": f"intraday:{timeframe}",
            "total_return_pct": metrics["total_return_pct"],
            "sharpe": metrics["sharpe"],
            "trades": metrics["trades"],
            "gate_reasons": reasons,
        },
    )
    return BacktestResult(
        backtest_id=bt.id,
        strategy_key=strategy_key,
        start=start,
        end=end,
        universe=symbols,
        metrics=metrics,
        equity_curve=equity_curve,
        notes=notes,
        persisted=persist,
        status=status,
    )
