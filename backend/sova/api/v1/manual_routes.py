"""Routes of the owner's manual account (`/api/v1/manual`).

ORDER ENTRY LIVES HERE AND NOWHERE ELSE. The P5 plan kept it out of the API altogether; the
owner asked for it on 2026-12-29 for this one account. The bounds:
- `Admin` to read and `AdminWrite` to trade: an invited user, and an admin previewing one,
  get 403. The account is in nobody's `portfolio_ids`, so no other route shows it.
- Only the `manual` paper portfolio: `manual.place` takes no portfolio and no strategy, so a
  request cannot name the fund's. Orders are paper by the broker gate and the database CHECK
  (ADR-0005).
- In no tool registry: chat, MCP clients and agents can neither call nor propose any of it.
- Every write needs an Idempotency-Key and leaves an audit row.

A price is fetched before the database session opens, never inside it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query
from sqlalchemy.orm import Session

from sova.api.v1 import controls, rows
from sova.api.v1 import manual_views as views
from sova.api.v1.access import Admin, AdminWrite, Principal
from sova.api.v1.schemas import (
    ManualAccountOut,
    ManualCancelBody,
    ManualOpenBody,
    ManualOrderBody,
    ManualQuoteOut,
    ManualTradePage,
    ManualValuePoint,
    MutationResult,
)
from sova.db import session_scope
from sova.execution import manual
from sova.execution.fx import FxRateMissing
from sova.ingestion.marketdata.quotes import QuoteError, UnknownSymbol, quotes
from sova.services import audit

router = APIRouter()
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


@contextmanager
def _session() -> Iterator[Session]:
    """One short session; what the account refuses becomes a plain answer."""
    with session_scope() as session:
        try:
            yield session
        except manual.NotNow as exc:
            raise HTTPException(status_code=409, detail=f"manual: {exc}") from exc
        except manual.ManualError as exc:
            raise HTTPException(status_code=422, detail=f"manual: {exc}") from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=f"manual: {exc}") from exc
        except rows.BadCursor as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FxRateMissing as exc:
            raise HTTPException(
                status_code=503, detail=f"there is no {exc.ccy} exchange rate right now"
            ) from exc


def _quote(symbol: str, fresh: bool = False):
    """The live price. A source that does not answer is a 503, for a trade too: the screen
    then repeats the same request under the same key, which is always safe."""
    try:
        return quotes().get(symbol, fresh=fresh)
    except UnknownSymbol as exc:
        raise HTTPException(status_code=404, detail=f"manual: {exc}") from exc
    except QuoteError as exc:
        raise HTTPException(status_code=503, detail=f"manual: {exc}") from exc


def _write(
    p: Principal, key: str | None, route: str, body, fn: Callable[[Session], MutationResult]
) -> MutationResult:
    with _session() as session:
        return controls.idempotent(session, p, key, route, body, lambda: fn(session))


# -------------------------------------------------------------------------------- reads
@router.get("/manual", response_model=ManualAccountOut)
def get_manual(p: Admin) -> ManualAccountOut:
    with session_scope() as session:
        symbols = manual.symbols(session)
    found = quotes().many(symbols)
    with _session() as session:
        return views.account_view(session, p, found)


@router.get("/manual/quote", response_model=ManualQuoteOut)
def get_manual_quote(
    p: Admin, symbol: Annotated[str, Query(min_length=1, max_length=20)]
) -> ManualQuoteOut:
    quote = _quote(symbol)
    with _session() as session:
        return views.quote_view(session, p, quote)


@router.get("/manual/trades", response_model=ManualTradePage)
def get_manual_trades(
    p: Admin,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=rows.MAX_LIMIT)] = rows.DEFAULT_LIMIT,
) -> ManualTradePage:
    with _session() as session:
        return views.trades(session, p, cursor, limit)


@router.get("/manual/values", response_model=list[ManualValuePoint])
def get_manual_values(p: Admin) -> list[ManualValuePoint]:
    with _session() as session:
        return views.values(session, p)


# ------------------------------------------------------------------------------- writes
@router.post("/manual/account", response_model=MutationResult, status_code=201)
def open_manual_account(
    body: ManualOpenBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    def run(session: Session) -> MutationResult:
        row = manual.open_account(session, uuid.UUID(p.actor.id), body.amount)
        after = {"amount": str(row.initial_capital), "currency": row.base_currency}
        entry = audit.record(
            session,
            "user",
            "manual.account_opened",
            actor_id=p.actor.id,
            object_type="portfolio",
            object_id=str(row.id),
            after=after,
            context={"via": "api"},
        )
        session.flush()
        return MutationResult(audit_id=entry.id, detail=str(row.id), after=after)

    return _write(p, idempotency_key, "POST /manual/account", body, run)


@router.post("/manual/orders", response_model=MutationResult, status_code=201)
def place_manual_order(
    body: ManualOrderBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    route = "POST /manual/orders"
    with _session() as session:  # a retry is answered even when no price can be had now
        if answer := controls.replayed(session, p, idempotency_key, route, body):
            return answer
    quote = _quote(body.symbol, fresh=True)

    def run(session: Session) -> MutationResult:
        ticket = manual.Ticket(**{**body.model_dump(), "symbol": quote.symbol})
        order, decision, inst, audit_id = manual.place(session, p.actor.id, ticket, quote)
        after = {
            "order_id": str(order.id),
            "status": "filled" if order.status == "filled" else "waiting",
            "symbol": inst.symbol,
            "side": order.side,
            "quantity": format(order.quantity.normalize(), "f"),
            "price": str(quote.price),
            "currency": inst.currency,
        }
        return MutationResult(audit_id=audit_id, detail=str(order.id), after=after)

    return _write(p, idempotency_key, route, body, run)


@router.delete("/manual/orders/{order_id}", response_model=MutationResult)
def cancel_manual_order(
    order_id: str, body: ManualCancelBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    def run(session: Session) -> MutationResult:
        return MutationResult(
            audit_id=manual.cancel(session, p.actor.id, order_id), detail=order_id
        )

    return _write(p, idempotency_key, f"DELETE /manual/orders/{order_id[:60]}", body, run)
