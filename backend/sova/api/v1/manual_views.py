"""What the Manual page shows: the owner's own account at live prices, its waiting orders, its
trades and its value over time. Reads only; the account itself is `sova.execution.manual`.

A view is built in two steps so no database session is held while a price source answers:
`manual.symbols()` in one session, the quotes outside any, then `account_view` in another."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1 import rows
from sova.api.v1.access import Principal, money, price
from sova.api.v1.schemas import (
    ManualAccountOut,
    ManualHolding,
    ManualQuoteOut,
    ManualTrade,
    ManualTradePage,
    ManualValuePoint,
    ManualWaiting,
)
from sova.execution import manual
from sova.execution import portfolio as pf
from sova.execution.fx import FxCache
from sova.execution.intraday import market_tz
from sova.ingestion.marketdata.quotes import Quote, QuoteError
from sova.knowledge import calendar as mcal
from sova.models import Decision, Fill, Instrument, Lot, Order, PortfolioSnapshot
from sova.providers.broker.sim import FeeModel

ZERO = Decimal(0)
NOTE = "Traded by hand"  # the reason stored when the owner wrote none


def _plain(quantity: Decimal) -> str:
    return format(Decimal(quantity).normalize(), "f")


def _pct(now: Decimal, before: Decimal | None) -> float | None:
    return round(float((now / before - 1) * 100), 4) if before else None


def _note(decision: Decision) -> str:
    """The owner's own words, without what was appended later or the stand-in reason."""
    text = (decision.reason or "").split(" | ")[0]
    return "" if text == NOTE else text


def _next_open(market: str, now: datetime) -> datetime | None:
    try:
        return None if mcal.is_open(market, now) else mcal.next_open(market, now)
    except Exception:  # noqa: BLE001 - past the calendar: the screen just does not say when
        return None


def account_view(
    session: Session,
    p: Principal,
    found: Mapping[str, Quote | QuoteError],
    now: datetime | None = None,
) -> ManualAccountOut:
    now = now or datetime.now(UTC)
    default = money(p, manual.DEFAULT_AMOUNT, manual.BASE)
    book = manual.account(session)
    if book is None:
        return ManualAccountOut(open=False, as_of=now, default_amount=default)
    base = book.base_currency
    fx = FxCache(session, base, now)
    marks = pf.mark_positions(session, book, now, price_fn=manual.live_price(found), fx=fx)
    cash = manual.cash(session, book)
    paid = manual.paid_for(session, book)
    waiting = manual.working_orders(session, book)
    lots: dict[Any, list[Lot]] = {}
    for lot in session.execute(
        select(Lot).where(Lot.portfolio_id == book.id, Lot.quantity_remaining > 0)
    ).scalars():
        lots.setdefault(lot.instrument_id, []).append(lot)

    holdings, day_total, invested, unsold = [], ZERO, ZERO, ZERO
    day_known = False
    any_open = False
    for m in marks:
        inst, quote = m.instrument, found.get(m.instrument.symbol)
        live = isinstance(quote, Quote)
        market = manual.market_of(inst)
        is_open = mcal.is_open(market, now)
        any_open |= is_open
        day = _day_gain(lots.get(inst.id, []), quote, market) * m.fx if live else None
        if day is not None:
            day_total += day
            day_known = True
        cost = paid.get(inst.id, m.cost_ccy * m.fx)
        invested += m.value_base
        unsold += m.value_base - cost
        selling = manual.being_sold(waiting, inst.id)
        holdings.append(
            ManualHolding(
                symbol=inst.symbol,
                name=inst.name,
                exchange=inst.exchange,
                market=market,
                currency=inst.currency,
                quantity=_plain(m.quantity),
                sellable=_plain(max(m.quantity - selling, ZERO)),
                avg_cost=price(m.cost_ccy / m.quantity, inst.currency),
                price=price(m.mark, inst.currency),
                price_source="live"
                if live
                else ("last_close" if m.mark_source == "bar" else "cost"),
                price_at=quote.at if live else m.mark_ts,
                price_note="" if live else str(quote or "no live price"),
                market_open=is_open,
                change_pct=_pct(quote.price, quote.previous_close) if live else None,
                value=money(p, m.value_base, base),
                gain=money(p, m.value_base - cost, base),
                gain_pct=_pct(m.value_base, cost),
                day=money(p, day, base) if day is not None else None,
            )
        )
    holdings.sort(key=lambda h: -float(h.value.amount or 0))

    out_waiting = []
    for order, decision, inst in waiting:
        quote, market = found.get(inst.symbol), manual.market_of(inst)
        is_open = mcal.is_open(market, now)
        any_open |= is_open
        at = order.limit_price if order.order_type == "limit" else order.stop_price
        out_waiting.append(
            ManualWaiting(
                id=str(order.id),
                placed_at=order.placed_at,
                symbol=inst.symbol,
                name=inst.name,
                currency=inst.currency,
                side=order.side,
                order_type=order.order_type,
                quantity=_plain(order.quantity),
                at=price(at, inst.currency) if at else None,
                price=price(quote.price, inst.currency) if isinstance(quote, Quote) else None,
                reserved=money(p, decision.notional, base) if order.side == "buy" else None,
                market_open=is_open,
                opens_at=_next_open(market, now),
                note=_note(decision),
            )
        )
    value = cash + invested
    started = Decimal(book.initial_capital)
    return ManualAccountOut(
        open=True,
        as_of=now,
        default_amount=default,
        opened_at=book.created_at,
        started_with=money(p, started, base),
        value=money(p, value, base),
        cash=money(p, cash, base),
        free_cash=money(p, cash - manual.spoken_for(waiting), base),
        invested=money(p, invested, base),
        gain=money(p, value - started, base),
        gain_pct=_pct(value, started),
        day=money(p, day_total, base) if day_known else None,
        realized=money(p, value - started - unsold, base),
        holdings=holdings,
        waiting=out_waiting,
        any_market_open=any_open,
        notes=[f"{h.symbol}: {h.price_note}" for h in holdings if h.price_note],
    )


def _day_gain(lots: list[Lot], quote: Quote, market: str) -> Decimal:
    """The quote's own session, for the shares still held: from the previous close, or from
    the price paid for shares bought in that session. In the instrument's currency."""
    zone = market_tz(market)
    session_day = quote.at.astimezone(zone).date()
    total = ZERO
    for lot in lots:
        bought_in_it = lot.opened_at.astimezone(zone).date() >= session_day
        start = Decimal(lot.cost_basis_per_unit) if bought_in_it else quote.previous_close
        if start is not None:
            total += Decimal(lot.quantity_remaining) * (quote.price - start)
    return total


def quote_view(
    session: Session, p: Principal, quote: Quote, now: datetime | None = None
) -> ManualQuoteOut:
    """The order ticket's facts for one symbol. Raises ManualError when the account is not
    open."""
    now = now or datetime.now(UTC)
    book = manual.account(session)
    if book is None:
        raise manual.ManualError("the manual account is not open yet")
    inst = manual.find_instrument(session, book, quote.symbol)
    quote = manual.completed(quote, inst)
    reason = manual.why_not(quote)
    rate, _ = FxCache(session, book.base_currency, now).rate(quote.currency)
    if reason is None and rate is None:
        reason = f"there is no {quote.currency} exchange rate right now"
    market = mcal.market_for(quote.symbol, quote.asset_class or "", quote.exchange or "")
    waiting = manual.working_orders(session, book)
    have = manual.held(session, book, inst.id) if inst else ZERO
    selling = manual.being_sold(waiting, inst.id) if inst else ZERO
    kind, venue = manual.fee_kind(quote)
    fees = FeeModel()
    schedule = fees.schedules.get(f"{kind}@{venue}") or fees.schedules.get(kind, fees.default)
    is_open = reason is None and mcal.is_open(market, now)
    return ManualQuoteOut(
        symbol=quote.symbol,
        name=quote.name,
        exchange=quote.exchange,
        currency=quote.currency,
        asset_class=quote.asset_class,
        price=price(quote.price, quote.currency),
        price_at=quote.at,
        source=quote.source,
        change_pct=_pct(quote.price, quote.previous_close),
        market_open=is_open,
        opens_at=_next_open(market, now) if reason is None else None,
        tradable=reason is None,
        reason=reason or "",
        stale=(manual.price_age_problem(quote, now) or "") if is_open else "",
        step=_plain(manual.step_of(quote)),
        rate=float(rate) if rate is not None else None,
        fee_bps=float(schedule.bps),
        fee_fixed=float(schedule.per_order),
        held=_plain(have),
        sellable=_plain(max(have - selling, ZERO)),
        free_cash=money(
            p, manual.cash(session, book) - manual.spoken_for(waiting), book.base_currency
        ),
    )


def trades(
    session: Session, p: Principal, cursor: str | None = None, limit: int | None = None
) -> ManualTradePage:
    """Every fill of the account, newest first."""
    book = manual.account(session)
    if book is None:
        return ManualTradePage(items=[])
    n = rows.clamp(limit)
    stmt = (
        select(Fill, Order, Decision, Instrument)
        .join(Order, Order.id == Fill.order_id)
        .join(Decision, Decision.id == Order.decision_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .where(Order.portfolio_id == book.id)
    )
    found = session.execute(rows._page(stmt, Fill.filled_at, Fill.id, cursor, n)).all()
    found, following = rows._cut(found, n, lambda r: r[0].filled_at, lambda r: r[0].id)
    gains = _gains(session, book.id, {i.id for _, o, _, i in found if o.side == "sell"})
    items = []
    for fill, order, decision, inst in found:
        gain = gains.get(str(fill.id)) if order.side == "sell" else None
        items.append(
            ManualTrade(
                id=str(fill.id),
                at=fill.filled_at,
                symbol=inst.symbol,
                name=inst.name,
                market=manual.market_of(inst),
                currency=inst.currency,
                side=order.side,
                order_type=order.order_type,
                quantity=_plain(fill.quantity),
                price=price(fill.price, inst.currency),
                amount=money(p, Decimal(fill.quantity) * Decimal(fill.price), inst.currency),
                fee=money(p, fill.fee, inst.currency),
                gain=money(p, gain, inst.currency) if gain is not None else None,
                note=_note(decision),
            )
        )
    return ManualTradePage(items=items, next_cursor=following)


def _gains(session: Session, portfolio_id: Any, instruments: set) -> dict[str, Decimal]:
    """Fill id of a sell -> what it made, from the lots it closed."""
    out: dict[str, Decimal] = {}
    if not instruments:
        return out
    for detail in session.execute(
        select(Lot.close_detail).where(
            Lot.portfolio_id == portfolio_id,
            Lot.instrument_id.in_(instruments),
            Lot.realized_pnl.is_not(None),
        )
    ).scalars():
        for close in (detail or {}).get("closes", []):
            key = str(close["fill_id"])
            out[key] = out.get(key, ZERO) + Decimal(close["pnl"])
    return out


def values(session: Session, p: Principal) -> list[ManualValuePoint]:
    """The stored daily totals, oldest first."""
    book = manual.account(session)
    if book is None:
        return []
    return [
        ManualValuePoint(at=ts, value=money(p, equity, book.base_currency))
        for ts, equity in session.execute(
            select(PortfolioSnapshot.ts, PortfolioSnapshot.equity)
            .where(PortfolioSnapshot.portfolio_id == book.id)
            .order_by(PortfolioSnapshot.ts)
        )
    ]
