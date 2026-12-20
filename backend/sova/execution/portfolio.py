"""Portfolio bookkeeping - THE ledger: default paper portfolio, cash/equity/exposure
from fills + positions + latest bars, per-strategy P&L, today's mark-to-market P&L,
snapshots, FIFO tax lots.

Everything is derived from the append-only `fills` table plus `positions`/`lots`, so
the numbers here can always be recomputed from the audit chain. This module is the
single source of truth for money: `sova.risk.allocation` and `sova.risk.engine`
delegate to it (they never carry their own cash/equity/exposure formulas).

Currency. Instruments are quoted in their own currency (NSE stocks in INR, crypto
in USD ...); the portfolio reports in `portfolio.base_currency`. Every helper that
returns money converts with `sova.execution.fx.FxCache` - the latest FX bar as of
`now` - and FAILS CLOSED with `FxRateMissing` when a rate is missing. `now` selects
the bars (marks and FX); it never filters fills or positions, which always describe
the current state, so cash and positions reconcile by construction.

Fees. Cash is fill-exact: a buy costs `qty x price + fee`, a sell yields
`qty x price - fee`. Lot cost basis is the fill price (no fee), so buy fees are a
sunk cost tracked separately in `StrategyPnl.buy_fees`; `StrategyPnl.total` is the
strategy's exact contribution to equity.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from sova.execution.fx import FxCache, FxRateMissing
from sova.models import (
    Bar,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    PortfolioSnapshot,
    Position,
    Strategy,
    User,
)
from sova.services import audit

__all__ = [
    "DailyPnl",
    "FxCache",
    "FxRateMissing",
    "LedgerError",
    "LedgerInconsistent",
    "MissingPriceError",
    "PositionMark",
    "StrategyPnl",
    "Valuation",
    "apply_fill_to_position",
    "cash",
    "cash_flows_by_currency",
    "close_lots_fifo",
    "committed_positions_by_symbol",
    "daily_pnl",
    "daily_pnl_by_strategy",
    "ensure_default_portfolio",
    "ensure_owner",
    "get_position",
    "latest_close",
    "latest_closes",
    "mark_positions",
    "open_lot",
    "open_lots",
    "open_positions",
    "pending_orders_by_symbol",
    "positions_by_symbol",
    "previous_close",
    "resolve_symbol",
    "sizing_price_base",
    "snapshot",
    "strategy_exposure",
    "strategy_pnl",
    "valuation",
]

DEFAULT_OWNER_EMAIL = "owner@sova.local"
DEFAULT_PORTFOLIO_NAME = "paper-main"
ZERO = Decimal("0")
MONEY = Decimal("0.0001")
QTY = Decimal("0.00000001")


class LedgerError(ValueError):
    """The ledger cannot produce a number it was asked for; callers fail closed."""


class MissingPriceError(LedgerError):
    """A mark or previous close needed for a P&L figure does not exist."""


class LedgerInconsistent(LedgerError):
    """Fills and positions disagree (e.g. a sell without a matching buy)."""


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def _qty(value: Decimal) -> Decimal:
    return Decimal(value).quantize(QTY, rounding=ROUND_HALF_UP)


def _strategy_clause(column, strategy_id):
    return column.is_(None) if strategy_id is None else column == strategy_id


def _fx(
    session: Session, portfolio: Portfolio, now: datetime | None, fx: FxCache | None
) -> FxCache:
    if fx is not None:
        return fx
    return FxCache(session, portfolio.base_currency, now)


# ------------------------------------------------------------------ owner/portfolio
def ensure_owner(session: Session, email: str | None = None) -> User:
    """Settings carry no owner identity yet, so: an explicit email, else the first
    active 'owner' user, else a default owner row (single-user platform today)."""
    if email:
        user = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None:
            user = User(email=email, display_name=email.split("@")[0], role="owner")
            session.add(user)
            session.flush()
        return user
    user = session.execute(
        select(User)
        .where(User.role == "owner", User.is_active.is_(True))
        .order_by(User.created_at)
        .limit(1)
    ).scalar_one_or_none()
    if user is None:
        user = session.execute(
            select(User).where(User.email == DEFAULT_OWNER_EMAIL)
        ).scalar_one_or_none()
    if user is None:
        user = User(email=DEFAULT_OWNER_EMAIL, display_name="Owner", role="owner")
        session.add(user)
        session.flush()
    return user


def ensure_default_portfolio(
    session: Session,
    name: str = DEFAULT_PORTFOLIO_NAME,
    initial_capital: Decimal | int | str = Decimal("100000"),
    reserved_capital: Decimal | int | str = Decimal("20000"),
    owner: User | None = None,
    owner_email: str | None = None,
) -> Portfolio:
    portfolio = session.execute(
        select(Portfolio)
        .where(Portfolio.name == name, Portfolio.is_active.is_(True), Portfolio.mode == "paper")
        .order_by(Portfolio.created_at)
        .limit(1)
    ).scalar_one_or_none()
    if portfolio is not None:
        return portfolio
    owner = owner or ensure_owner(session, owner_email)
    portfolio = Portfolio(
        owner_id=owner.id,
        name=name,
        base_currency="USD",
        mode="paper",
        initial_capital=Decimal(str(initial_capital)),
        reserved_capital=Decimal(str(reserved_capital)),
    )
    session.add(portfolio)
    session.flush()
    audit.record(
        session,
        actor_kind="system",
        actor_id="execution.portfolio",
        action="portfolio.created",
        object_type="portfolio",
        object_id=str(portfolio.id),
        after={
            "name": name,
            "mode": "paper",
            "initial_capital": str(portfolio.initial_capital),
            "reserved_capital": str(portfolio.reserved_capital),
        },
    )
    return portfolio


# -------------------------------------------------------------------------- prices
def resolve_symbol(session: Session, symbol: str | Instrument) -> Instrument | None:
    """Active instrument for a symbol (same tie-break as the risk engine)."""
    if isinstance(symbol, Instrument):
        return symbol
    return session.execute(
        select(Instrument)
        .where(Instrument.symbol == symbol, Instrument.is_active.is_(True))
        .order_by(Instrument.exchange.desc())
        .limit(1)
    ).scalar_one_or_none()


def _latest_bar(
    session: Session, instrument_id: Any, now: datetime | None, timeframe: str = "1d"
) -> Bar | None:
    stmt = select(Bar).where(Bar.instrument_id == instrument_id, Bar.timeframe == timeframe)
    if now is not None:
        stmt = stmt.where(Bar.ts <= now)
    return session.execute(stmt.order_by(Bar.ts.desc()).limit(1)).scalar_one_or_none()


def latest_close(
    session: Session, instrument: Instrument, now: datetime | None = None, timeframe: str = "1d"
) -> Decimal | None:
    """Close of the latest bar stamped at or before `now` (bars are stamped at session
    start, so after the close this is today's close; before it, yesterday's)."""
    bar = _latest_bar(session, instrument.id, now, timeframe)
    return Decimal(bar.close) if bar is not None else None


def latest_closes(
    session: Session, instrument_ids: list[uuid.UUID], now: datetime | None = None
) -> dict[uuid.UUID, Decimal]:
    out: dict[uuid.UUID, Decimal] = {}
    for iid in instrument_ids:
        bar = _latest_bar(session, iid, now)
        if bar is not None:
            out[iid] = Decimal(bar.close)
    return out


def previous_close(session: Session, instrument_id: Any, before: datetime) -> Bar | None:
    """Latest daily bar stamped strictly before `before` (the prior session's close)."""
    return session.execute(
        select(Bar)
        .where(Bar.instrument_id == instrument_id, Bar.timeframe == "1d", Bar.ts < before)
        .order_by(Bar.ts.desc())
        .limit(1)
    ).scalar_one_or_none()


def sizing_price_base(
    session: Session,
    portfolio: Portfolio,
    symbol: str | Instrument,
    now: datetime | None = None,
    price_fn=None,
    fx: FxCache | None = None,
) -> Decimal | None:
    """Price of ONE unit of `symbol` in the portfolio's base currency, for sizing a
    base-currency notional: latest close as of `now` (or `price_fn(symbol)` when
    given) x FX rate. None when there is no price; raises FxRateMissing when the
    instrument is foreign and no FX bar exists (never size a foreign name as base)."""
    inst = resolve_symbol(session, symbol)
    if inst is None:
        return None
    px = None
    if price_fn is not None:
        try:
            px = price_fn(inst.symbol)
        except Exception:
            px = None
    if px is None:
        px = latest_close(session, inst, now)
    if px is None:
        return None
    rate, _ = _fx(session, portfolio, now, fx).require(inst.currency)
    return Decimal(px) * rate


# ---------------------------------------------------------------------------- cash
def cash_flows_by_currency(session: Session, portfolio: Portfolio) -> dict[str, Decimal]:
    """Net cash spent per instrument currency over every fill of the portfolio:
    sum(buy qty x price + fee) - sum(sell qty x price - fee)."""
    rows = session.execute(
        select(
            Instrument.currency,
            func.coalesce(
                func.sum(
                    case(
                        (Order.side == "buy", Fill.quantity * Fill.price + Fill.fee),
                        else_=-(Fill.quantity * Fill.price - Fill.fee),
                    )
                ),
                0,
            ),
        )
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id == portfolio.id)
        .group_by(Instrument.currency)
    ).all()
    return {ccy: Decimal(spent) for ccy, spent in rows}


def cash(
    session: Session, portfolio: Portfolio, now: datetime | None = None, fx: FxCache | None = None
) -> Decimal:
    """Base-currency cash: initial_capital minus every buy (notional + fee) plus every
    sell (notional - fee), each flow converted at the FX rate as of `now`. Raises
    FxRateMissing for a foreign-currency flow with no FX bar."""
    fx = _fx(session, portfolio, now, fx)
    total = Decimal(portfolio.initial_capital)
    for ccy, spent in cash_flows_by_currency(session, portfolio).items():
        total -= fx.convert(spent, ccy)
    return _money(total)


# ------------------------------------------------------------------------ positions
def open_positions(
    session: Session, portfolio: Portfolio, strategy_id: uuid.UUID | None | object = ...
) -> list[tuple[Position, Instrument]]:
    stmt = (
        select(Position, Instrument)
        .join(Instrument, Instrument.id == Position.instrument_id)
        .where(Position.portfolio_id == portfolio.id, Position.quantity != 0)
    )
    if strategy_id is not ...:
        stmt = stmt.where(_strategy_clause(Position.strategy_id, strategy_id))
    return [(p, i) for p, i in session.execute(stmt.order_by(Instrument.symbol)).all()]


def positions_by_symbol(
    session: Session, portfolio: Portfolio, strategy_id: uuid.UUID | None
) -> dict[str, Decimal]:
    return {
        inst.symbol: Decimal(pos.quantity)
        for pos, inst in open_positions(session, portfolio, strategy_id)
    }


def get_position(
    session: Session, portfolio_id: uuid.UUID, strategy_id: uuid.UUID | None, instrument_id
) -> Position | None:
    return session.execute(
        select(Position).where(
            Position.portfolio_id == portfolio_id,
            _strategy_clause(Position.strategy_id, strategy_id),
            Position.instrument_id == instrument_id,
        )
    ).scalar_one_or_none()


def apply_fill_to_position(
    session: Session,
    portfolio_id: uuid.UUID,
    strategy_id: uuid.UUID | None,
    instrument_id: uuid.UUID,
    side: str,
    quantity: Decimal,
    price: Decimal,
    now: datetime | None = None,
) -> Position | None:
    """Update the (portfolio, strategy, instrument) position. Long-only: a sell that
    would go below zero is clamped by the engine before it gets here."""
    now = _now(now)
    pos = get_position(session, portfolio_id, strategy_id, instrument_id)
    quantity, price = Decimal(quantity), Decimal(price)
    if side == "buy":
        if pos is None:
            pos = Position(
                portfolio_id=portfolio_id,
                strategy_id=strategy_id,
                instrument_id=instrument_id,
                quantity=_qty(quantity),
                avg_cost=price,
                updated_at=now,
            )
            session.add(pos)
        else:
            new_qty = Decimal(pos.quantity) + quantity
            pos.avg_cost = _qty(
                (Decimal(pos.quantity) * Decimal(pos.avg_cost) + quantity * price) / new_qty
            )
            pos.quantity = _qty(new_qty)
            pos.updated_at = now
        session.flush()
        return pos
    if pos is None:
        raise ValueError("cannot sell: no open position")
    new_qty = Decimal(pos.quantity) - quantity
    if new_qty < 0:
        raise ValueError(f"cannot sell {quantity}: only {pos.quantity} held")
    if new_qty == 0:
        session.delete(pos)
        session.flush()
        return None
    pos.quantity = _qty(new_qty)
    pos.updated_at = now
    session.flush()
    return pos


# ------------------------------------------------------------------------------ lots
def open_lot(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    instrument: Instrument,
    fill: Fill,
    opened_at: datetime | None = None,
) -> Lot:
    lot = Lot(
        portfolio_id=portfolio.id,
        strategy_id=strategy_id,
        instrument_id=instrument.id,
        open_fill_id=fill.id,
        quantity=fill.quantity,
        quantity_remaining=fill.quantity,
        cost_basis_per_unit=fill.price,
        opened_at=_now(opened_at),
        close_detail={
            "method": "FIFO",
            "close_fill_ids": [],
            "closes": [],
            "open_fee": str(Decimal(fill.fee or 0)),
        },
    )
    session.add(lot)
    session.flush()
    return lot


def open_lots(
    session: Session, portfolio: Portfolio, strategy_id: uuid.UUID | None, instrument: Instrument
) -> list[Lot]:
    return list(
        session.execute(
            select(Lot)
            .where(
                Lot.portfolio_id == portfolio.id,
                _strategy_clause(Lot.strategy_id, strategy_id),
                Lot.instrument_id == instrument.id,
                Lot.quantity_remaining > 0,
            )
            .order_by(Lot.opened_at, Lot.id)
        )
        .scalars()
        .all()
    )


def close_lots_fifo(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    instrument: Instrument,
    fill: Fill,
    closed_at: datetime | None = None,
) -> tuple[Decimal, list[Lot]]:
    """Consume open lots oldest-first against a sell fill. The sell fee is prorated
    across the lots it closes. Every (partial) close is recorded on the lot in
    `close_detail["closes"]` so partial-close timing is never lost. Returns
    (realized P&L in the instrument currency, lots touched)."""
    closed_at = _now(closed_at)
    remaining = Decimal(fill.quantity)
    fee_per_unit = Decimal(fill.fee) / Decimal(fill.quantity) if fill.quantity else ZERO
    realized_total = ZERO
    touched: list[Lot] = []
    for lot in open_lots(session, portfolio, strategy_id, instrument):
        if remaining <= 0:
            break
        take = min(Decimal(lot.quantity_remaining), remaining)
        pnl = _money(
            take * (Decimal(fill.price) - Decimal(lot.cost_basis_per_unit)) - take * fee_per_unit
        )
        lot.quantity_remaining = _qty(Decimal(lot.quantity_remaining) - take)
        lot.realized_pnl = _money(Decimal(lot.realized_pnl or 0) + pnl)
        detail = dict(lot.close_detail or {})
        detail.setdefault("method", "FIFO")
        detail["close_fill_ids"] = [*detail.get("close_fill_ids", []), str(fill.id)]
        detail["closes"] = [
            *detail.get("closes", []),
            {
                "fill_id": str(fill.id),
                "quantity": str(_qty(take)),
                "price": str(fill.price),
                "fee": str(_money(take * fee_per_unit)),
                "pnl": str(pnl),
                "at": closed_at.isoformat(),
            },
        ]
        lot.close_detail = detail
        if lot.quantity_remaining == 0:
            lot.closed_at = closed_at
        realized_total += pnl
        remaining -= take
        touched.append(lot)
    if remaining > 0:
        raise ValueError(f"sell of {fill.quantity} exceeds open lots by {remaining}")
    session.flush()
    return _money(realized_total), touched


def pending_orders_by_symbol(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    broker: str | None = None,
) -> dict[str, Decimal]:
    """Signed quantities of orders awaiting submission (status 'new', no broker id):
    deferred while the market was closed, to be filled at the next open. `broker`
    narrows to orders placed through one broker (the engine passes its own, matching
    what its `fill_pending` will submit); None counts every broker's."""
    stmt = (
        select(Order, Instrument)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(
            Order.portfolio_id == portfolio.id,
            Order.status == "new",
            Order.broker_order_id.is_(None),
            _strategy_clause(Order.strategy_id, strategy_id),
        )
    )
    if broker is not None:
        stmt = stmt.where(Order.broker == broker)
    rows = session.execute(stmt).all()
    out: dict[str, Decimal] = {}
    for order, inst in rows:
        signed = Decimal(order.quantity) if order.side == "buy" else -Decimal(order.quantity)
        out[inst.symbol] = out.get(inst.symbol, ZERO) + signed
    return out


def committed_positions_by_symbol(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    broker: str | None = None,
) -> dict[str, Decimal]:
    """Open positions plus in-flight orders, so a strategy never re-asks for what it has
    already been granted while the market is closed. This is what a strategy has been
    GRANTED, not what it holds: a close must never be sized off it (see
    `ExecutionEngine._process_one`), or a pending buy inflates the sell."""
    held = positions_by_symbol(session, portfolio, strategy_id)
    for symbol, signed in pending_orders_by_symbol(
        session, portfolio, strategy_id, broker=broker
    ).items():
        held[symbol] = max(held.get(symbol, ZERO) + signed, ZERO)
    return {s: q for s, q in held.items() if q > 0}


# ---------------------------------------------------------------------------- marks
@dataclass
class PositionMark:
    """One open position marked to the latest close as of `now` and converted to the
    base currency. `fx` is None only in non-strict mode (the rate is missing); every
    `*_base` property is then None so callers can fail closed per position."""

    position: Position
    instrument: Instrument
    strategy_key: str | None
    quantity: Decimal
    avg_cost: Decimal  # position running average, instrument currency
    cost_ccy: Decimal  # open-lot cost basis (FIFO), instrument currency
    mark: Decimal  # instrument currency
    mark_ts: datetime | None  # None when carried at cost
    mark_source: str  # 'bar' | 'price_fn' | 'cost'
    currency: str
    fx: Decimal | None
    fx_note: str

    @property
    def exposure_ccy(self) -> Decimal:
        return abs(self.quantity) * self.mark

    @property
    def value_ccy(self) -> Decimal:
        return self.quantity * self.mark

    @property
    def unrealized_ccy(self) -> Decimal:
        return self.value_ccy - self.cost_ccy

    @property
    def exposure_base(self) -> Decimal | None:
        return None if self.fx is None else self.exposure_ccy * self.fx

    @property
    def value_base(self) -> Decimal | None:
        return None if self.fx is None else self.value_ccy * self.fx

    @property
    def unrealized_base(self) -> Decimal | None:
        return None if self.fx is None else self.unrealized_ccy * self.fx

    def require_fx(self, base: str) -> Decimal:
        if self.fx is None:
            raise FxRateMissing(self.currency, base, self.fx_note)
        return self.fx

    def as_dict(self) -> dict[str, Any]:
        fx = self.fx if self.fx is not None else ZERO
        return {
            "symbol": self.instrument.symbol,
            "instrument_id": str(self.instrument.id),
            "strategy_id": str(self.position.strategy_id) if self.position.strategy_id else None,
            "strategy_key": self.strategy_key,
            "quantity": self.quantity,
            "avg_cost": self.avg_cost,
            "mark": self.mark,
            "mark_ts": self.mark_ts,
            "mark_source": self.mark_source,
            "currency": self.currency,
            "fx_rate": self.fx,
            "fx_note": self.fx_note,
            "notional_ccy": _money(self.value_ccy),
            "notional": _money(self.value_ccy * fx),  # base currency
            "unrealized_pnl": _money(self.unrealized_ccy * fx),  # base currency, vs lot cost
        }


def _open_lot_cost(session: Session, portfolio: Portfolio) -> dict[tuple[Any, Any], tuple]:
    """(strategy_id, instrument_id) -> (sum qty_remaining, sum qty_remaining x cost)."""
    rows = session.execute(
        select(
            Lot.strategy_id,
            Lot.instrument_id,
            func.sum(Lot.quantity_remaining),
            func.sum(Lot.quantity_remaining * Lot.cost_basis_per_unit),
        )
        .where(Lot.portfolio_id == portfolio.id, Lot.quantity_remaining > 0)
        .group_by(Lot.strategy_id, Lot.instrument_id)
    ).all()
    return {(sid, iid): (Decimal(q), Decimal(c)) for sid, iid, q, c in rows}


def mark_positions(
    session: Session,
    portfolio: Portfolio,
    now: datetime | None = None,
    price_fn=None,
    fx: FxCache | None = None,
    strategy_id: uuid.UUID | None | object = ...,
    strict: bool = True,
) -> list[PositionMark]:
    """Mark every open position (optionally one strategy's). `price_fn(symbol) ->
    Decimal | None` overrides the latest-bar mark (backtests inject the as-of close);
    unpriced positions are carried at cost. strict=True raises FxRateMissing on the
    first position whose currency cannot be converted; strict=False returns it with
    `fx=None` so the caller can report per position."""
    fx = _fx(session, portfolio, now, fx)
    now = now if now is not None else fx.now
    rows = open_positions(session, portfolio, strategy_id)
    if not rows:
        return []
    strategy_keys = {
        s.id: s.key
        for s in session.execute(
            select(Strategy).where(
                Strategy.id.in_([p.strategy_id for p, _ in rows if p.strategy_id is not None])
            )
        ).scalars()
    }
    lot_cost = _open_lot_cost(session, portfolio)
    out: list[PositionMark] = []
    for pos, inst in rows:
        qty = Decimal(pos.quantity)
        mark: Decimal | None = None
        mark_ts: datetime | None = None
        source = "cost"
        if price_fn is not None:
            try:
                mark = price_fn(inst.symbol)
            except Exception:
                mark = None
            if mark is not None:
                source = "price_fn"
        if mark is None:
            bar = _latest_bar(session, inst.id, now)
            if bar is not None:
                mark, mark_ts, source = Decimal(bar.close), bar.ts, "bar"
        if mark is None:
            mark = Decimal(pos.avg_cost)
        lots_q, lots_cost = lot_cost.get((pos.strategy_id, inst.id), (None, None))
        cost_ccy = (
            lots_cost if lots_q is not None and lots_q == qty else qty * Decimal(pos.avg_cost)
        )
        rate, note = fx.require(inst.currency) if strict else fx.rate(inst.currency)
        out.append(
            PositionMark(
                position=pos,
                instrument=inst,
                strategy_key=strategy_keys.get(pos.strategy_id) if pos.strategy_id else None,
                quantity=qty,
                avg_cost=Decimal(pos.avg_cost),
                cost_ccy=cost_ccy,
                mark=Decimal(mark),
                mark_ts=mark_ts,
                mark_source=source,
                currency=inst.currency,
                fx=rate,
                fx_note=note,
            )
        )
    return out


# ------------------------------------------------------------------------ valuation
@dataclass
class Valuation:
    ts: datetime
    cash: Decimal
    equity: Decimal
    marks: list[dict[str, Any]] = field(default_factory=list)  # one row per position
    exposure: dict[str, Any] = field(default_factory=dict)
    unpriced: list[str] = field(default_factory=list)
    base_currency: str = "USD"
    positions: list[PositionMark] = field(default_factory=list)

    def as_positions_json(self) -> dict[str, Any]:
        return {
            m["symbol"] if m["strategy_key"] is None else f"{m['strategy_key']}:{m['symbol']}": {
                "quantity": str(m["quantity"]),
                "avg_cost": str(m["avg_cost"]),
                "mark": str(m["mark"]),
                "currency": m["currency"],
                "fx_rate": str(m["fx_rate"]),
                "notional_ccy": str(m["notional_ccy"]),
                "notional": str(m["notional"]),
                "strategy_id": m["strategy_id"],
                "instrument_id": m["instrument_id"],
            }
            for m in self.marks
        }


def valuation(
    session: Session,
    portfolio: Portfolio,
    now: datetime | None = None,
    price_fn=None,
    fx: FxCache | None = None,
    marks: list[PositionMark] | None = None,
) -> Valuation:
    """Cash + marked positions, all in the base currency. `price_fn(symbol) -> Decimal
    | None` overrides the latest-bar mark; `marks` reuses a `mark_positions()` result.
    Raises FxRateMissing if any position or cash flow cannot be converted."""
    now = _now(now)
    fx = _fx(session, portfolio, now, fx)
    base = portfolio.base_currency
    rows = marks if marks is not None else mark_positions(session, portfolio, now, price_fn, fx)
    unpriced: list[str] = []
    by_symbol: dict[str, dict[str, str]] = {}
    by_strategy: dict[str, Decimal] = {}
    by_currency: dict[str, dict[str, Decimal | str]] = {}
    gross = ZERO
    net = ZERO
    for m in rows:
        m.require_fx(base)
        if m.mark_source == "cost":
            unpriced.append(m.instrument.symbol)
        exposure_base = _money(m.exposure_base)
        value_base = _money(m.value_base)
        gross += exposure_base
        net += value_base
        sym = by_symbol.setdefault(
            m.instrument.symbol,
            {
                "notional_base": ZERO,
                "notional_ccy": ZERO,
                "currency": m.currency,
                "fx_rate": m.fx,
                "fx_note": m.fx_note,
            },
        )
        sym["notional_base"] += exposure_base
        sym["notional_ccy"] += _money(m.exposure_ccy)
        label = m.strategy_key or "manual"
        by_strategy[label] = by_strategy.get(label, ZERO) + exposure_base
        ccy = by_currency.setdefault(
            m.currency,
            {"exposure_ccy": ZERO, "exposure_base": ZERO, "fx_rate": m.fx, "fx_note": m.fx_note},
        )
        ccy["exposure_ccy"] += _money(m.exposure_ccy)
        ccy["exposure_base"] += exposure_base
    cash_ = cash(session, portfolio, now, fx)
    equity = _money(cash_ + net)
    exposure = {
        "base_currency": base,
        "gross": str(gross),
        "net": str(net),
        "gross_pct_of_equity": str(_money(gross / equity * 100)) if equity else "0",
        "by_symbol": {
            k: {kk: str(vv) for kk, vv in v.items()} for k, v in sorted(by_symbol.items())
        },
        "by_strategy": {k: str(v) for k, v in by_strategy.items()},
        "by_currency": {
            k: {kk: str(vv) for kk, vv in v.items()} for k, v in sorted(by_currency.items())
        },
        "fx_rates": fx.notes(),
        "reserved_capital": str(portfolio.reserved_capital),
    }
    return Valuation(
        ts=now,
        cash=cash_,
        equity=equity,
        marks=[m.as_dict() for m in rows],
        exposure=exposure,
        unpriced=unpriced,
        base_currency=base,
        positions=list(rows),
    )


def strategy_exposure(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    now: datetime | None = None,
    price_fn=None,
    fx: FxCache | None = None,
    marks: list[PositionMark] | None = None,
) -> Decimal:
    """Gross exposure (sum |qty| x mark) of one strategy in the base currency. Raises
    FxRateMissing when any of its positions cannot be converted."""
    rows = (
        [m for m in marks if m.position.strategy_id == strategy_id]
        if marks is not None
        else mark_positions(session, portfolio, now, price_fn, fx, strategy_id=strategy_id)
    )
    total = ZERO
    for m in rows:
        m.require_fx(portfolio.base_currency)
        total += m.exposure_base
    return _money(total)


# ------------------------------------------------------------------------------ P&L
@dataclass
class StrategyPnl:
    """One strategy's P&L in the base currency. `total` = realized + unrealized -
    buy_fees is exactly the strategy's contribution to portfolio equity."""

    realized: Decimal  # closed-lot P&L, net of sell fees (lots.realized_pnl)
    unrealized: Decimal  # open positions: qty x (mark - FIFO lot cost)
    buy_fees: Decimal  # fees on buy fills (not part of lot cost basis)
    total: Decimal
    closed_lots: int
    note: str

    @property
    def realized_net(self) -> Decimal:
        """Realized after every fee paid so far (buy fees are sunk cash)."""
        return self.realized - self.buy_fees


def strategy_pnl(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    now: datetime | None = None,
    price_fn=None,
    fx: FxCache | None = None,
    marks: list[PositionMark] | None = None,
) -> StrategyPnl:
    """Realized (lots), unrealized (marks vs FIFO lot cost) and buy fees for one
    strategy, all converted as of `now`. Raises FxRateMissing / LedgerError."""
    fx = _fx(session, portfolio, now, fx)
    lots = session.execute(
        select(Instrument.currency, func.count(Lot.id), func.sum(Lot.realized_pnl))
        .select_from(Lot)
        .join(Instrument, Instrument.id == Lot.instrument_id)
        .where(
            Lot.portfolio_id == portfolio.id,
            _strategy_clause(Lot.strategy_id, strategy_id),
            Lot.realized_pnl.is_not(None),
        )
        .group_by(Instrument.currency)
    ).all()
    realized = ZERO
    closed = 0
    for ccy, n, pnl in lots:
        realized += fx.convert(Decimal(pnl or 0), ccy)
        closed += int(n)
    fees = session.execute(
        select(Instrument.currency, func.coalesce(func.sum(Fill.fee), 0))
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(
            Order.portfolio_id == portfolio.id,
            _strategy_clause(Order.strategy_id, strategy_id),
            Order.side == "buy",
        )
        .group_by(Instrument.currency)
    ).all()
    buy_fees = sum((fx.convert(Decimal(fee), ccy) for ccy, fee in fees), ZERO)
    rows = (
        [m for m in marks if m.position.strategy_id == strategy_id]
        if marks is not None
        else mark_positions(session, portfolio, now, price_fn, fx, strategy_id=strategy_id)
    )
    unrealized = ZERO
    for m in rows:
        m.require_fx(portfolio.base_currency)
        unrealized += m.unrealized_base
    realized, unrealized, buy_fees = _money(realized), _money(unrealized), _money(buy_fees)
    return StrategyPnl(
        realized=realized,
        unrealized=unrealized,
        buy_fees=buy_fees,
        total=_money(realized + unrealized - buy_fees),
        closed_lots=closed,
        note=f"{closed} closed/partial lots, {len(rows)} open positions",
    )


@dataclass
class DailyPnl:
    """Today's portfolio P&L in the base currency, mark-to-market since the previous
    session close (equity now vs equity at the previous close, fees included)."""

    session_date: date
    realized: Decimal  # units sold today vs previous close (or today's buy cost)
    unrealized: Decimal  # units still held vs previous close (or today's buy cost)
    total: Decimal
    notes: list[str] = field(default_factory=list)


def daily_pnl(
    session: Session, portfolio: Portfolio, now: datetime, fx: FxCache | None = None
) -> DailyPnl:
    """Today's P&L = sum over instruments of
    `qty_now x mark - qty_start_of_day x previous_close - today's buy cash + today's
    sell cash`, i.e. the change in equity since the previous close. It is exact for
    partial closes (a lot sold today counts only today's move, not its cumulative
    gain) because it works from fills and positions, not from lot lifetimes.
    Split: sells consume start-of-day units first (FIFO within the day).
    "Today" is the UTC calendar day of `now` (the portfolio spans markets).
    Raises MissingPriceError when a held name has no previous close and
    LedgerInconsistent when fills and positions disagree."""
    fx = _fx(session, portfolio, now, fx)
    today = now.astimezone(UTC).date()
    day_start = datetime.combine(today, time.min, tzinfo=UTC)

    flows = session.execute(
        select(
            Instrument,
            Order.side,
            func.coalesce(func.sum(Fill.quantity), 0),
            func.coalesce(func.sum(Fill.quantity * Fill.price + Fill.fee), 0),
            func.coalesce(func.sum(Fill.quantity * Fill.price - Fill.fee), 0),
        )
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id == portfolio.id, Fill.filled_at >= day_start)
        .group_by(Instrument.id, Order.side)
    ).all()
    per: dict[Any, dict[str, Any]] = {}
    for inst, side, qty, gross, net in flows:
        d = per.setdefault(
            inst.id,
            {"inst": inst, "bought": ZERO, "bought_cash": ZERO, "sold": ZERO, "sold_cash": ZERO},
        )
        if side == "buy":
            d["bought"] += Decimal(qty)
            d["bought_cash"] += Decimal(gross)
        else:
            d["sold"] += Decimal(qty)
            d["sold_cash"] += Decimal(net)
    held: dict[Any, tuple[Decimal, Decimal]] = {}
    for pos, inst in open_positions(session, portfolio):
        q, c = held.get(inst.id, (ZERO, ZERO))
        held[inst.id] = (
            q + Decimal(pos.quantity),
            c + Decimal(pos.quantity) * Decimal(pos.avg_cost),
        )
        per.setdefault(
            inst.id,
            {"inst": inst, "bought": ZERO, "bought_cash": ZERO, "sold": ZERO, "sold_cash": ZERO},
        )

    realized = ZERO
    unrealized = ZERO
    notes: list[str] = []
    for iid, d in per.items():
        inst: Instrument = d["inst"]
        qty_now, cost_now = held.get(iid, (ZERO, ZERO))
        bought, sold = d["bought"], d["sold"]
        qty_sod = qty_now - bought + sold
        if qty_sod < 0:
            raise LedgerInconsistent(
                f"{inst.symbol}: fills today (bought {bought}, sold {sold}) exceed the "
                f"position held ({qty_now}); start-of-day quantity would be {qty_sod}"
            )
        prev_close: Decimal | None = None
        if qty_sod > 0:
            bar = previous_close(session, inst.id, day_start)
            if bar is None:
                raise MissingPriceError(
                    f"no previous close for {inst.symbol} to compute today's P&L"
                )
            prev_close = Decimal(bar.close)
        latest = _latest_bar(session, inst.id, now)
        if latest is not None:
            mark = Decimal(latest.close)
        elif qty_now > 0:
            mark = cost_now / qty_now  # unpriced: carried at cost
            notes.append(f"{inst.symbol}: no bars, carried at cost")
        else:
            mark = ZERO
        avg_buy = d["bought_cash"] / bought if bought else ZERO
        sold_from_sod = min(sold, qty_sod)
        sold_from_today = sold - sold_from_sod
        realized_i = (
            d["sold_cash"] - sold_from_sod * (prev_close or ZERO) - sold_from_today * avg_buy
        )
        sod_remaining = qty_sod - sold_from_sod
        today_remaining = bought - sold_from_today
        unrealized_i = sod_remaining * (mark - (prev_close or ZERO)) + today_remaining * (
            mark - avg_buy
        )
        rate, _ = fx.require(inst.currency)
        realized += realized_i * rate
        unrealized += unrealized_i * rate
    realized, unrealized = _money(realized), _money(unrealized)
    return DailyPnl(
        session_date=today,
        realized=realized,
        unrealized=unrealized,
        total=_money(realized + unrealized),
        notes=notes,
    )


def daily_pnl_by_strategy(
    session: Session, portfolio: Portfolio, now: datetime, fx: FxCache | None = None
) -> dict[uuid.UUID | None, DailyPnl]:
    """`daily_pnl` split by strategy (None = the owner's manual bucket): the same formula
    applied to each (strategy, instrument) holding, so the totals add up to the
    portfolio's. Only strategies with a position or a fill today appear. One query for
    today's flows and two for the bars of every instrument involved, so the strategy
    board does not pay per row. Raises like `daily_pnl`."""
    fx = _fx(session, portfolio, now, fx)
    today = now.astimezone(UTC).date()
    day_start = datetime.combine(today, time.min, tzinfo=UTC)

    def blank(inst: Instrument) -> dict[str, Any]:
        return {"inst": inst, "bought": ZERO, "bought_cash": ZERO, "sold": ZERO, "sold_cash": ZERO}

    per: dict[tuple[Any, Any], dict[str, Any]] = {}
    flows = session.execute(
        select(
            Order.strategy_id,
            Instrument,
            Order.side,
            func.coalesce(func.sum(Fill.quantity), 0),
            func.coalesce(func.sum(Fill.quantity * Fill.price + Fill.fee), 0),
            func.coalesce(func.sum(Fill.quantity * Fill.price - Fill.fee), 0),
        )
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id == portfolio.id, Fill.filled_at >= day_start)
        .group_by(Order.strategy_id, Instrument.id, Order.side)
    ).all()
    for sid, inst, side, qty, gross, net in flows:
        d = per.setdefault((sid, inst.id), blank(inst))
        if side == "buy":
            d["bought"] += Decimal(qty)
            d["bought_cash"] += Decimal(gross)
        else:
            d["sold"] += Decimal(qty)
            d["sold_cash"] += Decimal(net)
    held: dict[tuple[Any, Any], tuple[Decimal, Decimal]] = {}
    for pos, inst in open_positions(session, portfolio):
        key = (pos.strategy_id, inst.id)
        held[key] = (Decimal(pos.quantity), Decimal(pos.quantity) * Decimal(pos.avg_cost))
        per.setdefault(key, blank(inst))
    if not per:
        return {}
    ids = list({iid for _, iid in per})

    def newest(*where) -> dict[Any, Decimal]:
        rows = session.execute(
            select(Bar.instrument_id, Bar.close)
            .where(Bar.instrument_id.in_(ids), Bar.timeframe == "1d", *where)
            .distinct(Bar.instrument_id)
            .order_by(Bar.instrument_id, Bar.ts.desc())
        ).all()
        return {iid: Decimal(close) for iid, close in rows}

    previous, latest = newest(Bar.ts < day_start), newest(Bar.ts <= now)
    sums: dict[Any, list] = {}
    for (sid, iid), d in per.items():
        inst = d["inst"]
        qty_now, cost_now = held.get((sid, iid), (ZERO, ZERO))
        bought, sold = d["bought"], d["sold"]
        qty_sod = qty_now - bought + sold
        if qty_sod < 0:
            raise LedgerInconsistent(
                f"{inst.symbol}: fills today (bought {bought}, sold {sold}) exceed the "
                f"position held ({qty_now}); start-of-day quantity would be {qty_sod}"
            )
        prev_close = previous.get(iid)
        if qty_sod > 0 and prev_close is None:
            raise MissingPriceError(f"no previous close for {inst.symbol} to compute today's P&L")
        prev_close = prev_close if qty_sod > 0 else ZERO
        acc = sums.setdefault(sid, [ZERO, ZERO, []])
        if iid in latest:
            mark = latest[iid]
        elif qty_now > 0:
            mark = cost_now / qty_now  # unpriced: carried at cost
            acc[2].append(f"{inst.symbol}: no bars, carried at cost")
        else:
            mark = ZERO
        avg_buy = d["bought_cash"] / bought if bought else ZERO
        sold_from_sod = min(sold, qty_sod)
        sold_from_today = sold - sold_from_sod
        realized_i = d["sold_cash"] - sold_from_sod * prev_close - sold_from_today * avg_buy
        unrealized_i = (qty_sod - sold_from_sod) * (mark - prev_close) + (
            bought - sold_from_today
        ) * (mark - avg_buy)
        rate, _ = fx.require(inst.currency)
        acc[0] += realized_i * rate
        acc[1] += unrealized_i * rate
    return {
        sid: DailyPnl(
            session_date=today,
            realized=_money(realized),
            unrealized=_money(unrealized),
            total=_money(realized + unrealized),
            notes=notes,
        )
        for sid, (realized, unrealized, notes) in sums.items()
    }


# -------------------------------------------------------------------------- snapshot
def snapshot(
    session: Session, portfolio: Portfolio, now: datetime | None = None, price_fn=None
) -> PortfolioSnapshot:
    """Write (or refresh, same ts) the portfolio_snapshots row for `now`. Exposure and
    positions are stored in the base currency with the currency and FX rate used."""
    val = valuation(session, portfolio, now, price_fn=price_fn)
    row = session.execute(
        select(PortfolioSnapshot).where(
            PortfolioSnapshot.portfolio_id == portfolio.id, PortfolioSnapshot.ts == val.ts
        )
    ).scalar_one_or_none()
    if row is None:
        row = PortfolioSnapshot(portfolio_id=portfolio.id, ts=val.ts)
        session.add(row)
    row.equity = val.equity
    row.cash = val.cash
    row.exposure = val.exposure
    row.positions = val.as_positions_json()
    session.flush()
    return row
