"""The owner's manual account: a second paper portfolio that only the owner trades, by hand, at
live prices (owner, 2026-12-29).

Why its own portfolio and not a strategy of the main book. The owner wants no price history
kept for what they pick, and the main book cannot value a name without stored bars: its daily
loss check fails closed on one, and that check guards every strategy, so a single manual
holding would stop them all. Apart, neither can touch the other's cash, limits or figures.
The strategies' engine, allocator, risk engine and jobs all work on `paper-main`; nothing here
is reachable from them, and `sova.api.v1.access` leaves this portfolio out of what a principal
reads, so no fund figure includes it.

Cash is what each trade really moved, at the exchange rate of that moment (`cash`); the main
book restates foreign flows at today's rate, which here could show money that is not there.

What is stored: the trade (order, fill with the live price, fee, tax lots, position), one
total account value a day, and the name of the instrument. What is not: prices. An instrument
bought here that Sova did not know is written with `is_active = False`, which keeps every
bar, news and universe job away from it.

Orders. `market` fills at once at the live price while the exchange is open, else it waits for
the open. `limit` and `stop` wait for their price. The worker looks at waiting orders once a
minute (`manual.orders`); a price touched and left between two looks is missed. Fills are at
the live price itself: no slippage is added, the usual fees are (crypto 0.25 %, NSE charges).
Long only, and paper only: every order passes the same broker gate and the same
`orders.mode = 'paper'` CHECK as the rest (ADR-0005).

A model never reaches this module: it is in no tool registry, and only an admin's own request
calls it (`sova.api.v1.manual_routes`).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from sova.execution import portfolio as pf
from sova.execution.fx import FxCache, FxRateMissing
from sova.ingestion.marketdata.quotes import Quote, QuoteError, known
from sova.knowledge import calendar as mcal
from sova.models import (
    Decision,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    PortfolioSnapshot,
    Position,
)
from sova.providers.broker.sim import FeeModel, SimulatedPaperBroker
from sova.services import audit

log = logging.getLogger("sova.execution.manual")

NAME = "manual"
BASE = "USD"
ACTOR = "execution.manual"
DEFAULT_AMOUNT = Decimal("10000")
MIN_AMOUNT, MAX_AMOUNT = Decimal("100"), Decimal("10000000")
# While a market is open, a last trade older than this is not a live price: a halted or
# hardly traded name, or yesterday's close in the first seconds of a session.
MAX_PRICE_AGE = timedelta(minutes=30)
# How far the price may have moved from the one on the screen before the owner is asked again.
MOVED_PCT = Decimal("1")
ORDER_TYPES = ("market", "limit", "stop")
WORKING = "new"  # waiting for the open or for its price
WHOLE, FOUR, EIGHT = Decimal(1), Decimal("0.0001"), Decimal("0.00000001")
ZERO = Decimal(0)
CENT = Decimal("0.01")


class ManualError(ValueError):
    """The order cannot be taken. The message is a sentence for the owner."""


class NotNow(ManualError):
    """Refused because something moved (the price, the account): look again and resend."""


@dataclass(frozen=True)
class Ticket:
    """What the owner asked for. Exactly one of `quantity` and `amount`; `amount` is in the
    account's currency and, for a buy, includes the fee."""

    symbol: str
    side: str  # 'buy' | 'sell'
    order_type: str = "market"
    quantity: Decimal | None = None
    amount: Decimal | None = None
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    shown_price: Decimal | None = None  # the price on the screen when Buy was pressed
    note: str = ""


# ------------------------------------------------------------------------------ account
def account(session: Session) -> Portfolio | None:
    return session.execute(
        select(Portfolio)
        .where(Portfolio.name == NAME, Portfolio.is_active.is_(True), Portfolio.mode == "paper")
        .order_by(Portfolio.created_at)
        .limit(1)
    ).scalar_one_or_none()


def _lock(session: Session) -> None:
    """One writer at a time on this account, across processes, until the transaction ends:
    the owner's click and the worker's minute check must not both spend the same cash or
    fill the same order."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('sova.manual'))"))


def _required(session: Session) -> Portfolio:
    found = account(session)
    if found is None:
        raise ManualError("the manual account is not open yet")
    return found


def open_account(
    session: Session, owner_id: uuid.UUID, amount: Decimal, now: datetime | None = None
) -> Portfolio:
    """Create the account with its paper money. New money: nothing is taken from the main
    book, so no strategy's share changes."""
    now = now or datetime.now(UTC)
    amount = Decimal(amount).quantize(CENT)
    if not MIN_AMOUNT <= amount <= MAX_AMOUNT:
        raise ManualError(f"the starting amount must be {MIN_AMOUNT:,} to {MAX_AMOUNT:,} {BASE}")
    _lock(session)
    if account(session) is not None:
        raise NotNow("the manual account is already open")
    row = Portfolio(
        owner_id=owner_id,
        name=NAME,
        base_currency=BASE,
        mode="paper",
        initial_capital=amount,
        reserved_capital=ZERO,
    )
    session.add(row)
    session.flush()
    _store_value(session, row, amount, amount, now, opened=True)
    return row


# ------------------------------------------------------------------------- instruments
def market_of(inst: Instrument) -> str:
    return mcal.market_for(inst.symbol, inst.asset_class, inst.exchange or "")


def find_instrument(session: Session, book: Portfolio, symbol: str) -> Instrument | None:
    """The row Sova already has for a symbol: the one this account holds or has an order on,
    else the one the fund tracks, else one this account created before. What is held comes
    first so that a second row for the symbol can never hide a holding."""
    mine = Instrument.id.in_(_in_play(book))
    return session.execute(
        select(Instrument)
        .where(Instrument.symbol == symbol)
        .order_by(mine.desc(), Instrument.is_active.desc(), Instrument.exchange.desc())
        .limit(1)
    ).scalar_one_or_none()


def _in_play(book: Portfolio):
    """Instrument ids this account holds or has a waiting order on."""
    return (
        select(Position.instrument_id)
        .where(Position.portfolio_id == book.id, Position.quantity > 0)
        .union(
            select(Order.instrument_id).where(
                Order.portfolio_id == book.id, Order.status == WORKING
            )
        )
    )


def completed(quote: Quote, inst: Instrument | None) -> Quote:
    """The quote with name, exchange and kind from the row when the source gave none."""
    if inst is None:
        return quote
    return known(
        quote,
        name=inst.name,
        exchange=inst.exchange or None,
        asset_class=inst.asset_class,
        currency=inst.currency,
    )


def why_not(quote: Quote) -> str | None:
    """Why this symbol cannot be traded here, or None."""
    if quote.asset_class == "crypto":
        return None if quote.symbol.endswith("-USD") else "only coins priced in USD can be traded"
    if quote.asset_class not in ("equity", "etf"):
        return "only stocks, funds and crypto can be traded: no indexes, futures or currencies"
    if quote.exchange in (None, ""):
        return "Sova has no trading hours for this exchange: only US and Indian ones, and crypto"
    expected = "INR" if quote.exchange in ("NSE", "BSE") else "USD"
    if quote.currency != expected:
        return f"it is priced in {quote.currency or 'an unknown currency'}, not {expected}"
    return None


def _instrument_for(session: Session, quote: Quote, inst: Instrument | None) -> Instrument:
    if inst is not None:
        return inst
    row = Instrument(
        symbol=quote.symbol,
        exchange=quote.exchange,
        asset_class=quote.asset_class,
        currency=quote.currency,
        name=quote.name,
        meta={"manual_only": True},
        is_active=False,  # no bars, no news, no universe: see the module text
    )
    session.add(row)
    session.flush()
    return row


def step_of(quote_or_inst: Quote | Instrument) -> Decimal:
    """The smallest part of a share that can be traded: whole shares in India, 0.0001 of a
    US share, eight places of a coin."""
    if quote_or_inst.asset_class == "crypto":
        return EIGHT
    return WHOLE if quote_or_inst.exchange in ("NSE", "BSE") else FOUR


def fee_kind(what: Quote | Instrument) -> tuple[str, str]:
    """(kind, exchange) for the fee schedule and the broker. Read off the instrument, not
    guessed from the ticker: S-USD does not look like a coin. A fund pays what a stock does."""
    if what.asset_class == "crypto":
        return "crypto", ""
    return "equity", what.exchange if what.exchange in ("NSE", "BSE") else ""


def fee_of(what: Quote | Instrument, quantity: Decimal, price: Decimal) -> Decimal:
    """What the paper broker will charge, in the instrument's currency."""
    kind, exchange = fee_kind(what)
    return FeeModel().fee(kind, quantity, price, exchange=exchange) if quantity > 0 else ZERO


def _shares(value: Decimal, step: Decimal) -> Decimal:
    return max(value, ZERO).quantize(step, rounding=ROUND_DOWN)


def _affordable(what: Quote | Instrument, money: Decimal, price: Decimal) -> Decimal:
    """The most that `money` (instrument currency) buys at `price`, fee included."""
    step = step_of(what)
    quantity = _shares((money - fee_of(what, _shares(money / price, step), price)) / price, step)
    while quantity > 0 and quantity * price + fee_of(what, quantity, price) > money:
        quantity -= step
    return max(quantity, ZERO)


# --------------------------------------------------------------------------- the ledger
def working_orders(session: Session, book: Portfolio) -> list[tuple[Order, Decision, Instrument]]:
    return [
        (o, d, i)
        for o, d, i in session.execute(
            select(Order, Decision, Instrument)
            .join(Decision, Decision.id == Order.decision_id)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(Order.portfolio_id == book.id, Order.status == WORKING)
            .order_by(Order.placed_at, Order.id)
        ).all()
    ]


def symbols(session: Session) -> list[str]:
    """What a live view of the account needs prices for: holdings and waiting orders."""
    book = account(session)
    if book is None:
        return []
    return list(
        session.execute(
            select(Instrument.symbol)
            .where(Instrument.id.in_(_in_play(book)))
            .distinct()
            .order_by(Instrument.symbol)
        ).scalars()
    )


def cash(session: Session, book: Portfolio) -> Decimal:
    """What is left of the starting amount after every trade, each at the exchange rate it was
    made at: `Decision.notional` of a filled order is the money it moved (`_fill`)."""
    total = Decimal(book.initial_capital)
    for side, moved in session.execute(
        select(Order.side, func.sum(Decision.notional))
        .join(Decision, Decision.id == Order.decision_id)
        .where(Order.portfolio_id == book.id, Order.status == "filled")
        .group_by(Order.side)
    ):
        total += -Decimal(moved or 0) if side == "buy" else Decimal(moved or 0)
    return pf._money(total)


def paid_for(session: Session, book: Portfolio) -> dict[Any, Decimal]:
    """Instrument id -> what the shares still held cost, without fees, in the account's
    currency at the rates they were bought at. So a holding's gain includes the currency's."""
    out: dict[Any, Decimal] = {}
    for lot, fill, moved, currency in session.execute(
        select(Lot, Fill, Decision.notional, Instrument.currency)
        .join(Fill, Fill.id == Lot.open_fill_id)
        .join(Order, Order.id == Fill.order_id)
        .join(Decision, Decision.id == Order.decision_id)
        .join(Instrument, Instrument.id == Lot.instrument_id)
        .where(Lot.portfolio_id == book.id, Lot.quantity_remaining > 0)
    ):
        native = Decimal(fill.quantity) * Decimal(fill.price) + Decimal(fill.fee)
        rate = Decimal(1) if currency == book.base_currency else Decimal(moved) / native
        cost = Decimal(lot.quantity_remaining) * Decimal(lot.cost_basis_per_unit) * rate
        out[lot.instrument_id] = out.get(lot.instrument_id, ZERO) + cost
    return out


def spoken_for(rows: list[tuple[Order, Decision, Instrument]]) -> Decimal:
    """Cash the waiting buys will need, in the account's currency."""
    return sum((Decimal(d.notional or 0) for o, d, _ in rows if o.side == "buy"), ZERO)


def being_sold(rows: list[tuple[Order, Decision, Instrument]], instrument_id: Any) -> Decimal:
    return sum(
        (Decimal(o.quantity) for o, _, i in rows if o.side == "sell" and i.id == instrument_id),
        ZERO,
    )


def held(session: Session, book: Portfolio, instrument_id: Any) -> Decimal:
    position = pf.get_position(session, book.id, None, instrument_id)
    return Decimal(position.quantity) if position is not None else ZERO


def price_age_problem(quote: Quote, now: datetime) -> str | None:
    """Why this price is too old to trade on while its market is open, or None."""
    age = now - quote.at
    if age <= MAX_PRICE_AGE:
        return None
    minutes = int(age.total_seconds() // 60)
    ago = f"{minutes} minutes" if minutes < 120 else f"{minutes // 60} hours"
    return f"{quote.symbol} last traded {ago} ago, so there is no live price to trade at"


def _engine(session: Session, book: Portfolio, inst: Instrument):
    """The shared engine's own fill path (fill, tax lots, position, audit rows), on this
    portfolio, at exactly the price it is handed."""
    from sova.execution.engine import ExecutionEngine

    broker = SimulatedPaperBroker(
        price_fn=lambda _symbol: None, slippage_bps=ZERO, classify_fn=lambda _s: fee_kind(inst)
    )
    return ExecutionEngine(
        session,
        broker,
        risk_engine=None,
        portfolio=book,
        use_allocator=False,
        write_snapshot=False,
    )


def _fill(
    session: Session,
    book: Portfolio,
    order: Order,
    decision: Decision,
    inst: Instrument,
    quote: Quote,
    now: datetime,
) -> None:
    from sova.execution.engine import RunReport

    rate, _ = FxCache(session, book.base_currency, now).require(inst.currency)
    report = RunReport(strategy_key=NAME, portfolio_id=book.id)
    _engine(session, book, inst)._submit(
        order, decision, inst, now, report, defer=False, reference=(quote.price, now)
    )
    if order.status != "filled":  # the paper broker refuses only what was checked before
        raise ManualError(f"the paper broker did not fill it: {decision.reason}"[:300])
    fill = session.execute(select(Fill).where(Fill.order_id == order.id)).scalar_one()
    value, fee = Decimal(fill.quantity) * Decimal(fill.price), Decimal(fill.fee)
    # The money this trade moved, at this moment's rate: what `cash` adds up.
    decision.quantity = fill.quantity
    decision.notional = pf._money((value + fee if order.side == "buy" else value - fee) * rate)
    session.flush()


def _priced(quote: Quote) -> dict[str, Any]:
    """The live price a trade was made at, in words, kept on the decision."""
    return {
        "check": "live_price",
        "passed": True,
        "detail": f"{quote.symbol} {quote.price} {quote.currency} traded at "
        f"{quote.at.isoformat(timespec='seconds')}, read from {quote.source}",
    }


# ------------------------------------------------------------------------------- orders
def _checked(ticket: Ticket) -> Ticket:
    if ticket.side not in ("buy", "sell"):
        raise ManualError("an order is a buy or a sell")
    if ticket.order_type not in ORDER_TYPES:
        raise ManualError("an order is at market, at a limit or at a stop")
    if (ticket.quantity is None) == (ticket.amount is None):
        raise ManualError("give a number of shares or an amount of money, not both")
    if ticket.order_type == "limit" and not ticket.limit_price:
        raise ManualError("a limit order needs its limit price")
    if ticket.order_type == "stop" and not ticket.stop_price:
        raise ManualError("a stop order needs its stop price")
    return ticket


def _triggered(order_type: str, side: str, at: Decimal | None, price: Decimal) -> bool:
    """Whether an order may trade at `price`: a limit at its price or better, a stop once the
    price has gone through it."""
    if order_type == "market" or at is None:
        return True
    below = (order_type == "limit") == (side == "buy")
    return price <= at if below else price >= at


def place(
    session: Session,
    actor_id: str,
    ticket: Ticket,
    quote: Quote,
    now: datetime | None = None,
) -> tuple[Order, Decision, Instrument, int]:
    """Take one order: fill it now when the market is open and the price allows, else leave
    it waiting. Returns the order, its decision, the instrument and the audit id. Nothing is
    written when it is refused (ManualError)."""
    now = now or datetime.now(UTC)
    ticket = _checked(ticket)
    _lock(session)
    book = _required(session)
    inst = find_instrument(session, book, quote.symbol)
    if inst is not None and quote.currency and quote.currency != inst.currency:
        raise ManualError(
            f"{quote.symbol} is quoted in {quote.currency} but recorded in {inst.currency}"
        )
    quote = completed(quote, inst)
    if reason := why_not(quote):
        raise ManualError(f"{quote.symbol} cannot be traded here: {reason}")
    try:
        rate, _ = FxCache(session, book.base_currency, now).require(quote.currency)
    except FxRateMissing as exc:
        raise ManualError(f"there is no {exc.ccy} exchange rate right now") from exc
    money = cash(session, book)

    is_open = mcal.is_open(
        mcal.market_for(quote.symbol, quote.asset_class, quote.exchange or ""), now
    )
    stale = price_age_problem(quote, now) if is_open else None
    if stale and ticket.order_type == "market":
        raise NotNow(stale)
    at = {"limit": ticket.limit_price, "stop": ticket.stop_price}.get(ticket.order_type)
    # An order at its own price needs no live one to be taken; it waits until there is.
    fills_now = (
        is_open and not stale and _triggered(ticket.order_type, ticket.side, at, quote.price)
    )
    if ticket.order_type == "stop" and _triggered("stop", ticket.side, at, quote.price):
        raise ManualError(
            f"the price is {quote.price} {quote.currency}, already past a stop at {at}; "
            f"use a market order to {ticket.side} now"
        )
    if fills_now and ticket.order_type == "market" and ticket.shown_price:
        moved = abs(quote.price / ticket.shown_price - 1) * 100
        if moved > MOVED_PCT:
            raise NotNow(
                f"the price moved from {ticket.shown_price} to {quote.price} {quote.currency} "
                "while you were deciding"
            )

    # A waiting order is sized and reserved at its own price; one that trades now, at today's.
    price = quote.price if fills_now or at is None else at
    step = step_of(quote)
    waiting = working_orders(session, book)
    free_cash = money - spoken_for(waiting)
    have = held(session, book, inst.id) if inst is not None else ZERO
    selling = being_sold(waiting, inst.id) if inst is not None else ZERO
    if ticket.quantity is not None:
        quantity = Decimal(ticket.quantity)
        # All that is left may always be sold: a split can leave a part no step matches.
        everything = ticket.side == "sell" and quantity == have - selling
        if quantity != _shares(quantity, step) and not everything:
            unit = "whole shares" if step == WHOLE else f"steps of {step.normalize():f}"
            raise ManualError(f"{quote.symbol} trades in {unit}")
    elif ticket.side == "buy":
        quantity = _affordable(quote, Decimal(ticket.amount) / rate, price)
    else:
        quantity = _shares(Decimal(ticket.amount) / rate / price, step)
    if quantity <= 0:
        raise ManualError(f"that is less than the smallest order of {quote.symbol}")
    fee = fee_of(quote, quantity, price)
    value = pf._money(quantity * price * rate)
    if ticket.side == "buy":
        cost = pf._money((quantity * price + fee) * rate)
        if cost > free_cash:
            tied = " after your waiting buys" if free_cash < money else ""
            raise ManualError(
                f"it costs {cost:,.2f} {book.base_currency} with fees and you have "
                f"{free_cash:,.2f}{tied}"
            )
        enough = f"cost {cost} of {free_cash} {book.base_currency} free"
        reserve = cost
    else:
        if quantity > have - selling:
            tied = f", and {selling.normalize():f} already in waiting sells" if selling else ""
            raise ManualError(
                f"you hold {have.normalize():f} {quote.symbol}{tied}; "
                f"you cannot sell {quantity.normalize():f}"
            )
        enough = f"sells {quantity} of {have} held"
        reserve = value

    inst = _instrument_for(session, quote, inst)
    checked = {"check": "enough", "passed": True, "detail": enough}
    if ticket.side == "buy" and ticket.amount is not None:
        checked["amount"] = str(ticket.amount)  # what `_fit` keeps to when it fills later
    decision = Decision(
        portfolio_id=book.id,
        instrument_id=inst.id,
        decided_by_kind="user",
        decided_by_id=actor_id,
        action=ticket.side,
        quantity=quantity,
        notional=reserve,
        reason=ticket.note.strip() or "Traded by hand",
        risk_checks=[_priced(quote), checked],
        status="approved",
        resolved_at=now,
    )
    session.add(decision)
    session.flush()
    order = Order(
        decision_id=decision.id,
        portfolio_id=book.id,
        strategy_id=None,  # no strategy: the owner's own trade
        instrument_id=inst.id,
        side=ticket.side,
        order_type=ticket.order_type,
        quantity=quantity,
        limit_price=ticket.limit_price if ticket.order_type == "limit" else None,
        stop_price=ticket.stop_price if ticket.order_type == "stop" else None,
        mode="paper",
        broker="sim",
        status=WORKING,
        placed_at=now,
    )
    session.add(order)
    session.flush()
    entry = audit.record(
        session,
        "user",
        "manual.order_placed",
        actor_id=actor_id,
        object_type="order",
        object_id=str(order.id),
        after={
            "symbol": inst.symbol,
            "side": order.side,
            "order_type": order.order_type,
            "quantity": str(quantity),
            "live_price": str(quote.price),
            "limit_price": str(order.limit_price) if order.limit_price else None,
            "stop_price": str(order.stop_price) if order.stop_price else None,
        },
        context={"via": "api", "portfolio_id": str(book.id), "note": ticket.note.strip()},
    )
    session.flush()
    if fills_now:
        _fill(session, book, order, decision, inst, quote, now)
    return order, decision, inst, entry.id


def cancel(session: Session, actor_id: str, order_id: str, now: datetime | None = None) -> int:
    """Take back a waiting order. Returns the audit id."""
    now = now or datetime.now(UTC)
    _lock(session)
    book = _required(session)
    try:
        ident = uuid.UUID(order_id)
    except ValueError as exc:
        raise LookupError("no such order") from exc
    order = session.execute(
        select(Order).where(Order.id == ident, Order.portfolio_id == book.id)
    ).scalar_one_or_none()
    if order is None:
        raise LookupError("no such order")
    if order.status != WORKING:
        raise NotNow(f"this order is already {order.status}")
    return _cancel(session, order, "cancelled by the owner", now, "user", actor_id)


def _cancel(
    session: Session, order: Order, why: str, now: datetime, actor_kind: str, actor_id: str
) -> int:
    order.status = "cancelled"
    order.updated_at = now
    decision = session.get(Decision, order.decision_id)
    decision.reason = f"{decision.reason} | {why}"
    entry = audit.record(
        session,
        actor_kind,
        "manual.order_cancelled",
        actor_id=actor_id,
        object_type="order",
        object_id=str(order.id),
        before={"status": WORKING},
        after={"status": "cancelled", "reason": why},
        context={"portfolio_id": str(order.portfolio_id)},
    )
    session.flush()
    return entry.id


# ------------------------------------------------------------------- the worker's checks
def due_symbols(session: Session, now: datetime | None = None) -> list[str]:
    """Symbols of waiting orders whose market is open now: all the minute check asks about."""
    now = now or datetime.now(UTC)
    book = account(session)
    if book is None:
        return []
    return sorted(
        {
            inst.symbol
            for _, _, inst in working_orders(session, book)
            if mcal.is_open(market_of(inst), now)
        }
    )


def _fit(
    session: Session,
    book: Portfolio,
    order: Order,
    decision: Decision,
    inst: Instrument,
    quote: Quote,
    now: datetime,
) -> str | None:
    """Size a waiting order for the price it now meets. A buy given as an amount spends that
    amount; one given in shares keeps its shares while they can be paid for. Neither touches
    the cash other waiting buys hold. Returns why it cannot be done at all."""
    quantity = Decimal(order.quantity)
    if order.side == "sell":
        fits = min(quantity, held(session, book, inst.id))
        nothing = "nothing is left to sell"
    else:
        rate, _ = FxCache(session, book.base_currency, now).require(inst.currency)
        others = [row for row in working_orders(session, book) if row[0].id != order.id]
        money = (cash(session, book) - spoken_for(others)) / rate
        amount = next((c["amount"] for c in decision.risk_checks or [] if "amount" in c), None)
        cost = quantity * quote.price + fee_of(inst, quantity, quote.price)
        if amount is not None:
            fits = _affordable(inst, min(money, Decimal(amount) / rate), quote.price)
        else:
            fits = quantity if cost <= money else _affordable(inst, money, quote.price)
        nothing = f"there is not enough cash at {quote.price} {inst.currency}"
    if fits <= 0:
        return nothing
    if fits != quantity:
        audit.record(
            session,
            "system",
            "manual.order_resized",
            actor_id=ACTOR,
            object_type="order",
            object_id=str(order.id),
            before={"quantity": str(quantity)},
            after={"quantity": str(fits), "live_price": str(quote.price)},
            context={"portfolio_id": str(book.id)},
        )
        order.quantity = fits
    return None


def work_orders(
    session: Session, found: Mapping[str, Quote | QuoteError], now: datetime | None = None
) -> dict[str, Any]:
    """Fill every waiting order whose market is open and whose price has come, at the live
    prices in `found`. An order without a usable price keeps waiting. Each order is its own
    savepoint, so one that fails leaves the others' fills in place."""
    now = now or datetime.now(UTC)
    _lock(session)
    book = account(session)
    out: dict[str, Any] = {"filled": [], "cancelled": [], "errors": {}}
    if book is None:
        return out
    for order, decision, inst in working_orders(session, book):
        quote = found.get(inst.symbol)
        if not isinstance(quote, Quote) or not mcal.is_open(market_of(inst), now):
            continue
        if price_age_problem(quote, now) is not None:
            continue
        at = order.limit_price if order.order_type == "limit" else order.stop_price
        if not _triggered(order.order_type, order.side, at, quote.price):
            continue
        what = f"{order.side} {inst.symbol}"
        try:
            with session.begin_nested():
                if why := _fit(session, book, order, decision, inst, quote, now):
                    _cancel(session, order, why, now, "system", ACTOR)
                    out["cancelled"].append(f"{what}: {why}")
                    continue
                decision.risk_checks = [*(decision.risk_checks or []), _priced(quote)]
                _fill(session, book, order, decision, inst, quote, now)
            out["filled"].append(f"{what} {order.quantity.normalize():f} at {quote.price}")
        except Exception as exc:  # noqa: BLE001 - reported by the job; the order stays waiting
            log.exception("manual order %s failed", order.id)
            out["errors"][str(order.id)] = f"{type(exc).__name__}: {exc}"[:200]
    return out


# ------------------------------------------------------------------------ account value
def live_price(found: Mapping[str, Quote | QuoteError]):
    """`price_fn` for the ledger: the live price, or None where there is none."""

    def price(symbol: str) -> Decimal | None:
        quote = found.get(symbol)
        return quote.price if isinstance(quote, Quote) else None

    return price


def _store_value(
    session: Session,
    book: Portfolio,
    value: Decimal,
    cash: Decimal,
    now: datetime,
    opened: bool = False,
) -> None:
    """One total for the value chart. No symbol and no price goes with it."""
    session.add(
        PortfolioSnapshot(
            portfolio_id=book.id,
            ts=now,
            equity=pf._money(value),
            cash=pf._money(cash),
            exposure={"base_currency": book.base_currency, "opened": opened},
            positions={},
        )
    )
    session.flush()


def store_daily_value(
    session: Session, found: Mapping[str, Quote | QuoteError], now: datetime | None = None
) -> dict[str, Any]:
    """The day's account value, once per UTC day. Not written while any holding has no live
    price: a holding carried at cost would leave a false step in the chart for good."""
    now = now or datetime.now(UTC)
    _lock(session)
    book = account(session)
    if book is None:
        return {"skipped": "the manual account is not open"}
    day = datetime.combine(now.astimezone(UTC).date(), time.min, tzinfo=UTC)
    done = session.execute(
        select(func.count())
        .select_from(PortfolioSnapshot)
        .where(
            PortfolioSnapshot.portfolio_id == book.id,
            PortfolioSnapshot.ts >= day,
            PortfolioSnapshot.exposure["opened"].astext != "true",
        )
    ).scalar_one()
    if done:
        return {"skipped": "today's value is already stored"}
    marks = pf.mark_positions(session, book, now, price_fn=live_price(found))
    missing = sorted(m.instrument.symbol for m in marks if m.mark_source != "price_fn")
    if missing:
        return {"skipped": f"no live price for {', '.join(missing)[:200]}"}
    money = cash(session, book)
    value = money + sum((m.value_base for m in marks), ZERO)
    _store_value(session, book, value, money, now)
    return {"stored": True}
