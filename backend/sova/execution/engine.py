"""Execution engine: signal -> Signal row -> sizing -> ProposedTrade -> RiskEngine ->
Decision -> Order -> broker -> Fill -> lots/positions -> snapshot, with an audit
entry per hop. Rejected proposals are recorded as `rejected` decisions, never
dropped. Paper only: orders are written with mode='paper' and the DB CHECK plus
`assert_paper_mode` in every broker refuse anything else (ADR-0005).

Market hours: strategies tick after the close, so with `defer_when_closed` an
approved order is left in status 'new' (pending) while the instrument's market is
closed and `fill_pending()` submits it at the next open — the same
next-session-open semantics the backtest uses. Brokers that queue after-hours
orders themselves (Alpaca paper) are submitted immediately.
"""

from __future__ import annotations

import dataclasses
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.execution import portfolio as pf
from sova.execution.registry import ensure_strategy_row, load_strategy
from sova.execution.strategy import SignalSpec, StrategyContext
from sova.ingestion.marketdata.service import resolve_instrument
from sova.knowledge import calendar as mcal
from sova.models import Bar, Decision, Fill, Instrument, Order, Portfolio, Prediction, Signal
from sova.models.trading import ORDER_STATUSES
from sova.providers.base import (
    BrokerAdapter,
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
_TIMEFRAME_SPAN = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "1wk": timedelta(days=7),
}


@dataclass
class RunReport:
    strategy_key: str
    portfolio_id: uuid.UUID
    signals: int = 0
    approved: int = 0
    rejected: int = 0
    filled: int = 0
    unfilled: int = 0  # broker rejected / resting
    pending: int = 0  # deferred to the next session open
    holds: int = 0
    noops: int = 0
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


def sim_broker_from_bars(
    session: Session, now: datetime | None = None, allow_closed: bool = False, **kwargs: Any
):
    """Strict SimulatedPaperBroker priced from the latest stored 1d close at or before
    the evaluation time. `allow_closed` is an explicit owner choice (smoke runs)."""
    from sova.providers.broker.sim import SimulatedPaperBroker

    def price_fn(symbol: str, at: datetime | None = None) -> Decimal | None:
        inst = resolve_instrument(session, symbol, create=False)
        px = pf.latest_close(session, inst, at or now) if inst is not None else None
        return Decimal(px) if px is not None else None

    return SimulatedPaperBroker(
        price_fn=price_fn,
        allow_closed=allow_closed,
        now_fn=(lambda: now) if now is not None else None,
        **kwargs,
    )


def bar_known_at(bar: Bar, market: str, timeframe: str) -> datetime:
    """When a bar's close became public: session close for 1d bars (vendors stamp
    them at session start), ts + span for intraday bars."""
    if timeframe == "1d":
        return mcal.bar_close_time(market, bar.ts)
    span = _TIMEFRAME_SPAN.get(timeframe)
    return bar.ts + span if span else bar.ts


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
    ):
        self.session = session
        self.broker = broker
        self.risk = risk_engine
        if allocator is not None:
            self.allocator = allocator
        else:
            self.allocator = default_allocator(session) if use_allocator else None
        self._now_fn = now_fn
        # A supplied clock means "simulated time": fills are stamped with it, not with
        # the broker's wall clock.
        self._sim_clock = now_fn is not None
        self.portfolio = portfolio or pf.ensure_default_portfolio(session)
        self._mark_fn = mark_fn
        self.write_snapshot = write_snapshot
        self.llm = llm
        self.defer_when_closed = defer_when_closed
        self._instruments: dict[str, Instrument | None] = {}

    # ------------------------------------------------------------------ helpers
    def now(self) -> datetime:
        return self._now_fn() if self._now_fn else datetime.now(UTC)

    def instrument(self, symbol: str, create: bool = False, asset_class: str = "equity"):
        inst = self._instruments.get(symbol)
        if inst is None:
            inst = resolve_instrument(self.session, symbol, create=create, asset_class=asset_class)
            self._instruments[symbol] = inst
        return inst

    def mark(self, symbol: str, now: datetime | None = None) -> Decimal | None:
        if self._mark_fn is not None:
            try:
                px = self._mark_fn(symbol)
            except Exception:
                px = None
            if px is not None:
                return Decimal(px)
        inst = self.instrument(symbol)
        if inst is None:
            return None
        px = pf.latest_close(self.session, inst, now or self.now())
        return Decimal(px) if px is not None else None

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

        def bars(symbol: str, n: int, timeframe: str = "1d") -> list[Bar]:
            return self._known_bars(symbol, n, timeframe, now)

        def positions() -> dict[str, Decimal]:
            return pf.committed_positions_by_symbol(session, portfolio, strategy_row.id)

        def predictions(
            symbol: str | None = None,
            entity_id: Any = None,
            min_confidence: float | None = None,
            limit: int = 50,
        ) -> list[Prediction]:
            stmt = select(Prediction).where(
                Prediction.status == "open", Prediction.registered_at <= now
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
                session.execute(stmt.order_by(Prediction.registered_at.desc()).limit(limit))
                .scalars()
                .all()
            )

        def is_open(market: str) -> bool:
            return mcal.is_open(market, now)

        return StrategyContext(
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
    def _size(
        self,
        spec: SignalSpec,
        strategy_row,
        bucket: Decimal,
        price: Decimal | None,
        held: Decimal,
        cash_available: Decimal,
        now: datetime,
    ) -> _Sizing:
        checks: list[dict[str, Any]] = []
        if price is None or price <= 0:
            checks.append(_check("price_available", False, f"no known close for {spec.symbol}"))
            return _Sizing(None, Decimal(0), Decimal(0), checks, "no price")
        checks.append(_check("price_available", True, f"latest known close {price}"))
        cfg = strategy_row.config
        fractional = bool(cfg.get("fractional_units", False))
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
            self.session, self.portfolio, strategy_row.id
        ).items():
            px = self.mark(sym, now)
            if px is not None:
                exposure += signed * px
        exposure = max(exposure, Decimal(0))
        headroom = max(bucket - exposure, Decimal(0))
        held_notional = held * price
        # buys are sized off the pre-fill mark; keep a slippage buffer so the fill cannot
        # push cash below the owner's reserve
        buffer_bps = Decimal(str(cfg.get("slippage_buffer_bps", 10)))
        cash_cap = cash_available / (1 + buffer_bps / Decimal(10000))

        def units(notional: Decimal) -> Decimal:
            if notional <= 0:
                return Decimal(0)
            q = notional / price
            if fractional:
                return q.quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
            return Decimal(int(q))

        if spec.action == "buy":
            target = bucket * size_pct / 100
            notional = min(target, headroom, cash_cap)
            qty = units(notional)
            checks.append(
                _check(
                    "strategy_bucket_headroom",
                    headroom > 0,
                    f"bucket {bucket} exposure {exposure} headroom {headroom} target {target:.2f}",
                )
            )
            checks.append(
                _check("cash_available", cash_available > 0, f"cash above reserve {cash_available}")
            )
            checks.append(
                _check("sizing", qty > 0, f"{qty} units at {price} (notional {qty * price:.2f})")
            )
            return _Sizing("buy", qty, pf._money(qty * price), checks, f"buy {size_pct}% of bucket")

        if spec.action in ("sell", "close"):
            checks.append(_check("position_available", held > 0, f"held {held}"))
            if held <= 0:
                return _Sizing(None, Decimal(0), Decimal(0), checks, "nothing to sell")
            if spec.action == "close" or spec.size_pct_of_bucket is None:
                qty = held
            else:
                qty = min(units(bucket * size_pct / 100), held)
            checks.append(_check("sizing", qty > 0, f"{qty} units at {price}"))
            return _Sizing("sell", qty, pf._money(qty * price), checks, spec.action)

        # rebalance: move this symbol's notional to size_pct of the bucket
        target = bucket * size_pct / 100
        delta = target - held_notional
        if delta > 0:
            notional = min(delta, headroom, cash_cap)
            qty = units(notional)
            side = "buy"
        else:
            qty = min(units(-delta), held)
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

    def process(self, strategy_row, signals: list[SignalSpec]) -> RunReport:
        now = self.now()
        report = RunReport(strategy_key=strategy_row.key, portfolio_id=self.portfolio.id)
        val = pf.valuation(self.session, self.portfolio, now, price_fn=self.mark)
        bucket, source = self.bucket_notional(strategy_row, now, val.equity)
        report.equity, report.cash, report.bucket, report.bucket_source = (
            val.equity,
            val.cash,
            bucket,
            source,
        )
        for spec in signals:
            self._process_one(strategy_row, spec, now, bucket, report)
        if self.write_snapshot:
            self._snapshot(strategy_row.key, now, report)
        self.session.flush()
        return report

    def fill_pending(self, strategy_key: str | None = None) -> RunReport:
        """Submit orders left in status 'new' (deferred while the market was closed)."""
        now = self.now()
        report = RunReport(strategy_key=strategy_key or "*", portfolio_id=self.portfolio.id)
        stmt = (
            select(Order, Decision, Instrument)
            .join(Decision, Decision.id == Order.decision_id)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == self.portfolio.id,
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
        for order, decision, inst in rows:
            report.order_ids.append(order.id)
            self._submit(order, decision, inst, now, report, defer=False)
        if rows and self.write_snapshot:
            self._snapshot(report.strategy_key, now, report)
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

        # 2. Sizing at the latest known close, capped by bucket headroom and cash above reserve
        price = self.mark(spec.symbol, now)
        held = pf.committed_positions_by_symbol(session, self.portfolio, strategy_row.id).get(
            spec.symbol, Decimal(0)
        )
        cash_available = pf.cash(session, self.portfolio) - Decimal(self.portfolio.reserved_capital)
        sizing = self._size(spec, strategy_row, bucket, price, held, cash_available, now)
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
        if approved and self.risk is not None:
            proposal = make_proposal(
                portfolio_id=self.portfolio.id,
                symbol=spec.symbol,
                side=sizing.side,
                notional=sizing.notional,
                mode="paper",
                strategy_id=strategy_row.id,
                instrument_id=inst.id,
                quantity=sizing.quantity,
                price=price,
            )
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

    def _submit(
        self,
        order: Order,
        decision: Decision,
        inst: Instrument,
        now: datetime,
        report: RunReport,
        defer: bool,
    ) -> None:
        session = self.session
        ctx_common = {
            "portfolio_id": str(self.portfolio.id),
            "order_id": str(order.id),
            "decision_id": str(decision.id),
        }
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
            symbol=inst.symbol, side=order.side, quantity=Decimal(order.quantity), mode="paper"
        )
        try:
            result = self.broker.submit_order(request)
        except LiveTradingLockedError:
            raise
        except Exception as exc:  # broker auth/network/5xx: record, never dangle
            log.warning("broker %s failed for order %s: %s", self.broker.name, order.id, exc)
            result = OrderResult(status="rejected", reason=f"{type(exc).__name__}: {exc}"[:300])
        order.broker_order_id = result.broker_order_id
        order.status = result.status if result.status in ORDER_STATUSES else "rejected"
        order.updated_at = now
        if not result.fills:
            report.unfilled += 1
            audit.record(
                session,
                actor_kind="system",
                actor_id=ACTOR,
                action=f"order.{order.status}",
                object_type="order",
                object_id=str(order.id),
                after={"reason": result.reason},
                context=ctx_common,
            )
            return

        filled_qty = Decimal(0)
        for f in result.fills:
            fill = Fill(
                order_id=order.id,
                quantity=f.quantity,
                price=f.price,
                fee=f.fee,
                filled_at=now if self._sim_clock else f.filled_at,
            )
            session.add(fill)
            session.flush()
            filled_qty += Decimal(f.quantity)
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
                after={"quantity": str(f.quantity), "price": str(f.price), "fee": str(f.fee)},
                context=ctx_common,
            )
        order.status = "filled" if filled_qty >= Decimal(order.quantity) else "partially_filled"
        decision.status = "executed"
        report.filled += 1
