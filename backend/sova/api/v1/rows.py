"""The blotter rows (decisions, orders, fills, lots) every fund view and the audit drawer
share (P5 plan §6.2, §6.3, §6.6), and their keyset paging.

One rule runs through all of it (lessons/0027): a query over decisions, orders, fills or
lots takes the caller's portfolio ids, and an empty set returns nothing. Quantities,
notionals, fees and P&L go through `access.money()` / `access.qty()`; reasons and
risk-check details are blank for a hide-amounts viewer because they quote sizes.

Pages are newest first. The cursor is the (timestamp, id) of the last row returned, so
rows that share a timestamp (one transaction stamps them all alike) are never split or
repeated, and a row inserted while the reader pages never shifts the window.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from sova.api.v1 import wording
from sova.api.v1.access import Principal, free_text, money, price, qty
from sova.api.v1.schemas import (
    DecisionPage,
    DecisionRow,
    FillPage,
    FillRow,
    LotPage,
    LotRow,
    OrderPage,
    OrderRow,
    RiskCheckOut,
)
from sova.knowledge import calendar
from sova.models import Decision, Fill, Instrument, Lot, Order, Signal, Strategy

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
ZERO = Decimal("0")


class BadCursor(ValueError):
    """A cursor this API did not issue: an error, never "start from the top"."""


def encode_cursor(ts: datetime, row_id: Any) -> str:
    return f"{ts.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}~{row_id}"


def decode_cursor(value: str | None) -> tuple[datetime, uuid.UUID] | None:
    if not value:
        return None
    try:
        stamp, _, row_id = value.partition("~")
        ts = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
        return ts, uuid.UUID(row_id)
    except ValueError as exc:
        raise BadCursor("cursor is not one this API issued") from exc


def clamp(limit: int | None) -> int:
    return max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))


def _page(stmt, ts_col, id_col, cursor: str | None, limit: int):
    """`stmt` newest first, one row more than asked so the caller knows if more exist."""
    at = decode_cursor(cursor)
    if at is not None:
        stmt = stmt.where(tuple_(ts_col, id_col) < tuple_(*at))
    return stmt.order_by(ts_col.desc(), id_col.desc()).limit(limit + 1)


def _cut(rows: list, limit: int, ts_of, id_of) -> tuple[list, str | None]:
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    return rows, encode_cursor(ts_of(rows[-1]), id_of(rows[-1]))


def venue(inst: Instrument) -> dict[str, str | None]:
    """`market` and `exchange_tz` of an instrument: the calendar market it trades on and
    the IANA zone of that market's session, so a client can show a fill in exchange time
    (CME energy futures keep Chicago time, not New York's). `exchange_tz` is None for FX
    and crypto, which trade round the clock."""
    market = calendar.market_for(inst.symbol, inst.asset_class, inst.exchange or "")
    return {"market": market, "exchange_tz": calendar.timezone_of(market)}


def strategy_keys(session: Session) -> dict[uuid.UUID, str]:
    return dict(session.execute(select(Strategy.id, Strategy.key)).all())


def _symbol_filter(stmt, symbol: str | None):
    return stmt.where(Instrument.symbol == symbol.strip().upper()) if symbol else stmt


# ---------------------------------------------------------------------------- orders
def _order_rows(session: Session, p: Principal, rows: list) -> list[OrderRow]:
    keys = strategy_keys(session)
    ids = [o.id for o, _ in rows]
    filled: dict[Any, tuple[Decimal, Decimal]] = {}
    if ids:
        for oid, q, notional in session.execute(
            select(Fill.order_id, func.sum(Fill.quantity), func.sum(Fill.quantity * Fill.price))
            .where(Fill.order_id.in_(ids))
            .group_by(Fill.order_id)
        ):
            filled[oid] = (Decimal(q), Decimal(notional))
    out = []
    for o, inst in rows:
        q, notional = filled.get(o.id, (ZERO, ZERO))
        out.append(
            OrderRow(
                id=str(o.id),
                placed_at=o.placed_at,
                updated_at=o.updated_at,
                strategy=keys.get(o.strategy_id),
                symbol=inst.symbol,
                exchange=inst.exchange,
                **venue(inst),
                currency=inst.currency,
                side=o.side,
                order_type=o.order_type,
                status=o.status,
                mode=o.mode,
                broker=o.broker,
                quantity=qty(p, o.quantity),
                filled_quantity=qty(p, q),
                limit_price=price(o.limit_price, inst.currency) if o.limit_price else None,
                avg_fill_price=price(notional / q, inst.currency) if q else None,
                decision_id=str(o.decision_id),
            )
        )
    return out


def _orders(p: Principal):
    return (
        select(Order, Instrument)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id.in_(p.portfolio_ids))
    )


def orders_page(
    session: Session,
    p: Principal,
    strategy_id: uuid.UUID | None = None,
    symbol: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> OrderPage:
    if not p.portfolio_ids:
        return OrderPage(items=[])
    n = clamp(limit)
    stmt = _symbol_filter(_orders(p), symbol)
    if strategy_id is not None:
        stmt = stmt.where(Order.strategy_id == strategy_id)
    if status == "open":
        stmt = stmt.where(Order.status.in_(("new", "submitted", "partially_filled")))
    elif status:
        stmt = stmt.where(Order.status == status)
    rows = session.execute(_page(stmt, Order.placed_at, Order.id, cursor, n)).all()
    rows, nxt = _cut(rows, n, lambda r: r[0].placed_at, lambda r: r[0].id)
    return OrderPage(items=_order_rows(session, p, rows), next_cursor=nxt)


def orders_by_ids(session: Session, p: Principal, ids) -> list[OrderRow]:
    if not ids or not p.portfolio_ids:
        return []
    rows = session.execute(
        _orders(p).where(Order.id.in_(list(ids))).order_by(Order.placed_at, Order.id)
    ).all()
    return _order_rows(session, p, rows)


# ----------------------------------------------------------------------------- fills
def _fill_row(p: Principal, f: Fill, o: Order, inst: Instrument, keys: dict) -> FillRow:
    return FillRow(
        id=str(f.id),
        filled_at=f.filled_at,
        order_id=str(o.id),
        strategy=keys.get(o.strategy_id),
        symbol=inst.symbol,
        exchange=inst.exchange,
        **venue(inst),
        currency=inst.currency,
        side=o.side,
        quantity=qty(p, f.quantity),
        price=price(f.price, inst.currency),
        notional=money(p, Decimal(f.quantity) * Decimal(f.price), inst.currency),
        fee=money(p, f.fee, inst.currency),
    )


def _fills(p: Principal):
    return (
        select(Fill, Order, Instrument)
        .join(Order, Order.id == Fill.order_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id.in_(p.portfolio_ids))
    )


def fills_page(
    session: Session,
    p: Principal,
    strategy_id: uuid.UUID | None = None,
    symbol: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> FillPage:
    if not p.portfolio_ids:
        return FillPage(items=[])
    n = clamp(limit)
    stmt = _symbol_filter(_fills(p), symbol)
    if strategy_id is not None:
        stmt = stmt.where(Order.strategy_id == strategy_id)
    rows = session.execute(_page(stmt, Fill.filled_at, Fill.id, cursor, n)).all()
    rows, nxt = _cut(rows, n, lambda r: r[0].filled_at, lambda r: r[0].id)
    keys = strategy_keys(session)
    return FillPage(items=[_fill_row(p, f, o, i, keys) for f, o, i in rows], next_cursor=nxt)


def fills_by_ids(session: Session, p: Principal, ids) -> list[FillRow]:
    if not ids or not p.portfolio_ids:
        return []
    keys = strategy_keys(session)
    rows = session.execute(
        _fills(p).where(Fill.id.in_(list(ids))).order_by(Fill.filled_at, Fill.id)
    ).all()
    return [_fill_row(p, f, o, i, keys) for f, o, i in rows]


# ------------------------------------------------------------------------------ lots
def _lot_row(p: Principal, lot: Lot, inst: Instrument, keys: dict) -> LotRow:
    remaining, total = Decimal(lot.quantity_remaining), Decimal(lot.quantity)
    status = "closed" if remaining == 0 else ("open" if remaining == total else "partial")
    return LotRow(
        id=str(lot.id),
        strategy=keys.get(lot.strategy_id),
        symbol=inst.symbol,
        exchange=inst.exchange,
        **venue(inst),
        currency=inst.currency,
        status=status,
        opened_at=lot.opened_at,
        closed_at=lot.closed_at,
        quantity=qty(p, lot.quantity),
        quantity_remaining=qty(p, lot.quantity_remaining),
        cost_basis=price(lot.cost_basis_per_unit, inst.currency),
        realized_pnl=money(p, lot.realized_pnl, inst.currency)
        if lot.realized_pnl is not None
        else None,
        open_fill_id=str(lot.open_fill_id),
        close_fill_ids=[str(x) for x in (lot.close_detail or {}).get("close_fill_ids", [])],
        wash_sale_flag=bool(lot.wash_sale_flag),
    )


def _lots(p: Principal):
    return (
        select(Lot, Instrument)
        .join(Instrument, Instrument.id == Lot.instrument_id)
        .where(Lot.portfolio_id.in_(p.portfolio_ids))
    )


def lots_page(
    session: Session,
    p: Principal,
    strategy_id: uuid.UUID | None = None,
    symbol: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> LotPage:
    if not p.portfolio_ids:
        return LotPage(items=[])
    n = clamp(limit)
    stmt = _symbol_filter(_lots(p), symbol)
    if strategy_id is not None:
        stmt = stmt.where(Lot.strategy_id == strategy_id)
    if status == "open":
        stmt = stmt.where(Lot.quantity_remaining > 0)
    elif status == "closed":
        stmt = stmt.where(Lot.quantity_remaining == 0)
    rows = session.execute(_page(stmt, Lot.opened_at, Lot.id, cursor, n)).all()
    rows, nxt = _cut(rows, n, lambda r: r[0].opened_at, lambda r: r[0].id)
    keys = strategy_keys(session)
    return LotPage(items=[_lot_row(p, lot, i, keys) for lot, i in rows], next_cursor=nxt)


def lots_by_ids(session: Session, p: Principal, ids) -> list[LotRow]:
    if not ids or not p.portfolio_ids:
        return []
    keys = strategy_keys(session)
    rows = session.execute(
        _lots(p).where(Lot.id.in_(list(ids))).order_by(Lot.opened_at, Lot.id)
    ).all()
    return [_lot_row(p, lot, i, keys) for lot, i in rows]


# ------------------------------------------------------------------------- decisions
def _decision_rows(session: Session, p: Principal, rows: list) -> list[DecisionRow]:
    keys = strategy_keys(session)
    ids = [d.id for d, _, _ in rows]
    orders: dict[Any, list[str]] = {}
    if ids:
        for oid, did in session.execute(
            select(Order.id, Order.decision_id)
            .where(Order.decision_id.in_(ids))
            .order_by(Order.placed_at)
        ):
            orders.setdefault(did, []).append(str(oid))
    out = []
    for d, inst, strategy_id in rows:
        checks = [c for c in (d.risk_checks or []) if isinstance(c, dict)]
        out.append(
            DecisionRow(
                id=str(d.id),
                created_at=d.created_at,
                strategy=keys.get(strategy_id),
                symbol=inst.symbol,
                exchange=inst.exchange,
                **venue(inst),
                currency=inst.currency,
                action=d.action,
                status=d.status,
                quantity=qty(p, d.quantity),
                notional=money(p, d.notional, inst.currency),
                reason=free_text(p, wording.reason(d.reason)),
                recorded_reason=free_text(p, d.reason),
                risk_checks=[
                    RiskCheckOut(
                        check=str(c.get("check", "?")),
                        passed=bool(c.get("passed", True)),
                        detail=free_text(p, str(c.get("detail") or "")),
                    )
                    for c in checks
                ],
                failed_checks=[
                    str(c.get("check", "?")) for c in checks if not c.get("passed", True)
                ],
                decided_by=d.decided_by_kind,
                signal_id=str(d.signal_id) if d.signal_id else None,
                order_ids=orders.get(d.id, []),
            )
        )
    return out


def _decisions(p: Principal):
    return (
        select(Decision, Instrument, Signal.strategy_id)
        .join(Instrument, Instrument.id == Decision.instrument_id)
        .outerjoin(Signal, Signal.id == Decision.signal_id)
        .where(Decision.portfolio_id.in_(p.portfolio_ids))
    )


def decisions_page(
    session: Session,
    p: Principal,
    strategy_id: uuid.UUID | None = None,
    symbol: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> DecisionPage:
    if not p.portfolio_ids:
        return DecisionPage(items=[])
    n = clamp(limit)
    stmt = _symbol_filter(_decisions(p), symbol)
    if strategy_id is not None:
        stmt = stmt.where(Signal.strategy_id == strategy_id)
    if status:
        stmt = stmt.where(Decision.status == status)
    rows = session.execute(_page(stmt, Decision.created_at, Decision.id, cursor, n)).all()
    rows, nxt = _cut(rows, n, lambda r: r[0].created_at, lambda r: r[0].id)
    return DecisionPage(items=_decision_rows(session, p, rows), next_cursor=nxt)


def decisions_by_ids(session: Session, p: Principal, ids) -> list[DecisionRow]:
    if not ids or not p.portfolio_ids:
        return []
    rows = session.execute(
        _decisions(p).where(Decision.id.in_(list(ids))).order_by(Decision.created_at, Decision.id)
    ).all()
    return _decision_rows(session, p, rows)
