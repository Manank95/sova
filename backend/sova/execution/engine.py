"""Execution engine: signal -> Signal row -> sizing -> ProposedTrade -> RiskEngine ->
Decision -> Order -> broker -> Fill -> lots/positions -> snapshot, with an audit
entry per hop. Rejected proposals are recorded as `rejected` decisions, never
dropped. Paper only: orders are written with mode='paper' and the DB CHECK plus
`assert_paper_mode` in every broker refuse anything else (ADR-0005).

Market hours: strategies tick after the close, so with `defer_when_closed` an
approved order is left in status 'new' (pending) while the instrument's market is
closed and `fill_pending()` submits it at the next open — the same
next-session-open semantics the backtest uses. If the market is still closed at
fill time (weekday holiday) and the broker would refuse, the order stays 'new'
and is re-deferred (audited once), never rejected. Brokers that queue after-hours
orders themselves (Alpaca paper) are submitted immediately.

Asynchronous fills: a broker may accept an order without filling it (Alpaca answers
`accepted`/`pending_new`; fills arrive later). Such orders sit in 'submitted' (or
'partially_filled') with a `broker_order_id`; `reconcile_submitted()` polls the
broker's `get_order`, books only the quantity not yet recorded (idempotent: recorded
sum of fills vs the broker's cumulative filled quantity), marks terminal statuses and
audits every transition. A decision becomes 'executed' only when its order is fully
filled; a partial fill leaves it 'approved'. The sim fills synchronously, so
reconciliation is a no-op for it.
"""

from __future__ import annotations

import dataclasses
import inspect
import logging
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.execution import intraday
from sova.execution import portfolio as pf
from sova.execution.fx import FxRateMissing
from sova.execution.registry import ensure_strategy_row, load_strategy
from sova.execution.strategy import SignalSpec, StrategyContext
from sova.ingestion.marketdata.service import resolve_instrument
from sova.knowledge import calendar as mcal
from sova.models import (
    AuditLog,
    Bar,
    Decision,
    Fill,
    Instrument,
    Order,
    Portfolio,
    Prediction,
    Signal,
    Strategy,
)
from sova.models.trading import ORDER_STATUSES
from sova.providers.base import (
    BrokerAdapter,
    FillResult,
    LiveTradingLockedError,
    LLMProvider,
    OrderRequest,
    OrderResult,
)
from sova.risk.engine import ProposedTrade, RiskEngine
from sova.services import audit

log = logging.getLogger("sova.execution")

ACTOR = "execution.engine"
DEFAULT_BUCKET_PCT = Decimal("10")
DEFAULT_SIZE_PCT = Decimal("5")
DEFAULT_SLIPPAGE_BUFFER_BPS = Decimal("10")
IN_FLIGHT_STATUSES = ("submitted", "partially_filled")
_TIMEFRAME_SPAN = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "1wk": timedelta(days=7),
}
_PRICE_Q = Decimal("0.00000001")


@dataclass
class RunReport:
    strategy_key: str
    portfolio_id: uuid.UUID
    signals: int = 0
    approved: int = 0
    rejected: int = 0
    filled: int = 0  # orders fully filled
    partial: int = 0  # orders with a partial fill still working at the broker
    unfilled: int = 0  # orders that ended (or are still working) with no fill
    pending: int = 0  # deferred to the next session open
    reconciled: int = 0  # in-flight orders polled at the broker
    cancelled: int = 0  # broker cancels/expiries/rejects, or pending buys a flatten cancelled
    holds: int = 0
    noops: int = 0
    refused: int = 0  # signals from an advisory strategy without auto_paper_trade
    signal_ids: list[uuid.UUID] = field(default_factory=list)
    decision_ids: list[uuid.UUID] = field(default_factory=list)
    order_ids: list[uuid.UUID] = field(default_factory=list)
    fill_ids: list[uuid.UUID] = field(default_factory=list)
    snapshot_id: uuid.UUID | None = None
    equity: Decimal | None = None
    cash: Decimal | None = None
    bucket: Decimal | None = None
    bucket_source: str = ""
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in dataclasses.fields(self):
            v = getattr(self, f.name)
            if isinstance(v, list):
                v = [str(x) for x in v]
            elif isinstance(v, uuid.UUID | Decimal):
                v = str(v)
            out[f.name] = v
        return out


@dataclass
class _Sizing:
    side: str | None
    quantity: Decimal
    notional: Decimal
    checks: list[dict[str, Any]]
    note: str
    noop: bool = False

    @property
    def ok(self) -> bool:
        return self.side is not None and self.quantity > 0 and all(c["passed"] for c in self.checks)


def _check(name: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"check": name, "passed": bool(passed), "detail": detail}


def make_proposal(**kwargs: Any) -> ProposedTrade:
    """Construct ProposedTrade with only the fields the current class exposes — the
    risk stream extends it in parallel (strategy_id, instrument_id, quantity, price)."""
    names = {f.name for f in dataclasses.fields(ProposedTrade)}
    return ProposedTrade(**{k: v for k, v in kwargs.items() if k in names})


def default_allocator(session: Session):
    """The allocator is optional: use sova.risk.allocation when it has landed."""
    try:
        from sova.risk.allocation import Allocator  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        return Allocator(session)
    except Exception:
        try:
            return Allocator()
        except Exception as exc:  # pragma: no cover - depends on the risk stream's API
            log.warning("allocator present but not constructible: %s", exc)
            return None


def known_close(
    session: Session, symbol: str, at: datetime, timeframes: tuple[str, ...] = ("1d",)
) -> Decimal | None:
    """Close of the most recent bar KNOWN at `at` across `timeframes` (known-at
    semantics: a 1d bar counts once its session has closed, an intraday bar once
    ts + span has passed). With ("1d", "5m") this is the latest 5m close during the
    session and yesterday's daily close before the first 5m bar completes."""
    inst = resolve_instrument(session, symbol, create=False)
    if inst is None:
        return None
    market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
    best: tuple[datetime, Decimal] | None = None
    for tf in timeframes:
        rows = (
            session.execute(
                select(Bar)
                .where(Bar.instrument_id == inst.id, Bar.timeframe == tf, Bar.ts <= at)
                .order_by(Bar.ts.desc())
                .limit(3)
            )
            .scalars()
            .all()
        )
        for b in rows:
            k = bar_known_at(b, market, tf)
            if k <= at and (best is None or k > best[0]):
                best = (k, Decimal(b.close))
                break
    return best[1] if best else None


def sim_broker_from_bars(
    session: Session,
    now: datetime | None = None,
    allow_closed: bool = False,
    now_fn: Callable[[], datetime] | None = None,
    timeframes: tuple[str, ...] = ("1d",),
    **kwargs: Any,
):
    """Strict SimulatedPaperBroker priced from stored bars. Default: the latest stored
    1d close at or before the evaluation time (P3 semantics). With `timeframes`
    including an intraday frame (e.g. ("1d", "5m")) the reference price is the close
    of the latest bar KNOWN at the evaluation time, so intraday fills happen at the
    bar's close +/- slippage. `now_fn` (e.g. `engine.now`) lets the broker follow a
    clock the caller pins per bar; `now` is the legacy fixed clock. `allow_closed` is
    an explicit owner choice (smoke runs)."""
    from sova.providers.broker.sim import SimulatedPaperBroker

    use_known_at = any(tf != "1d" for tf in timeframes)

    def price_fn(symbol: str, at: datetime | None = None) -> Decimal | None:
        ref = at or (now_fn() if now_fn is not None else now)
        if use_known_at:
            return known_close(session, symbol, ref or datetime.now(UTC), timeframes)
        inst = resolve_instrument(session, symbol, create=False)
        px = pf.latest_close(session, inst, ref) if inst is not None else None
        return Decimal(px) if px is not None else None

    clock = now_fn if now_fn is not None else ((lambda: now) if now is not None else None)
    return SimulatedPaperBroker(
        price_fn=price_fn, allow_closed=allow_closed, now_fn=clock, **kwargs
    )


def bar_known_at(bar: Bar, market: str, timeframe: str) -> datetime:
    """When a bar's close became public: session close for 1d bars (vendors stamp
    them at session start), ts + span for intraday bars."""
    if timeframe == "1d":
        return mcal.bar_close_time(market, bar.ts)
    span = _TIMEFRAME_SPAN.get(timeframe)
    return bar.ts + span if span else bar.ts


# Markets whose deferred sim orders fill at the next session's open. Futures venues
# (CME_ENERGY, MCX ...) are left on the old path: their sessions span two calendar days
# and `session_for_day` does not map a daily bar to its open (no strategy orders a future
# today); 24/7 markets are never deferred.
NEXT_OPEN_MARKETS = ("US", "NSE", "BSE")


class ExecutionEngine:
    def __init__(
        self,
        session: Session,
        broker: BrokerAdapter,
        risk_engine: RiskEngine | None = None,
        allocator: Any = None,
        now_fn: Callable[[], datetime] | None = None,
        portfolio: Portfolio | None = None,
        mark_fn: Callable[[str], Decimal | None] | None = None,
        write_snapshot: bool = True,
        llm: LLMProvider | None = None,
        use_allocator: bool = True,
        defer_when_closed: bool = False,
        strict_marks: bool = False,
        mark_timeframes: tuple[str, ...] = ("1d",),
        sim_clock: bool | None = None,
    ):
        self.session = session
        self.broker = broker
        self.risk = risk_engine
        # Timeframes `mark()` may price from (known-at semantics). ("1d",) keeps the P3
        # behaviour; intraday runs add "5m"/"1m" so marks follow the session.
        self.mark_timeframes = tuple(mark_timeframes) or ("1d",)
        # Set while a structural close (flatten / holding-limit) is being processed: the
        # risk engine is not consulted for closes that only reduce exposure.
        self._structural_close: str | None = None
        if allocator is not None:
            self.allocator = allocator
        else:
            self.allocator = default_allocator(session) if use_allocator else None
        self._now_fn = now_fn
        # Simulated time (backtests, `--now`): fills are stamped with the engine clock
        # and `ctx.predictions` is "as of now" (retrodictions by as_of, no status
        # filter). Decided ONCE here — an explicit `sim_clock` or a supplied `now_fn`;
        # `_pinned` (intraday bars, flatten) moves only the clock, never this flag.
        self._sim_clock = bool(sim_clock) if sim_clock is not None else now_fn is not None
        self.portfolio = portfolio or pf.ensure_default_portfolio(session)
        self._mark_fn = mark_fn
        # strict: a symbol `mark_fn` cannot price has NO price (backtests must never
        # fall back to the bars table, where a same-day stamp could leak t+1's close)
        self.strict_marks = strict_marks
        self.write_snapshot = write_snapshot
        self.llm = llm
        self.defer_when_closed = defer_when_closed
        self._instruments: dict[str, Instrument | None] = {}

    # ------------------------------------------------------------------ helpers
    def now(self) -> datetime:
        return self._now_fn() if self._now_fn else datetime.now(UTC)

    def _broker_name(self) -> str | None:
        """Pending (deferred) orders are per broker: only those THIS broker will
        submit count as committed exposure or as cancellable by a flatten."""
        return getattr(self.broker, "name", None)

    def instrument(self, symbol: str, create: bool = False, asset_class: str = "equity"):
        inst = self._instruments.get(symbol)
        if inst is None:
            inst = resolve_instrument(self.session, symbol, create=create, asset_class=asset_class)
            self._instruments[symbol] = inst
        return inst

    def _price_base(self, inst_or_symbol, price_ccy, now) -> tuple[Decimal | None, str | None]:
        """Instrument-currency price -> base currency for bucket/cash math. Base-currency
        instruments pass through; foreign ones need an FX bar as of `now` (fail closed)."""
        if price_ccy is None:
            return None, None
        inst = inst_or_symbol
        if isinstance(inst_or_symbol, str):
            inst = (
                self.session.execute(
                    select(Instrument).where(
                        Instrument.symbol == inst_or_symbol, Instrument.is_active
                    )
                )
                .scalars()
                .first()
            )
        ccy = (getattr(inst, "currency", None) or self.portfolio.base_currency).upper()
        if ccy == self.portfolio.base_currency.upper():
            return price_ccy, None
        try:
            px = pf.sizing_price_base(
                self.session, self.portfolio, inst, now, price_fn=lambda s, at=None: price_ccy
            )
        except (pf.LedgerError, FxRateMissing) as exc:
            return None, f"no FX rate for {ccy}: {exc}"
        return px, f"{ccy} priced in {self.portfolio.base_currency} for sizing"

    def mark(self, symbol: str, now: datetime | None = None) -> Decimal | None:
        """Latest price KNOWN at `now`: the injected mark first, else the close of the
        latest 1d bar whose session had closed by `now` (a bar stamped this morning is
        not known until tonight — B11 semantics, no t+1 leak)."""
        if self._mark_fn is not None:
            try:
                px = self._mark_fn(symbol)
            except Exception:
                px = None
            if px is not None:
                return Decimal(px)
        if self.strict_marks:
            return None
        now = now or self.now()
        if self.mark_timeframes != ("1d",):
            return known_close(self.session, symbol, now, self.mark_timeframes)
        known = self._known_bars(symbol, 1, "1d", now)
        return Decimal(known[-1].close) if known else None

    def _known_bars(self, symbol: str, n: int, timeframe: str, now: datetime) -> list[Bar]:
        """Bars whose close is at or before `now` (a 1d bar stamped this morning is not
        known until the session closes — B11 semantics)."""
        inst = self.instrument(symbol)
        if inst is None:
            return []
        rows = (
            self.session.execute(
                select(Bar)
                .where(Bar.instrument_id == inst.id, Bar.timeframe == timeframe, Bar.ts <= now)
                .order_by(Bar.ts.desc())
                .limit(n + 2)
            )
            .scalars()
            .all()
        )
        market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
        known = [b for b in rows if bar_known_at(b, market, timeframe) <= now]
        known.reverse()
        return known[-n:] if n else known

    def build_context(
        self,
        strategy_row,
        now: datetime | None = None,
        bars_fn: Callable[[str, int, str], list[Bar]] | None = None,
    ) -> StrategyContext:
        now = now or self.now()
        session, portfolio = self.session, self.portfolio
        sim_clock = self._sim_clock

        def bars(symbol: str, n: int, timeframe: str = "1d") -> list[Bar]:
            return self._known_bars(symbol, n, timeframe, now)

        broker = self._broker_name()

        def positions() -> dict[str, Decimal]:
            return pf.committed_positions_by_symbol(
                session, portfolio, strategy_row.id, broker=broker
            )

        def predictions(
            symbol: str | None = None,
            entity_id: Any = None,
            min_confidence: float | None = None,
            limit: int = 50,
        ) -> list[Prediction]:
            # "Open as of `now`" is a property of the horizon, not of today's status:
            # a prediction known before `now` whose horizon has not ended yet is what
            # a strategy could have seen then, whether or not it has since been scored
            # (filtering status=='open' at wall-clock is survivorship bias in a
            # backtest). Under a simulated clock "known" means `as_of` when it is set:
            # a retrodiction (`sova retrodict`) is stamped registered_at at insert time
            # but was knowable at as_of, so it can fire in a replay. Under the real
            # clock only LIVE predictions registered by now count and the status
            # filter is kept, so live paper never acts on a retrodiction or on a
            # withdrawn / invalidated claim.
            if sim_clock:
                known_at = func.coalesce(Prediction.as_of, Prediction.registered_at)
                stmt = select(Prediction).where(known_at <= now, Prediction.horizon_end > now)
            else:
                known_at = Prediction.registered_at
                stmt = select(Prediction).where(
                    Prediction.registered_at <= now,
                    Prediction.horizon_end > now,
                    Prediction.status == "open",
                    Prediction.mode == "live",
                )
            if symbol:
                stmt = stmt.join(Instrument, Instrument.id == Prediction.instrument_id).where(
                    Instrument.symbol == symbol
                )
            if entity_id is not None:
                stmt = stmt.where(Prediction.entity_id == entity_id)
            if min_confidence is not None:
                stmt = stmt.where(Prediction.confidence >= Decimal(str(min_confidence)))
            return list(
                session.execute(stmt.order_by(known_at.desc()).limit(limit)).scalars().all()
            )

        def is_open(market: str) -> bool:
            return mcal.is_open(market, now)

        def bucket() -> Decimal:
            val = pf.valuation(session, portfolio, now, price_fn=self.mark)
            return self.bucket_notional(strategy_row, now, val.equity)[0]

        return StrategyContext(
            bucket=bucket,
            now=now,
            portfolio=portfolio,
            strategy=strategy_row,
            bars=bars_fn or bars,
            positions=positions,
            predictions=predictions,
            is_open=is_open,
            llm=self.llm,
            session=session,
        )

    # -------------------------------------------------------------------- bucket
    def bucket_notional(self, strategy_row, now: datetime, equity: Decimal) -> tuple[Decimal, str]:
        """Allocator effective target x equity (sova.risk.allocation.Allocator:
        `bucket_notional(portfolio, strategy_id, now)`, 0 when the strategy has no
        deployable allocation). Falls back to strategies.config['bucket_pct'] (default
        10%) when there is no allocator or no allocation — the risk engine's
        `strategy_bucket` check still has the final word on paper runs."""
        alloc = self.allocator
        note = ""
        if alloc is not None:
            try:
                val = None
                if hasattr(alloc, "bucket_notional"):
                    val = alloc.bucket_notional(self.portfolio, strategy_row.id, now)
                elif hasattr(alloc, "effective_targets"):
                    targets = alloc.effective_targets(self.portfolio, now) or {}
                    pct = targets.get(strategy_row.id)
                    val = equity * Decimal(str(pct)) / 100 if pct is not None else None
                if val is not None and Decimal(str(val)) > 0:
                    return pf._money(Decimal(str(val))), "allocator"
                note = " (allocator: no deployable allocation)"
            except Exception as exc:  # the allocator must never block paper execution
                log.warning("allocator failed for %s: %s", strategy_row.key, exc)
                note = f" (allocator error: {type(exc).__name__})"
        pct = Decimal(str(strategy_row.config.get("bucket_pct", DEFAULT_BUCKET_PCT)))
        return pf._money(equity * pct / 100), f"config.bucket_pct={pct}{note}"

    # -------------------------------------------------------------------- sizing
    def _estimate_fee(
        self, asset_class: str, quantity: Decimal, price: Decimal, exchange: str = ""
    ) -> Decimal:
        """What the broker would charge for this fill (sim: its FeeModel incl. venue
        schedules such as NSE transaction taxes; Alpaca: 0; brokers without an estimate: 0)."""
        fn = getattr(self.broker, "estimate_fee", None)
        if fn is None or quantity <= 0:
            return Decimal(0)
        try:
            if exchange and "exchange" in inspect.signature(fn).parameters:
                return Decimal(
                    str(fn(asset_class, Decimal(quantity), Decimal(price), exchange=exchange))
                )
            return Decimal(str(fn(asset_class, Decimal(quantity), Decimal(price))))
        except Exception as exc:  # never let a fee lookup block sizing
            log.warning("fee estimate failed (%s): %s", type(self.broker).__name__, exc)
            return Decimal(0)

    def _slippage_factor(self, cfg: dict[str, Any]) -> Decimal:
        """1 + buffer: the larger of the strategy's `slippage_buffer_bps` (default 10)
        and the slippage the broker says it applies."""
        buffer_bps = Decimal(str(cfg.get("slippage_buffer_bps", DEFAULT_SLIPPAGE_BUFFER_BPS)))
        broker_bps = getattr(self.broker, "slippage_bps", None)
        if broker_bps is not None:
            try:
                buffer_bps = max(buffer_bps, Decimal(str(broker_bps)))
            except Exception:
                pass
        return 1 + buffer_bps / Decimal(10000)

    def _size(
        self,
        spec: SignalSpec,
        strategy_row,
        bucket: Decimal,
        price: Decimal | None,
        held: Decimal,
        cash_available: Decimal,
        now: datetime,
        asset_class: str = "equity",
        sellable: Decimal | None = None,
        exchange: str = "",
    ) -> _Sizing:
        checks: list[dict[str, Any]] = []
        if price is None or price <= 0:
            checks.append(_check("price_available", False, f"no known close for {spec.symbol}"))
            return _Sizing(None, Decimal(0), Decimal(0), checks, "no price")
        checks.append(_check("price_available", True, f"latest known close {price}"))
        cfg = strategy_row.config
        fractional = bool(cfg.get("fractional_units", False))
        step = Decimal("0.0001") if fractional else Decimal(1)
        size_pct = Decimal(
            str(
                spec.size_pct_of_bucket
                if spec.size_pct_of_bucket is not None
                else cfg.get("default_size_pct", DEFAULT_SIZE_PCT)
            )
        )
        exposure = pf.strategy_exposure(
            self.session, self.portfolio, strategy_row.id, now, price_fn=self.mark
        )
        # orders deferred to the next open are already committed against the bucket
        for sym, signed in pf.pending_orders_by_symbol(
            self.session, self.portfolio, strategy_row.id, broker=self._broker_name()
        ).items():
            px, _ = self._price_base(sym, self.mark(sym, now), now)
            if px is not None:
                exposure += signed * px
        exposure = max(exposure, Decimal(0))
        headroom = max(bucket - exposure, Decimal(0))
        held_notional = held * price
        # Buys are sized off the pre-fill mark: keep room for slippage AND the broker's
        # fee so the fill can never push cash below the owner's reserve. The fee is
        # estimated at the largest quantity cash could buy (fees are monotone in size),
        # then the chosen quantity is verified against the worst-case fill.
        slip = self._slippage_factor(cfg)
        fill_px = price * slip
        est_fee = (
            self._estimate_fee(asset_class, cash_available / fill_px, fill_px, exchange)
            if cash_available > 0
            else Decimal(0)
        )
        cash_cap = max((cash_available - est_fee) / slip, Decimal(0))

        def units(notional: Decimal) -> Decimal:
            if notional <= 0:
                return Decimal(0)
            q = notional / price
            if fractional:
                return q.quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
            return Decimal(int(q))

        def affordable(q: Decimal) -> Decimal:
            """Trim until notional at the worst-case fill price plus its fee fits."""
            for _ in range(100):
                if q <= 0 or q * fill_px + self._estimate_fee(
                    asset_class, q, fill_px, exchange
                ) <= (cash_available):
                    return q
                q -= step
            return max(q, Decimal(0))

        if spec.action == "buy":
            target = bucket * size_pct / 100
            notional = min(target, headroom, cash_cap)
            qty = affordable(units(notional))
            checks.append(
                _check(
                    "strategy_bucket_headroom",
                    headroom > 0,
                    f"bucket {bucket} exposure {exposure} headroom {headroom} target {target:.2f}",
                )
            )
            checks.append(
                _check(
                    "cash_available",
                    cash_available > 0,
                    f"cash above reserve {cash_available} (slippage x{slip}, est. fee {est_fee})",
                )
            )
            checks.append(
                _check("sizing", qty > 0, f"{qty} units at {price} (notional {qty * price:.2f})")
            )
            return _Sizing("buy", qty, pf._money(qty * price), checks, f"buy {size_pct}% of bucket")

        # Sells are capped by what is actually held and not already spoken for by a
        # pending sell (`sellable`); `held` (granted: position + pending buys) only feeds
        # the buy / rebalance target math. Without this a deferred buy inflates a close.
        sellable = held if sellable is None else sellable
        if spec.action in ("sell", "close"):
            detail = f"held {sellable}" + (f" (committed {held})" if held != sellable else "")
            checks.append(_check("position_available", sellable > 0, detail))
            if sellable <= 0:
                return _Sizing(None, Decimal(0), Decimal(0), checks, "nothing to sell")
            if spec.action == "close" or spec.size_pct_of_bucket is None:
                qty = sellable
            else:
                qty = min(units(bucket * size_pct / 100), sellable)
            checks.append(_check("sizing", qty > 0, f"{qty} units at {price}"))
            return _Sizing("sell", qty, pf._money(qty * price), checks, spec.action)

        # rebalance: move this symbol's notional to size_pct of the bucket
        target = bucket * size_pct / 100
        delta = target - held_notional
        if delta > 0:
            notional = min(delta, headroom, cash_cap)
            qty = affordable(units(notional))
            side = "buy"
        else:
            qty = min(units(-delta), sellable)
            side = "sell"
        checks.append(
            _check(
                "strategy_bucket_headroom",
                True,
                f"bucket {bucket} exposure {exposure} target {target:.2f} held {held_notional:.2f}",
            )
        )
        if qty <= 0:
            return _Sizing(
                side, Decimal(0), Decimal(0), checks, "rebalance delta below one unit", noop=True
            )
        checks.append(_check("sizing", True, f"{side} {qty} units at {price}"))
        return _Sizing(
            side, qty, pf._money(qty * price), checks, f"rebalance to {size_pct}% of bucket"
        )

    # --------------------------------------------------------------------- runs
    def run_schedule(self, strategy_key: str) -> RunReport:
        strategy = load_strategy(strategy_key)
        row = ensure_strategy_row(self.session, type(strategy))
        ctx = self.build_context(row)
        signals = strategy.on_schedule(ctx)
        return self.process(row, signals)

    def process(
        self,
        strategy_row,
        signals: list[SignalSpec],
        now: datetime | None = None,
        impl=None,
    ) -> RunReport:
        """Run every signal through sizing, risk and the broker. Defense in depth for ADVISORY
        strategies (`advisory = True` on the class): their signals are refused here — audited as
        `signal.refused_advisory`, no signal/decision rows — unless the row's config has
        `auto_paper_trade` set, whatever the strategy code emitted. `impl` is the implementation
        when the caller has it (a class not in the registry, tests); otherwise the registry is
        consulted by key."""
        now = now or self.now()
        report = RunReport(strategy_key=strategy_row.key, portfolio_id=self.portfolio.id)
        val = pf.valuation(self.session, self.portfolio, now, price_fn=self.mark)
        bucket, source = self.bucket_notional(strategy_row, now, val.equity)
        report.equity, report.cash, report.bucket, report.bucket_source = (
            val.equity,
            val.cash,
            bucket,
            source,
        )
        if signals and self._refuse_advisory(strategy_row, signals, impl, report):
            self.session.flush()
            return report
        for spec in signals:
            self._process_one(strategy_row, spec, now, bucket, report)
        if self.write_snapshot:
            self._snapshot(strategy_row.key, now, report)
        self.session.flush()
        return report

    def _refuse_advisory(self, strategy_row, signals: list[SignalSpec], impl, report) -> bool:
        """True (and audited) when `strategy_row` belongs to an advisory strategy class
        and `config.auto_paper_trade` is not on: nothing of this batch is processed."""
        cls = type(impl) if impl is not None else None
        if cls is None:
            try:
                cls = type(load_strategy(strategy_row.key))
            except Exception:  # unknown key (tests, retired code): nothing to refuse on
                return False
        if not getattr(cls, "advisory", False):
            return False
        if bool((strategy_row.config or {}).get("auto_paper_trade")):
            return False
        report.refused = len(signals)
        report.notes.append(
            f"{len(signals)} signal(s) refused: {strategy_row.key} is advisory and "
            "config.auto_paper_trade is off"
        )
        audit.record(
            self.session,
            actor_kind="system",
            actor_id=ACTOR,
            action="signal.refused_advisory",
            object_type="strategy",
            object_id=str(strategy_row.id),
            after={
                "signals": [
                    {"symbol": s.symbol, "action": s.action, "strength": float(s.strength)}
                    for s in signals
                ],
                "reason": "advisory strategy without config.auto_paper_trade",
            },
            context={"strategy": strategy_row.key, "portfolio_id": str(self.portfolio.id)},
        )
        log.warning(
            "refused %d signal(s) from advisory strategy %s (auto_paper_trade off)",
            len(signals),
            strategy_row.key,
        )
        return True

    # ---------------------------------------------------------------- intraday
    @contextmanager
    def _pinned(self, at: datetime):
        """Run with the engine clock pinned to `at` (a bar's close): every row the
        block writes — signal, decision, order — is stamped with the bar time, and a
        sim broker built with `now_fn=engine.now` prices/gates at it. Only the clock
        moves: whether time is simulated (`_sim_clock`) was fixed at construction, so
        a real-clock intraday run keeps the `status=='open'` / live-only prediction
        filter and books Alpaca fills at the broker's fill time, not the bar close."""
        saved = self._now_fn
        self._now_fn = lambda: at
        try:
            yield
        finally:
            self._now_fn = saved

    def _strategy_row(self, strategy, impl=None):
        """(implementation, strategies row) from a key, a row or a backtest view.
        `impl` lets callers pass an instance that is not in the registry (tests)."""
        if isinstance(strategy, str):
            impl = impl or load_strategy(strategy)
            return impl, ensure_strategy_row(self.session, type(impl))
        return impl or load_strategy(strategy.key), strategy

    @staticmethod
    def _cfg(strategy_obj, row, key: str, default: Any = None) -> Any:
        """Strategy parameter: DB config, then the class attribute/default_config."""
        cfg = getattr(row, "config", None) or {}
        if key in cfg:
            return cfg[key]
        defaults = getattr(strategy_obj, "default_config", None) or {}
        if key in defaults:
            return defaults[key]
        return getattr(strategy_obj, key, default)

    def _tick_cursor(self, row, session_day: str) -> dict[str, datetime]:
        """Per-symbol timestamp of the last intraday bar dispatched to the strategy in
        this session (from the latest `strategy.intraday_tick` audit row)."""
        entry = self.session.execute(
            select(AuditLog)
            .where(
                AuditLog.object_type == "strategy",
                AuditLog.object_id == str(row.id),
                AuditLog.action == "strategy.intraday_tick",
                AuditLog.context["portfolio_id"].astext == str(self.portfolio.id),
                AuditLog.context["session_date"].astext == session_day,
            )
            .order_by(AuditLog.ts.desc(), AuditLog.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if entry is None:
            return {}
        raw = (entry.after or {}).get("last_bar_ts") or {}
        return {sym: datetime.fromisoformat(ts) for sym, ts in raw.items()}

    def run_intraday(
        self,
        strategy,
        now: datetime | None = None,
        timeframe: str | None = None,
        symbols: list[str] | None = None,
        impl=None,
    ) -> RunReport:
        """Dispatch `on_bar` for every intraday bar of the current session that is
        newer than the last one processed (per symbol) and known by `now`, in time
        order across symbols. Each bar is processed with the clock pinned to its close
        (ts + span), so `ctx.bars` cannot see later bars and fills are stamped at the
        bar's close. Afterwards the flatten rules run: the strategy's `flat_by` and
        the structural leveraged holding limit (`enforce_holding_limits`). The cursor
        is persisted as a `strategy.intraday_tick` audit row so the worker can call
        this every five minutes without re-dispatching bars.

        `strategy` is a key or a strategies row/view. Outside a session (weekend,
        holiday, pre-open) nothing is dispatched and the report says why."""
        strategy_obj, row = self._strategy_row(strategy, impl)
        wall = now or self.now()
        report = RunReport(strategy_key=row.key, portfolio_id=self.portfolio.id)
        tf = timeframe or self._cfg(strategy_obj, row, "intraday_timeframe", "5m")
        market = (
            self._cfg(strategy_obj, row, "market")
            or ((getattr(strategy_obj, "markets", None) or ["US"])[0])
        )
        sess = intraday.current_session(market, wall)
        if sess is None:
            report.notes.append(f"{market}: no session on {wall.date()}")
            return report
        if wall < sess.open:
            report.notes.append(f"{market}: session opens {sess.open.isoformat()}; nothing to do")
            return report
        upto = min(wall, sess.close)
        day = sess.day.isoformat()
        cursor = self._tick_cursor(row, day)

        with self._pinned(upto):
            ctx = self.build_context(row, now=upto)
            watch_fn = getattr(strategy_obj, "intraday_symbols", None)
            watch = list(symbols or (watch_fn(ctx) if watch_fn else strategy_obj.universe(ctx)))
            held = pf.positions_by_symbol(self.session, self.portfolio, row.id)
            for sym in held:
                if sym not in watch:
                    watch.append(sym)

        queue: list[tuple[datetime, str, Bar]] = []
        for sym in watch:
            inst = self.instrument(sym)
            if inst is None:
                continue
            mkt = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
            since = cursor.get(sym)
            stmt = select(Bar).where(
                Bar.instrument_id == inst.id,
                Bar.timeframe == tf,
                Bar.ts >= sess.open,
                Bar.ts < sess.close,
                Bar.ts <= upto,
            )
            if since is not None:
                stmt = stmt.where(Bar.ts > since)
            for b in self.session.execute(stmt.order_by(Bar.ts)).scalars():
                k = bar_known_at(b, mkt, tf)
                if k <= upto:
                    queue.append((k, sym, b))
        queue.sort(key=lambda q: (q[0], q[1]))

        last_ts: dict[str, datetime] = dict(cursor)
        for k, sym, bar in queue:
            with self._pinned(k):
                ctx = self.build_context(row, now=k)
                try:
                    signals = list(strategy_obj.on_bar(ctx, sym, bar) or [])
                except Exception as exc:  # one bad bar must not stop the session
                    log.exception("on_bar failed for %s %s", row.key, sym)
                    report.notes.append(f"{sym} {bar.ts.isoformat()}: {type(exc).__name__}: {exc}")
                    signals = []
                if signals:
                    self._merge(report, self.process(row, signals, now=k))
            last_ts[sym] = bar.ts
        report.notes.append(f"{len(queue)} {tf} bars dispatched up to {upto.isoformat()}")
        if queue:
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action="strategy.intraday_tick",
                object_type="strategy",
                object_id=str(row.id),
                after={
                    "last_bar_ts": {s: t.isoformat() for s, t in last_ts.items()},
                    "bars": len(queue),
                    "timeframe": tf,
                },
                context={
                    "strategy": row.key,
                    "portfolio_id": str(self.portfolio.id),
                    "session_date": day,
                },
            )

        # Flatten rules (engine-enforced even when the strategy forgot).
        flat_by = self._cfg(strategy_obj, row, "flat_by")
        if flat_by:
            deadline = intraday.flatten_deadline(sess, str(flat_by))
            if upto >= deadline:
                self._merge(report, self.flatten(row, now=upto, reason=f"flat_by {flat_by}"))
        self._merge(report, self.enforce_holding_limits(now=upto, strategy_row=row))
        if self.write_snapshot and (report.filled or report.partial):
            with self._pinned(upto):
                self._snapshot(row.key, upto, report)
        self.session.flush()
        return report

    def flatten(
        self,
        strategy,
        now: datetime | None = None,
        reason: str = "flat_by",
        symbols: list[str] | None = None,
    ) -> RunReport:
        """Close every open position of one strategy (or only `symbols`) at `now`
        through the normal signal -> decision -> order -> fill chain, with the clock
        pinned to `now`. The risk engine is not consulted (a close only reduces
        exposure; see `_process_one`) and every order gets an `order.flatten` audit
        row carrying the reason."""
        # By its stored row, so what a strategy holds can be closed even when its folder is gone.
        row = strategy
        if isinstance(strategy, str):
            row = self.session.execute(
                select(Strategy).where(Strategy.key == strategy)
            ).scalar_one_or_none() or ensure_strategy_row(
                self.session, type(load_strategy(strategy))
            )
        at = now or self.now()
        held = pf.positions_by_symbol(self.session, self.portfolio, row.id)
        targets = [s for s, q in held.items() if q > 0 and (symbols is None or s in symbols)]
        if not targets:
            return RunReport(strategy_key=row.key, portfolio_id=self.portfolio.id)
        # A buy deferred to the next open contradicts "be flat": cancel it first, so the
        # close is sized off the position alone (never position + pending buy) and
        # nothing re-enters at tomorrow's open.
        cancelled = self._cancel_pending_buys(row, targets, at, reason)
        signals = [
            SignalSpec(
                symbol=s,
                action="close",
                strength=1.0,
                horizon="hours",
                rationale=f"engine flatten: {reason}",
            )
            for s in sorted(targets)
        ]
        saved_snapshot, self.write_snapshot = self.write_snapshot, False
        self._structural_close = reason
        try:
            with self._pinned(at):
                rep = self.process(row, signals, now=at)
        finally:
            self._structural_close = None
            self.write_snapshot = saved_snapshot
        for oid in rep.order_ids:
            order = self.session.get(Order, oid)
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.flatten",
                object_type="order",
                object_id=str(oid),
                after={
                    "reason": reason,
                    "status": order.status if order else None,
                    "quantity": str(order.quantity) if order else None,
                },
                context={
                    "strategy": row.key,
                    "portfolio_id": str(self.portfolio.id),
                    "at": at.isoformat(),
                },
            )
        rep.notes.append(f"flatten ({reason}): {len(targets)} position(s) -> {rep.filled} filled")
        if cancelled:
            rep.cancelled += len(cancelled)
            rep.notes.append(f"flatten ({reason}): cancelled {len(cancelled)} pending buy order(s)")
        return rep

    def _cancel_pending_buys(
        self,
        row,
        symbols: list[str],
        at: datetime,
        reason: str,
        order_ids: set[uuid.UUID] | None = None,
        phase: str = "flatten",
    ) -> list[uuid.UUID]:
        """Cancel this strategy's deferred buys ('new', never submitted) through THIS
        broker for `symbols`: status 'cancelled', the decision keeps 'approved' with the
        reason appended (as for a broker cancel), one `order.cancelled` audit row each.
        Nothing is sent to the broker — the order never reached it. `order_ids` narrows
        the cancel to those orders (call_follower: only the buys whose call has ended,
        not another call's buy on the same symbol); `phase` labels who asked."""
        stmt = (
            select(Order, Decision, Instrument)
            .join(Decision, Decision.id == Order.decision_id)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == self.portfolio.id,
                Order.strategy_id == row.id,
                Order.side == "buy",
                Order.status == "new",
                Order.broker_order_id.is_(None),
                Instrument.symbol.in_(symbols),
            )
            .order_by(Order.placed_at)
        )
        broker = self._broker_name()
        if broker is not None:
            stmt = stmt.where(Order.broker == broker)
        if order_ids is not None:
            stmt = stmt.where(Order.id.in_(order_ids))
        out: list[uuid.UUID] = []
        for order, decision, inst in self.session.execute(stmt).all():
            order.status = "cancelled"
            order.updated_at = at
            why = f"cancelled by engine {phase} ({reason}) before submission"
            decision.reason = f"{decision.reason} | {why}"
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.cancelled",
                object_type="order",
                object_id=str(order.id),
                after={
                    "reason": f"{phase}: {reason}",
                    "symbol": inst.symbol,
                    "quantity": str(order.quantity),
                    "filled": "0",
                },
                context={
                    **self._order_context(order, decision),
                    "strategy": row.key,
                    "phase": phase,
                },
            )
            out.append(order.id)
        if out:
            self.session.flush()
        return out

    def enforce_holding_limits(
        self,
        now: datetime | None = None,
        strategy_row=None,
        close_buffer_minutes: int = intraday.DEFAULT_CLOSE_BUFFER_MINUTES,
    ) -> RunReport:
        """Structural guard for instruments with `constraints.max_holding_days` (3x
        ETFs: 1): close them regardless of what the strategy did once the session is
        within `close_buffer_minutes` of its close, or as soon as the market is open
        when a lot has already been held for `max_holding_days` sessions (a missed
        flatten yesterday). Manual (strategy-less) positions are the owner's and are
        only reported."""
        at = now or self.now()
        report = RunReport(
            strategy_key=strategy_row.key if strategy_row is not None else "*",
            portfolio_id=self.portfolio.id,
        )
        from sova.models import Strategy

        rows = pf.open_positions(self.session, self.portfolio)
        due: dict[Any, list[tuple[str, str]]] = {}
        for pos, inst in rows:
            if strategy_row is not None and pos.strategy_id != strategy_row.id:
                continue
            max_days = (inst.constraints or {}).get("max_holding_days")
            if max_days is None:
                continue
            market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
            if not mcal.is_open(market, at):
                continue  # nothing can be closed while the market is shut
            sess = intraday.current_session(market, at)
            why = None
            if sess is not None and at >= sess.close - timedelta(minutes=close_buffer_minutes):
                why = (
                    f"max_holding_days={max_days}: {inst.symbol} must be flat before the "
                    f"{market} close {sess.close.isoformat(timespec='minutes')}"
                )
            else:
                lots = pf.open_lots(self.session, self.portfolio, pos.strategy_id, inst)
                held = max(
                    (intraday.sessions_held(market, lot.opened_at, at) for lot in lots), default=0
                )
                if held >= int(max_days):
                    why = (
                        f"max_holding_days={max_days}: {inst.symbol} lot held {held} "
                        f"session(s); closing at the first open"
                    )
            if why is None:
                continue
            if pos.strategy_id is None:
                report.notes.append(f"manual position {inst.symbol}: {why} (owner's call)")
                continue
            due.setdefault(pos.strategy_id, []).append((inst.symbol, why))
        for sid, items in due.items():
            row = strategy_row if strategy_row is not None and strategy_row.id == sid else None
            row = row or self.session.get(Strategy, sid)
            if row is None:
                continue
            reason = "; ".join(w for _, w in items)
            self._merge(
                report,
                self.flatten(row, now=at, reason=reason, symbols=[s for s, _ in items]),
            )
        return report

    @staticmethod
    def _merge(into: RunReport, other: RunReport) -> None:
        for f in dataclasses.fields(RunReport):
            v = getattr(other, f.name)
            if isinstance(v, int) and not isinstance(v, bool):
                setattr(into, f.name, getattr(into, f.name) + v)
            elif isinstance(v, list):
                getattr(into, f.name).extend(v)
        for name in ("snapshot_id", "equity", "cash"):
            if getattr(other, name) is not None:
                setattr(into, name, getattr(other, name))

    def next_open_reference(
        self, order: Order, inst: Instrument, market: str, now: datetime
    ) -> tuple[Decimal, datetime] | None:
        """(open price, session open time) of the first session that OPENED after the
        order was placed, from the stored daily bar - or None while that bar is not
        stored yet. A deferred order used to fill at the latest stored close, which is
        the price from BEFORE the decision: the overnight gap the news caused was credited
        to (or charged against) the trade (ledger B16/B60; 62 % of followed calls differed
        by 0.5 % or more). The decision could only have been executed at the next open."""
        tz = intraday.market_tz(market)
        bars = self.session.execute(
            select(Bar)
            .where(
                Bar.instrument_id == inst.id,
                Bar.timeframe == "1d",
                Bar.ts >= order.placed_at - timedelta(days=3),
            )
            .order_by(Bar.ts)
            .limit(12)
        ).scalars()
        for bar in bars:
            # The session a daily bar belongs to is the LOCAL date of its own stamp (US
            # bars are stamped 00:00 ET, NSE bars 00:00 IST). Mapping by the bar's close
            # time went wrong on vendor placeholder bars: yfinance stores a flat,
            # zero-volume bar on some NSE holidays, whose 24 h fallback close lands on the
            # NEXT day - a real session - so the pre-holiday close was returned as that
            # session's open (review 2026-11-22: RELIANCE.NS, holiday 2026-05-28, 1.0 % off).
            window = intraday.session_for_day(market, bar.ts.astimezone(tz).date())
            if window is None:
                continue  # no session that day: a placeholder, not a tradable open
            if window.open < order.placed_at or window.close > now:
                continue  # opened before the order, or the session is not complete yet
            flat = bar.open == bar.high == bar.low == bar.close
            if flat and not (bar.volume or 0):
                continue  # placeholder on a session day: wait for a real bar
            if bar.open is None or Decimal(bar.open) <= 0:
                continue  # unusable open: try the next session rather than wait forever
            return Decimal(bar.open), window.open
        return None

    def _fit_buy_to_cash(
        self,
        order: Order,
        decision: Decision,
        inst: Instrument,
        open_px: Decimal,
        now: datetime,
        report: RunReport,
    ) -> bool:
        """A buy was sized against the price at decision time; it fills at the next open.
        If the gap makes it cost more than the cash above the owner's reserve, trim it to
        what fits (audited `order.trimmed`), or cancel it when nothing fits. The reserve
        is the owner's: a gap must not spend it. Returns False when the order was
        cancelled."""
        try:
            available = pf.cash(self.session, self.portfolio, now) - Decimal(
                self.portfolio.reserved_capital
            )
            px_base, _ = self._price_base(inst, open_px, now)
        except (pf.LedgerError, FxRateMissing):
            available, px_base = Decimal(0), None
        qty = Decimal(order.quantity)
        if px_base is None or px_base <= 0:
            fits = Decimal(0)
        else:
            worst = px_base * Decimal("1.002")  # slippage margin
            fee = self._estimate_fee(inst.asset_class, qty, open_px, inst.exchange or "")
            if qty * worst + fee <= available:
                return True
            step = Decimal("0.0001") if qty != qty.to_integral_value() else Decimal(1)
            fits = (max(available - fee, Decimal(0)) / worst).quantize(step, rounding=ROUND_DOWN)
        ctx = {**self._order_context(order, decision), "phase": "fill_pending"}
        if fits <= 0:
            order.status = "cancelled"
            order.updated_at = now
            why = f"next-open price {open_px} left no cash above the reserve"
            decision.reason = f"{decision.reason} | {why}"
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.cancelled",
                object_type="order",
                object_id=str(order.id),
                after={"reason": why, "symbol": inst.symbol, "quantity": str(qty), "filled": "0"},
                context=ctx,
            )
            report.cancelled += 1
            return False
        audit.record(
            self.session,
            actor_kind="system",
            actor_id=ACTOR,
            action="order.trimmed",
            object_type="order",
            object_id=str(order.id),
            before={"quantity": str(qty)},
            after={
                "quantity": str(fits),
                "reason": f"next-open price {open_px} vs cash above the reserve {available:.2f}",
            },
            context=ctx,
        )
        order.quantity = fits
        return True

    def fill_pending(
        self,
        strategy_key: str | None = None,
        markets: set[str] | None = None,
        next_open: bool = False,
    ) -> RunReport:
        """Submit orders left in status 'new' (deferred while the market was closed)
        that belong to THIS broker. An order whose market is still closed at `now`
        (weekday holiday, early close) is left 'new' — re-deferred, audited once —
        unless the broker queues closed-market orders itself."""
        now = self.now()
        report = RunReport(strategy_key=strategy_key or "*", portfolio_id=self.portfolio.id)
        stmt = (
            select(Order, Decision, Instrument)
            .join(Decision, Decision.id == Order.decision_id)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == self.portfolio.id,
                Order.broker == self.broker.name,
                Order.status == "new",
                Order.broker_order_id.is_(None),
            )
            .order_by(Order.placed_at)
        )
        rows = self.session.execute(stmt).all()
        if strategy_key:
            from sova.models import Strategy

            sid = self.session.execute(
                select(Strategy.id).where(Strategy.key == strategy_key)
            ).scalar_one_or_none()
            rows = [r for r in rows if r[0].strategy_id == sid]
        accepts_closed = bool(getattr(self.broker, "accepts_when_closed", False))
        submitted = 0
        for order, decision, inst in rows:
            market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
            if markets is not None and market not in markets:
                continue  # another fill slot owns this market; no deferral audit row here
            if (
                next_open
                and getattr(self.broker, "supports_reference_price", False)
                and market in NEXT_OPEN_MARKETS
            ):
                ref = self.next_open_reference(order, inst, market, now)
                if ref is None:
                    report.pending += 1  # that session's daily bar is not stored yet
                    continue
                if order.side == "buy" and not self._fit_buy_to_cash(
                    order, decision, inst, ref[0], now, report
                ):
                    continue  # cancelled: the gap left no cash above the reserve
                report.order_ids.append(order.id)
                submitted += 1
                self._submit(order, decision, inst, now, report, defer=False, reference=ref)
                continue
            if not accepts_closed and not mcal.is_open(market, now):
                self._redefer(order, decision, market, now, report)
                continue
            report.order_ids.append(order.id)
            submitted += 1
            self._submit(order, decision, inst, now, report, defer=False)
        if submitted and self.write_snapshot:
            self._snapshot(report.strategy_key, now, report)
        self.session.flush()
        return report

    def expire_stale_orders(self, max_age: timedelta) -> RunReport:
        """Cancel orders still 'new' (deferred, never submitted) through THIS broker that
        were placed more than `max_age` ago: the decision behind them is stale, and
        filling it at today's price would trade on old information (ledger B18; the
        2026-11 India orders waited 16 days for a fill slot that never came). Status
        'cancelled', the decision keeps 'approved' with the reason appended, one
        `order.cancelled` audit row each. The strategy re-emits at its next tick if it
        still wants the position. BUYS only: a deferred sell is an exit or a flatten the
        strategy may never re-emit (a retired strategy has no next tick), and leaving a
        position open is the worse failure - a stale exit still fills."""
        now = self.now()
        report = RunReport(strategy_key="*", portfolio_id=self.portfolio.id)
        stmt = (
            select(Order, Decision, Instrument)
            .join(Decision, Decision.id == Order.decision_id)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == self.portfolio.id,
                Order.broker == self.broker.name,
                Order.status == "new",
                Order.broker_order_id.is_(None),
                Order.side == "buy",
                Order.placed_at < now - max_age,
            )
            .order_by(Order.placed_at)
        )
        for order, decision, inst in self.session.execute(stmt).all():
            age_days = (now - order.placed_at).total_seconds() / 86400
            why = (
                f"expired unsubmitted after {age_days:.1f} days "
                f"(max {max_age.total_seconds() / 86400:.1f})"
            )
            order.status = "cancelled"
            order.updated_at = now
            decision.reason = f"{decision.reason} | {why}"
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.cancelled",
                object_type="order",
                object_id=str(order.id),
                after={
                    "reason": why,
                    "symbol": inst.symbol,
                    "quantity": str(order.quantity),
                    "filled": "0",
                },
                context={**self._order_context(order, decision), "phase": "expire_stale"},
            )
            report.cancelled += 1
            report.notes.append(f"{inst.symbol}: {why}")
        self.session.flush()
        return report

    def reconcile_submitted(self, now: datetime | None = None) -> RunReport:
        """Poll the broker for this portfolio's in-flight orders (status 'submitted' or
        'partially_filled' with a broker id, placed through THIS broker) and book
        whatever has filled since the last look. Idempotent: only the quantity above
        what `fills` already records is booked; a second poll with the same broker
        state changes nothing. Terminal broker states close the order (filled ->
        decision executed; cancelled/expired/rejected -> decision stays approved with
        the broker's reason recorded). Brokers without `get_order` (the sim fills
        synchronously) make this a no-op."""
        now = now or self.now()
        report = RunReport(strategy_key="*", portfolio_id=self.portfolio.id)
        get_order = getattr(self.broker, "get_order", None)
        if get_order is None:
            return report
        rows = self.session.execute(
            select(Order, Decision, Instrument)
            .join(Decision, Decision.id == Order.decision_id)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == self.portfolio.id,
                Order.broker == self.broker.name,
                Order.status.in_(IN_FLIGHT_STATUSES),
                Order.broker_order_id.is_not(None),
            )
            .order_by(Order.placed_at)
        ).all()
        changed = False
        for order, decision, inst in rows:
            report.reconciled += 1
            report.order_ids.append(order.id)
            try:
                result = get_order(order.broker_order_id)
            except LiveTradingLockedError:
                raise
            except Exception as exc:  # broker unreachable: leave the order in flight
                log.warning(
                    "reconcile: %s failed for order %s: %s", self.broker.name, order.id, exc
                )
                report.notes.append(f"{order.id}: {type(exc).__name__}: {exc}"[:200])
                continue
            changed |= self._reconcile_one(order, decision, inst, result, now, report)
        if changed and self.write_snapshot:
            self._snapshot("*", now, report)
        self.session.flush()
        return report

    # ------------------------------------------------------------------ internals
    def _snapshot(self, strategy_key: str, now: datetime, report: RunReport) -> None:
        snap = pf.snapshot(self.session, self.portfolio, now, price_fn=self.mark)
        report.snapshot_id = snap.id
        report.equity, report.cash = snap.equity, snap.cash
        audit.record(
            self.session,
            actor_kind="system",
            actor_id=ACTOR,
            action="portfolio.snapshot",
            object_type="portfolio_snapshot",
            object_id=str(snap.id),
            after={"equity": str(snap.equity), "cash": str(snap.cash)},
            context={"strategy": strategy_key},
        )

    def _order_context(self, order: Order, decision: Decision) -> dict[str, Any]:
        return {
            "portfolio_id": str(self.portfolio.id),
            "order_id": str(order.id),
            "decision_id": str(decision.id),
        }

    def _process_one(
        self, strategy_row, spec: SignalSpec, now: datetime, bucket: Decimal, report: RunReport
    ) -> None:
        spec.validate()
        session = self.session
        asset_class = strategy_row.config.get("asset_class", "equity")
        inst = self.instrument(spec.symbol, create=True, asset_class=asset_class)
        ctx_common = {"strategy": strategy_row.key, "portfolio_id": str(self.portfolio.id)}

        # 1. Signal row
        signal = Signal(
            strategy_id=strategy_row.id,
            prediction_id=spec.prediction_id,
            instrument_id=inst.id,
            action=spec.action,
            strength=Decimal(str(round(float(spec.strength), 2))),
            horizon=spec.horizon,
            rationale=spec.rationale,
            expires_at=spec.expires_at,
        )
        session.add(signal)
        session.flush()
        report.signals += 1
        report.signal_ids.append(signal.id)
        audit.record(
            session,
            actor_kind="system",
            actor_id=ACTOR,
            action="signal.created",
            object_type="signal",
            object_id=str(signal.id),
            after={"symbol": spec.symbol, "action": spec.action, "strength": float(spec.strength)},
            context=ctx_common,
        )
        if spec.action == "hold":
            report.holds += 1
            return

        # 2. Sizing at the latest known close, capped by bucket headroom and cash above reserve.
        # Bucket, cash and reserve are in the portfolio's base currency, so the sizing price
        # is the instrument's close converted to base (fails closed without an FX bar);
        # the broker proposal keeps the instrument-currency price/notional.
        price_ccy = self.mark(spec.symbol, now)
        price, fx_note = self._price_base(inst, price_ccy, now)
        # Granted (position + pending buys through this broker) drives buy sizing so a
        # strategy never re-asks for what it was given while the market was closed;
        # closes are sized off min(actual, granted) so a pending buy can never inflate
        # a sell past what is held (the broker would take the oversized order before
        # the ledger raised) and a pending sell is not sold twice.
        actual = pf.positions_by_symbol(session, self.portfolio, strategy_row.id).get(
            spec.symbol, Decimal(0)
        )
        held = pf.committed_positions_by_symbol(
            session, self.portfolio, strategy_row.id, broker=self._broker_name()
        ).get(spec.symbol, Decimal(0))
        sellable = max(min(actual, held), Decimal(0))
        try:
            cash_available = pf.cash(session, self.portfolio, now) - Decimal(
                self.portfolio.reserved_capital
            )
        except (pf.LedgerError, FxRateMissing) as exc:  # fail closed: no FX / bad ledger
            cash_available = Decimal(0)
            fx_note = fx_note or f"cash unknown: {exc}"
        sizing = self._size(
            spec,
            strategy_row,
            bucket,
            price,
            held,
            cash_available,
            now,
            asset_class=inst.asset_class or asset_class,
            sellable=sellable,
            exchange=inst.exchange or "",
        )
        if fx_note:  # a failed fx_rate check makes sizing.ok False on its own
            sizing.checks.append(_check("fx_rate", price is not None, fx_note))
        if sizing.noop:
            report.noops += 1
            audit.record(
                session,
                actor_kind="system",
                actor_id=ACTOR,
                action="signal.noop",
                object_type="signal",
                object_id=str(signal.id),
                context={**ctx_common, "reason": sizing.note},
            )
            return

        # 3./4. ProposedTrade -> RiskEngine -> Decision (approved or rejected, never dropped)
        risk_results: list[dict[str, Any]] = []
        approved = sizing.ok
        if approved and self._structural_close and sizing.side == "sell":
            # Engine-initiated close (flat_by / leveraged holding limit): it can only
            # reduce exposure, so it is recorded but not put to the risk engine — a
            # 'paused'/'backtest' status must not leave a 3x ETF held overnight.
            risk_results = [
                _check(
                    "structural_close",
                    True,
                    f"risk engine not consulted: engine-initiated close ({self._structural_close})",
                )
            ]
        elif approved and self.risk is not None:
            proposal = make_proposal(
                portfolio_id=self.portfolio.id,
                symbol=spec.symbol,
                side=sizing.side,
                notional=sizing.quantity * price_ccy,  # instrument currency (risk converts)
                mode="paper",
                strategy_id=strategy_row.id,
                instrument_id=inst.id,
                quantity=sizing.quantity,
                price=price_ccy,
                prediction_id=spec.prediction_id,  # exact theme link for news_theme_exposure
            )
            # enforce=True applies the deterministic side effects (pause a strategy that
            # breached its loss limit, latch the daily breaker) — real proposals only.
            if "enforce" in inspect.signature(self.risk.approves).parameters:
                ok, results = self.risk.approves(proposal, enforce=True)
            else:  # test doubles / older engines without side-effect enforcement
                ok, results = self.risk.approves(proposal)
            risk_results = [r.as_json() for r in results]
            approved = bool(ok)
        checks = [*sizing.checks, *risk_results]
        failed = [c["check"] for c in checks if not c["passed"]]
        decision = Decision(
            portfolio_id=self.portfolio.id,
            signal_id=signal.id,
            instrument_id=inst.id,
            decided_by_kind="system",
            decided_by_id=ACTOR,
            action=spec.action,
            quantity=sizing.quantity if sizing.quantity > 0 else None,
            notional=sizing.notional if sizing.notional > 0 else None,
            reason=f"{spec.rationale} | sizing: {sizing.note}"
            + (f" | rejected by: {', '.join(failed)}" if failed else ""),
            risk_checks=checks,
            status="approved" if approved else "rejected",
            resolved_at=now,
        )
        session.add(decision)
        session.flush()
        report.decision_ids.append(decision.id)
        audit.record(
            session,
            actor_kind="risk_engine" if not approved and risk_results else "system",
            actor_id=ACTOR,
            action=f"decision.{decision.status}",
            object_type="decision",
            object_id=str(decision.id),
            after={
                "symbol": spec.symbol,
                "side": sizing.side,
                "quantity": str(sizing.quantity),
                "notional": str(sizing.notional),
                "failed_checks": failed,
            },
            context=ctx_common,
        )
        if not approved:
            report.rejected += 1
            return
        report.approved += 1

        # 5. Order -> broker -> fills -> lots/positions
        order = Order(
            decision_id=decision.id,
            portfolio_id=self.portfolio.id,
            strategy_id=strategy_row.id,
            instrument_id=inst.id,
            side=sizing.side,
            order_type="market",
            quantity=sizing.quantity,
            mode="paper",
            broker=self.broker.name,
            status="new",
            placed_at=now,
        )
        session.add(order)
        session.flush()
        report.order_ids.append(order.id)
        audit.record(
            session,
            actor_kind="system",
            actor_id=ACTOR,
            action="order.placed",
            object_type="order",
            object_id=str(order.id),
            after={"side": order.side, "quantity": str(order.quantity), "broker": order.broker},
            context=ctx_common,
        )
        self._submit(order, decision, inst, now, report, defer=self.defer_when_closed)

    def _redefer(
        self, order: Order, decision: Decision, market: str, now: datetime, report: RunReport
    ) -> None:
        """The market is still closed at fill time: keep the order 'new' and say so once
        (a second look on the same closed day adds no audit row)."""
        report.pending += 1
        already = self.session.execute(
            select(AuditLog.id)
            .where(
                AuditLog.object_id == str(order.id),
                AuditLog.action == "order.deferred",
                AuditLog.context["phase"].astext == "fill_pending",
            )
            .limit(1)
        ).scalar_one_or_none()
        if already is not None:
            return
        audit.record(
            self.session,
            actor_kind="system",
            actor_id=ACTOR,
            action="order.deferred",
            object_type="order",
            object_id=str(order.id),
            after={
                "market": market,
                "reason": f"{market} closed at fill time ({now.isoformat(timespec='minutes')}); "
                "kept pending for the next open",
            },
            context={**self._order_context(order, decision), "phase": "fill_pending"},
        )

    def _submit(
        self,
        order: Order,
        decision: Decision,
        inst: Instrument,
        now: datetime,
        report: RunReport,
        defer: bool,
        reference: tuple[Decimal, datetime] | None = None,
    ) -> None:
        session = self.session
        ctx_common = self._order_context(order, decision)
        market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
        if defer and not mcal.is_open(market, now):
            report.pending += 1
            audit.record(
                session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.deferred",
                object_type="order",
                object_id=str(order.id),
                after={"market": market, "reason": "market closed; submit at next open"},
                context=ctx_common,
            )
            return

        request = OrderRequest(
            symbol=inst.symbol,
            side=order.side,
            quantity=Decimal(order.quantity),
            mode="paper",
            reference_price=reference[0] if reference else None,
            reference_at=reference[1] if reference else None,
        )
        try:
            result = self.broker.submit_order(request)
        except LiveTradingLockedError:
            raise
        except Exception as exc:  # broker auth/network/5xx: record, never dangle
            log.warning("broker %s failed for order %s: %s", self.broker.name, order.id, exc)
            result = OrderResult(status="rejected", reason=f"{type(exc).__name__}: {exc}"[:300])
        order.broker = self.broker.name  # the broker that actually took it
        order.broker_order_id = result.broker_order_id
        total = Decimal(0)
        if result.fills:
            total = self._apply_fills(
                order,
                decision,
                inst,
                result.fills,
                now,
                report,
                ctx_common,
                keep_fill_time=reference is not None,
            )
        self._settle(order, decision, total, result, now, report, ctx_common, phase="submit")

    def _apply_fills(
        self,
        order: Order,
        decision: Decision,
        inst: Instrument,
        fills: list[FillResult],
        now: datetime,
        report: RunReport,
        ctx_common: dict[str, Any],
        already_recorded: Decimal = Decimal(0),
        keep_fill_time: bool = False,
    ) -> Decimal:
        """Book broker fills as Fill rows, FIFO lots and the position. Returns the
        order's total filled quantity (previously recorded + these fills). Shared by
        synchronous submission and asynchronous reconciliation."""
        session = self.session
        total = Decimal(already_recorded)
        for f in fills:
            fill = Fill(
                order_id=order.id,
                quantity=f.quantity,
                price=f.price,
                fee=f.fee,
                # a next-open fill is stamped at that open, under any clock
                filled_at=f.filled_at if (keep_fill_time or not self._sim_clock) else now,
            )
            session.add(fill)
            session.flush()
            total += Decimal(f.quantity)
            report.fill_ids.append(fill.id)
            if order.side == "buy":
                lot = pf.open_lot(
                    session, self.portfolio, order.strategy_id, inst, fill, fill.filled_at
                )
                audit.record(
                    session,
                    actor_kind="system",
                    actor_id=ACTOR,
                    action="lot.opened",
                    object_type="lot",
                    object_id=str(lot.id),
                    after={"quantity": str(lot.quantity), "cost": str(lot.cost_basis_per_unit)},
                    context=ctx_common,
                )
            else:
                realized, lots = pf.close_lots_fifo(
                    session, self.portfolio, order.strategy_id, inst, fill, fill.filled_at
                )
                audit.record(
                    session,
                    actor_kind="system",
                    actor_id=ACTOR,
                    action="lot.closed",
                    object_type="fill",
                    object_id=str(fill.id),
                    after={"realized_pnl": str(realized), "lots": [str(lot.id) for lot in lots]},
                    context=ctx_common,
                )
            pf.apply_fill_to_position(
                session,
                self.portfolio.id,
                order.strategy_id,
                inst.id,
                order.side,
                f.quantity,
                f.price,
                fill.filled_at,
            )
            audit.record(
                session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.filled",
                object_type="fill",
                object_id=str(fill.id),
                after={
                    "quantity": str(f.quantity),
                    "price": str(f.price),
                    "fee": str(f.fee),
                    "order_filled": str(total),
                    "order_quantity": str(order.quantity),
                },
                context=ctx_common,
            )
        return total

    def _settle(
        self,
        order: Order,
        decision: Decision,
        total: Decimal,
        result: OrderResult,
        now: datetime,
        report: RunReport,
        ctx_common: dict[str, Any],
        phase: str,
    ) -> None:
        """Set order/decision status from what has been booked (`total`) and what the
        broker says. The decision is 'executed' only once the order is fully filled;
        a partial fill leaves it 'approved'; a broker cancel/reject leaves it
        'approved' with the reason appended."""
        qty = Decimal(order.quantity)
        before = order.status
        if total >= qty or result.status == "filled":
            order.status = "filled"
            decision.status = "executed"
            report.filled += 1
            if total < qty:
                report.notes.append(
                    f"order {order.id}: broker reports filled but only {total} of {qty} booked"
                )
        elif result.status in ("cancelled", "rejected"):
            order.status = "cancelled" if total > 0 else result.status
            why = result.reason or result.status
            decision.reason = (
                f"{decision.reason} | broker {order.broker}: {order.status} ({why}); "
                f"filled {total} of {qty}"
            )
            if phase == "submit":
                report.unfilled += 1
            else:
                report.cancelled += 1
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action=f"order.{order.status}",
                object_type="order",
                object_id=str(order.id),
                after={"reason": why, "filled": str(total), "quantity": str(qty)},
                context=ctx_common,
            )
        elif total > 0:
            order.status = "partially_filled"
            report.partial += 1
        else:
            order.status = result.status if result.status in ORDER_STATUSES else "rejected"
            report.unfilled += 1
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action=f"order.{order.status}",
                object_type="order",
                object_id=str(order.id),
                after={"reason": result.reason, "broker_order_id": order.broker_order_id},
                context=ctx_common,
            )
        order.updated_at = now
        if phase == "reconcile" and order.status != before:
            audit.record(
                self.session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.reconciled",
                object_type="order",
                object_id=str(order.id),
                before={"status": before},
                after={
                    "status": order.status,
                    "broker_status": result.reason or result.status,
                    "filled": str(total),
                    "quantity": str(qty),
                    "decision_status": decision.status,
                },
                context=ctx_common,
            )

    def _reconcile_one(
        self,
        order: Order,
        decision: Decision,
        inst: Instrument,
        result: OrderResult,
        now: datetime,
        report: RunReport,
    ) -> bool:
        """Diff the broker's cumulative fill against the ledger and book the increment.
        Returns True when anything changed."""
        session = self.session
        ctx_common = self._order_context(order, decision)
        recorded = session.execute(
            select(Fill.quantity, Fill.price, Fill.fee).where(Fill.order_id == order.id)
        ).all()
        rec_qty = sum((Decimal(q) for q, _, _ in recorded), Decimal(0))
        rec_cost = sum((Decimal(q) * Decimal(p) for q, p, _ in recorded), Decimal(0))
        rec_fee = sum((Decimal(f) for _, _, f in recorded), Decimal(0))
        brk_qty = sum((Decimal(f.quantity) for f in result.fills), Decimal(0))
        brk_cost = sum((Decimal(f.quantity) * Decimal(f.price) for f in result.fills), Decimal(0))
        brk_fee = sum((Decimal(f.fee) for f in result.fills), Decimal(0))
        before = order.status
        total = rec_qty
        new_qty = brk_qty - rec_qty
        if new_qty > 0:
            # The broker reports cumulative quantity at the cumulative average price;
            # back out the increment so the ledger's average matches the broker's.
            inc_cost = brk_cost - rec_cost
            inc_price = (
                (inc_cost / new_qty).quantize(_PRICE_Q)
                if inc_cost > 0
                else Decimal(result.fills[-1].price)
            )
            increment = FillResult(
                quantity=new_qty,
                price=inc_price,
                fee=max(brk_fee - rec_fee, Decimal(0)),
                filled_at=result.fills[-1].filled_at,
            )
            total = self._apply_fills(
                order, decision, inst, [increment], now, report, ctx_common, rec_qty
            )
        elif new_qty < 0:
            # Fills are append-only; never unwind. Record the discrepancy and leave the
            # order in flight for a human to look at.
            note = (
                f"order {order.id}: broker reports {brk_qty} filled, ledger has {rec_qty}; "
                "ledger left untouched"
            )
            log.error("reconcile: %s", note)
            report.notes.append(note)
            audit.record(
                session,
                actor_kind="system",
                actor_id=ACTOR,
                action="order.reconcile_mismatch",
                object_type="order",
                object_id=str(order.id),
                after={"broker_filled": str(brk_qty), "recorded": str(rec_qty)},
                context=ctx_common,
            )
            return True
        self._settle(order, decision, total, result, now, report, ctx_common, phase="reconcile")
        return new_qty > 0 or order.status != before
