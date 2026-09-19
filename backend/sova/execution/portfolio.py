"""Portfolio bookkeeping: default paper portfolio, cash/equity/exposure from
fills + positions + latest bars, snapshots, FIFO tax lots.

Everything is derived from the append-only `fills` table plus `positions`, so
the numbers here can always be recomputed from the audit chain.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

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

DEFAULT_OWNER_EMAIL = "owner@sova.local"
DEFAULT_PORTFOLIO_NAME = "paper-main"
ZERO = Decimal("0")
MONEY = Decimal("0.0001")
QTY = Decimal("0.00000001")


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def _qty(value: Decimal) -> Decimal:
    return Decimal(value).quantize(QTY, rounding=ROUND_HALF_UP)


def _strategy_clause(column, strategy_id):
    return column.is_(None) if strategy_id is None else column == strategy_id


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
def latest_close(
    session: Session, instrument: Instrument, now: datetime | None = None, timeframe: str = "1d"
) -> Decimal | None:
    """Close of the latest bar stamped at or before `now` (bars are stamped at session
    start, so after the close this is today's close; before it, yesterday's)."""
    stmt = select(Bar.close).where(Bar.instrument_id == instrument.id, Bar.timeframe == timeframe)
    if now is not None:
        stmt = stmt.where(Bar.ts <= now)
    return session.execute(stmt.order_by(Bar.ts.desc()).limit(1)).scalar_one_or_none()


def latest_closes(
    session: Session, instrument_ids: list[uuid.UUID], now: datetime | None = None
) -> dict[uuid.UUID, Decimal]:
    out: dict[uuid.UUID, Decimal] = {}
    for iid in instrument_ids:
        stmt = select(Bar.close).where(Bar.instrument_id == iid, Bar.timeframe == "1d")
        if now is not None:
            stmt = stmt.where(Bar.ts <= now)
        px = session.execute(stmt.order_by(Bar.ts.desc()).limit(1)).scalar_one_or_none()
        if px is not None:
            out[iid] = px
    return out


# ---------------------------------------------------------------------------- cash
def cash(session: Session, portfolio: Portfolio) -> Decimal:
    """initial_capital minus every buy (notional + fee) plus every sell (notional - fee)."""
    spent = session.execute(
        select(
            func.coalesce(
                func.sum(
                    case(
                        (Order.side == "buy", Fill.quantity * Fill.price + Fill.fee),
                        else_=-(Fill.quantity * Fill.price - Fill.fee),
                    )
                ),
                0,
            )
        )
        .select_from(Fill)
        .join(Order, Fill.order_id == Order.id)
        .where(Order.portfolio_id == portfolio.id)
    ).scalar_one()
    return _money(Decimal(portfolio.initial_capital) - Decimal(spent))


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
        close_detail={"method": "FIFO", "close_fill_ids": []},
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
    """...
..."""
    closed_at = _now(closed_at)
    remaining = Decimal(fill.quantity)
    fee_per_unit = Decimal(fill.fee) / Decimal(fill.quantity) if fill.quantity else ZERO
    realized_total = ZERO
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
        lot.close_detail = detail
        if lot.quantity_remaining == 0:
            lot.closed_at = closed_at
        realized_total += pnl
        remaining -= take
    if remaining > 0:
        raise ValueError(f"sell of {fill.quantity} exceeds open lots by {remaining}")
    session.flush()


def pending_orders_by_symbol(
    session: Session, portfolio: Portfolio, strategy_id: uuid.UUID | None
) -> dict[str, Decimal]:
    """Signed quantities of orders awaiting submission (status 'new', no broker id):
    deferred while the market was closed, to be filled at the next open."""
    rows = session.execute(
        select(Order, Instrument)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(
            Order.portfolio_id == portfolio.id,
            Order.status == "new",
            Order.broker_order_id.is_(None),
            _strategy_clause(Order.strategy_id, strategy_id),
        )
    ).all()
    out: dict[str, Decimal] = {}
    for order, inst in rows:
        signed = Decimal(order.quantity) if order.side == "buy" else -Decimal(order.quantity)
        out[inst.symbol] = out.get(inst.symbol, ZERO) + signed
    return out


def committed_positions_by_symbol(
    session: Session, portfolio: Portfolio, strategy_id: uuid.UUID | None
) -> dict[str, Decimal]:
    """Open positions plus in-flight orders, so a strategy never re-asks for what it has
    already been granted while the market is closed."""
    held = positions_by_symbol(session, portfolio, strategy_id)
    for symbol, signed in pending_orders_by_symbol(session, portfolio, strategy_id).items():
        held[symbol] = max(held.get(symbol, ZERO) + signed, ZERO)
    return {s: q for s, q in held.items() if q > 0}


# ------------------------------------------------------------------------ valuation
@dataclass
class Valuation:
    ts: datetime
    cash: Decimal
    equity: Decimal
    marks: list[dict[str, Any]] = field(default_factory=list)  # one row per position
    exposure: dict[str, Any] = field(default_factory=dict)
    unpriced: list[str] = field(default_factory=list)

    def as_positions_json(self) -> dict[str, Any]:
        return {
            m["symbol"] if m["strategy_key"] is None else f"{m['strategy_key']}:{m['symbol']}": {
                "quantity": str(m["quantity"]),
                "avg_cost": str(m["avg_cost"]),
                "mark": str(m["mark"]),
                "notional": str(m["notional"]),
                "strategy_id": m["strategy_id"],
                "instrument_id": m["instrument_id"],
            }
            for m in self.marks
        }


def valuation(
    session: Session, portfolio: Portfolio, now: datetime | None = None, price_fn=None
) -> Valuation:
    """Cash + marked positions. `price_fn(symbol) -> Decimal | None` overrides the
    latest-bar mark (backtests inject the as-of close). Unpriced positions are
    carried at cost and listed in `unpriced`."""
    now = _now(now)
    rows = open_positions(session, portfolio)
    strategy_keys = (
        {
            s.id: s.key
            for s in session.execute(
                select(Strategy).where(
                    Strategy.id.in_([p.strategy_id for p, _ in rows if p.strategy_id is not None])
                )
            ).scalars()
        }
        if rows
        else {}
    )
    marks: list[dict[str, Any]] = []
    unpriced: list[str] = []
    by_symbol: dict[str, Decimal] = {}
    by_strategy: dict[str, Decimal] = {}
    gross = ZERO
    for pos, inst in rows:
        mark = None
        if price_fn is not None:
            try:
                mark = price_fn(inst.symbol)
            except Exception:
                mark = None
        if mark is None:
            mark = latest_close(session, inst, now)
        if mark is None:
            mark = Decimal(pos.avg_cost)
            unpriced.append(inst.symbol)
        mark = Decimal(mark)
        notional = _money(Decimal(pos.quantity) * mark)
        skey = strategy_keys.get(pos.strategy_id) if pos.strategy_id else None
        marks.append(
            {
                "symbol": inst.symbol,
                "instrument_id": str(inst.id),
                "strategy_id": str(pos.strategy_id) if pos.strategy_id else None,
                "strategy_key": skey,
                "quantity": Decimal(pos.quantity),
                "avg_cost": Decimal(pos.avg_cost),
                "mark": mark,
                "notional": notional,
                "unrealized_pnl": _money(Decimal(pos.quantity) * (mark - Decimal(pos.avg_cost))),
            }
        )
        by_symbol[inst.symbol] = by_symbol.get(inst.symbol, ZERO) + notional
        skey_label = skey or "manual"
        by_strategy[skey_label] = by_strategy.get(skey_label, ZERO) + notional
        gross += notional
    cash_ = cash(session, portfolio)
    equity = _money(cash_ + gross)
    exposure = {
        "gross": str(gross),
        "net": str(gross),  # long-only paper book today
        "gross_pct_of_equity": str(_money(gross / equity * 100)) if equity else "0",
        "by_symbol": {k: str(v) for k, v in by_symbol.items()},
        "by_strategy": {k: str(v) for k, v in by_strategy.items()},
        "reserved_capital": str(portfolio.reserved_capital),
    }
    return Valuation(
        ts=now, cash=cash_, equity=equity, marks=marks, exposure=exposure, unpriced=unpriced
    )


def strategy_exposure(
    session: Session,
    portfolio: Portfolio,
    strategy_id: uuid.UUID | None,
    now: datetime | None = None,
    price_fn=None,
) -> Decimal:
    total = ZERO
    for pos, inst in open_positions(session, portfolio, strategy_id):
        mark = None
        if price_fn is not None:
            try:
                mark = price_fn(inst.symbol)
            except Exception:
                mark = None
        if mark is None:
            mark = latest_close(session, inst, now)
        if mark is None:
            mark = pos.avg_cost
        total += Decimal(pos.quantity) * Decimal(mark)
    return _money(total)


def snapshot(
    session: Session, portfolio: Portfolio, now: datetime | None = None, price_fn=None
) -> PortfolioSnapshot:
    """Write (or refresh, same ts) the portfolio_snapshots row for `now`."""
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
