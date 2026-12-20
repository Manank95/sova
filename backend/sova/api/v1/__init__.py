"""`/api/v1`: the identity-scoped API the P5 dashboard, chat tools and MCP server share
(docs/design/p5-dashboard-plan.md §4-§5). Handlers are thin: resolve the principal, open
one short session, call a service function, return a typed model. Nothing here imports
the scheduler, and no session is held while a stream is idle or a model is called."""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

import sova
from sova.api.v1 import (
    access,
    activity,
    audit_chain,
    controls,
    desk,
    history,
    rows,
    search,
    users,
)
from sova.api.v1 import portfolio as views
from sova.api.v1 import strategies as strategy
from sova.api.v1.access import (
    Admin,
    AdminWrite,
    Caller,
    Calls,
    Performance,
    PortfolioView,
    Positions,
    Principal,
)
from sova.api.v1.schemas import (
    AccessPatch,
    ActivityItem,
    ActivityPage,
    AllocationChange,
    AllocationsOut,
    AttentionItem,
    AuditChain,
    BacktestRow,
    BarsOut,
    BoundsBody,
    DecisionPage,
    DeskSummary,
    ExposureOut,
    FillPage,
    InstrumentDetail,
    LlmBudget,
    LotPage,
    MarketSession,
    Me,
    MutationResult,
    OpsHealth,
    OrderPage,
    PlanOut,
    PortfolioSummary,
    PositionsOut,
    RangeKey,
    ReasonBody,
    RiskLimitBody,
    RiskLimitsOut,
    SearchOut,
    StrategyCalls,
    StrategyConfig,
    StrategyDetail,
    StrategyRow,
    StrategySpec,
    TargetBody,
    TreemapNode,
    UserCreate,
    UserWithAccess,
    WorkerHealth,
)
from sova.api.v1.schemas import (
    Performance as PerformanceOut,
)
from sova.config import get_settings
from sova.db import session_scope

router = APIRouter(prefix="/api/v1", tags=["v1"])

STREAM_INTERVAL_S = 2.0
STREAM_PING_S = 20.0
STREAM_REMEMBER = 5000


# ------------------------------------------------------------------ identity and access
@router.get("/me", response_model=Me)
def get_me(p: Caller) -> Me:
    with session_scope() as session:
        return access.me(session, p)


@router.get("/plans", response_model=list[PlanOut])
def get_plans(p: Admin) -> list[PlanOut]:
    with session_scope() as session:
        return users.list_plans(session)


@router.get("/users", response_model=list[UserWithAccess])
def get_users(p: Admin) -> list[UserWithAccess]:
    with session_scope() as session:
        return users.list_users(session)


@router.post("/users", response_model=MutationResult, status_code=201)
def post_user(p: AdminWrite, body: UserCreate) -> MutationResult:
    with session_scope() as session:
        return users.create_user(session, p, body)


@router.patch("/users/{user_id}/access", response_model=MutationResult)
def patch_user_access(user_id: str, body: AccessPatch, p: AdminWrite) -> MutationResult:
    with session_scope() as session:
        return users.update_access(session, p, user_id, body)


# ------------------------------------------------------------------------------- desk
@router.get("/markets/sessions", response_model=list[MarketSession])
def market_sessions(p: Caller) -> list[dict]:
    from sova.knowledge import calendar

    return calendar.status_now()


@router.get("/desk/summary", response_model=DeskSummary)
def desk_summary(p: Performance) -> DeskSummary:
    from sova.execution.fx import FxRateMissing
    from sova.execution.portfolio import LedgerError

    with session_scope() as session:
        try:
            return desk.summary(session, p, access.portfolio_for(session, p))
        except (FxRateMissing, LedgerError) as exc:
            raise HTTPException(
                status_code=503, detail=f"the book cannot be valued: {access.ledger_text(p, exc)}"
            ) from exc


@router.get("/strategies", response_model=list[StrategyRow])
def strategy_board(p: Performance) -> list[StrategyRow]:
    from sova.execution.fx import FxRateMissing
    from sova.execution.portfolio import LedgerError

    with session_scope() as session:
        try:
            return desk.strategy_board(session, p, access.portfolio_for(session, p))
        except (FxRateMissing, LedgerError) as exc:
            raise HTTPException(
                status_code=503, detail=f"the book cannot be valued: {access.ledger_text(p, exc)}"
            ) from exc


@router.get("/desk/attention", response_model=list[AttentionItem])
def desk_attention(p: Performance) -> list[AttentionItem]:
    with session_scope() as session:
        return desk.attention(session, p, get_settings())


@router.get("/desk/timeline", response_model=list[ActivityItem])
def desk_timeline(p: Performance, date: str | None = None) -> list[ActivityItem]:
    with session_scope() as session:
        try:
            return activity.timeline(session, p, date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD (UTC)") from exc


def _kinds(value: str | None) -> tuple[str, ...] | None:
    return tuple(k.strip() for k in value.split(",") if k.strip()) if value else None


# ----------------------------------------------------------------------- fund views
# A page size outside 1..200 is a 422, not a silent clamp: the caller asked for something
# it will not get.
PageLimit = Annotated[int, Query(ge=1, le=rows.MAX_LIMIT)]


@contextmanager
def _book(p: Principal) -> Iterator[tuple[Session, object]]:
    """One short session and the caller's portfolio. A book that cannot be valued (a
    missing FX bar, fills and positions that disagree) is a 503 with the reason, never a
    number that pretends."""
    from sova.execution.fx import FxRateMissing
    from sova.execution.portfolio import LedgerError

    with session_scope() as session:
        try:
            yield session, access.portfolio_for(session, p)
        except (FxRateMissing, LedgerError) as exc:
            raise HTTPException(
                status_code=503, detail=f"the book cannot be valued: {access.ledger_text(p, exc)}"
            ) from exc
        except (rows.BadCursor, history.BadRange) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/strategies/{key}", response_model=StrategyDetail)
def strategy_detail(key: str, p: Performance) -> StrategyDetail:
    with _book(p) as (session, portfolio):
        return strategy.detail(session, p, portfolio, key, get_settings())


@router.get("/strategies/{key}/performance", response_model=PerformanceOut)
def strategy_performance(key: str, p: Performance, range: RangeKey = "3m") -> PerformanceOut:
    with _book(p) as (session, portfolio):
        return strategy.performance(session, p, portfolio, key, range)


@router.get("/strategies/{key}/positions", response_model=PositionsOut)
def strategy_positions(key: str, p: Positions) -> PositionsOut:
    with _book(p) as (session, portfolio):
        return strategy.positions(session, p, portfolio, key)


@router.get("/strategies/{key}/decisions", response_model=DecisionPage)
def strategy_decisions(
    key: str,
    p: Positions,
    status: str | None = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> DecisionPage:
    with _book(p) as (session, _):
        sid = strategy.get_strategy(session, key).id
        return rows.decisions_page(session, p, sid, None, status, cursor, limit)


@router.get("/strategies/{key}/orders", response_model=OrderPage)
def strategy_orders(
    key: str,
    p: Positions,
    status: str | None = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> OrderPage:
    with _book(p) as (session, _):
        sid = strategy.get_strategy(session, key).id
        return rows.orders_page(session, p, sid, None, status, cursor, limit)


@router.get("/strategies/{key}/calls", response_model=StrategyCalls)
def strategy_calls(
    key: str, p: Calls, cursor: str | None = None, limit: PageLimit = rows.DEFAULT_LIMIT
) -> StrategyCalls:
    with session_scope() as session:
        try:
            return strategy.calls(session, key, cursor, limit)
        except rows.BadCursor as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/strategies/{key}/config", response_model=StrategyConfig)
def strategy_config(key: str, p: Performance) -> StrategyConfig:
    with session_scope() as session:
        return strategy.config(session, p, key)


@router.get("/strategies/{key}/backtests", response_model=list[BacktestRow])
def strategy_backtests(key: str, p: Performance) -> list[BacktestRow]:
    with session_scope() as session:
        return strategy.backtests(session, p, key)


@router.get("/strategies/{key}/spec", response_model=StrategySpec)
def strategy_spec(key: str, p: Performance) -> StrategySpec:
    with session_scope() as session:
        return strategy.spec(session, key)


@router.get("/portfolio/summary", response_model=PortfolioSummary)
def portfolio_summary(p: PortfolioView) -> PortfolioSummary:
    with _book(p) as (session, portfolio):
        return views.summary(session, p, portfolio)


@router.get("/portfolio/equity", response_model=PerformanceOut)
def portfolio_equity(p: Performance, range: RangeKey = "3m") -> PerformanceOut:
    with _book(p) as (session, portfolio):
        return history.portfolio_equity(session, p, portfolio, range, datetime.now(UTC))


@router.get("/portfolio/positions", response_model=PositionsOut)
def portfolio_positions(
    p: Positions, group: Literal["strategy", "market", "currency"] = "strategy"
) -> PositionsOut:
    with _book(p) as (session, portfolio):
        return views.positions(session, p, portfolio, group)


@router.get("/portfolio/exposure", response_model=ExposureOut)
def portfolio_exposure(
    p: PortfolioView,
    by: Literal["strategy", "market", "currency", "theme", "instrument"] = "strategy",
) -> ExposureOut:
    with _book(p) as (session, portfolio):
        return views.exposure(session, p, portfolio, by)


@router.get("/portfolio/orders", response_model=OrderPage)
def portfolio_orders(
    p: Positions,
    strategy_key: Annotated[str | None, Query(alias="strategy")] = None,
    symbol: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> OrderPage:
    with _book(p) as (session, _):
        sid = strategy.strategy_id_for(session, strategy_key)
        return rows.orders_page(session, p, sid, symbol, status, cursor, limit)


@router.get("/portfolio/fills", response_model=FillPage)
def portfolio_fills(
    p: Positions,
    strategy_key: Annotated[str | None, Query(alias="strategy")] = None,
    symbol: str | None = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> FillPage:
    with _book(p) as (session, _):
        sid = strategy.strategy_id_for(session, strategy_key)
        return rows.fills_page(session, p, sid, symbol, cursor, limit)


@router.get("/portfolio/lots", response_model=LotPage)
def portfolio_lots(
    p: Positions,
    strategy_key: Annotated[str | None, Query(alias="strategy")] = None,
    symbol: str | None = None,
    status: Literal["open", "closed"] | None = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> LotPage:
    with _book(p) as (session, _):
        sid = strategy.strategy_id_for(session, strategy_key)
        return rows.lots_page(session, p, sid, symbol, status, cursor, limit)


@router.get("/portfolio/allocations", response_model=AllocationsOut)
def portfolio_allocations(p: PortfolioView) -> AllocationsOut:
    with _book(p) as (session, portfolio):
        return views.allocations(session, p, portfolio)


@router.get("/portfolio/allocations/history", response_model=list[AllocationChange])
def portfolio_allocations_history(
    p: PortfolioView, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[AllocationChange]:
    with _book(p) as (session, portfolio):
        return views.allocations_history(session, p, portfolio, limit)


@router.get("/portfolio/treemap", response_model=TreemapNode)
def portfolio_treemap(p: PortfolioView) -> TreemapNode:
    with _book(p) as (session, portfolio):
        return views.treemap(session, p, portfolio)


@router.get("/instruments/{symbol}", response_model=InstrumentDetail)
def get_instrument(symbol: str, p: Positions, exchange: str | None = None) -> InstrumentDetail:
    with session_scope() as session:
        return views.instrument(session, p, symbol, exchange)


@router.get("/instruments/{symbol}/bars", response_model=BarsOut)
def get_instrument_bars(
    symbol: str,
    p: Positions,
    exchange: str | None = None,
    interval: Literal["1d", "5m"] = "1d",
    range: str | None = None,
) -> BarsOut:
    with session_scope() as session:
        return views.bars(session, p, symbol, exchange, interval, range)


@router.get("/audit-chain/{kind}/{row_id}", response_model=AuditChain)
def get_audit_chain(kind: str, row_id: str, p: Positions) -> AuditChain:
    with session_scope() as session:
        return audit_chain.chain(session, p, kind, row_id)


@router.get("/search", response_model=SearchOut)
def get_search(
    p: Caller,
    q: Annotated[str, Query(max_length=200)] = "",
    kinds: str | None = None,
    limit: Annotated[int, Query(ge=1, le=search.MAX_LIMIT)] = search.DEFAULT_LIMIT,
) -> SearchOut:
    with session_scope() as session:
        return search.search(session, p, get_settings(), q, _kinds(kinds), limit)


@router.get("/risk-limits", response_model=RiskLimitsOut)
def get_risk_limits(p: Admin) -> RiskLimitsOut:
    with session_scope() as session:
        return controls.risk_limits(session, access.portfolio_for(session, p))


# -------------------------------------------------------------------- fund controls
# Owner only (`AdminWrite`), a reason, an Idempotency-Key, an audit row (controls.py).
# Promotion, order entry, the owner reserve and credentials have no route, on purpose.
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _mutate(
    p: Principal,
    key: str | None,
    route: str,
    body,
    fn: Callable[[Session, object], MutationResult],
) -> MutationResult:
    with _book(p) as (session, portfolio):
        return controls.idempotent(session, p, key, route, body, lambda: fn(session, portfolio))


@router.post("/strategies/{key}/pause", response_model=MutationResult)
def pause_strategy(
    key: str, body: ReasonBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    return _mutate(
        p,
        idempotency_key,
        f"POST /strategies/{key}/pause",
        body,
        lambda session, portfolio: controls.pause(session, p, key, body, portfolio),
    )


@router.post("/strategies/{key}/resume", response_model=MutationResult)
def resume_strategy(
    key: str, body: ReasonBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    return _mutate(
        p,
        idempotency_key,
        f"POST /strategies/{key}/resume",
        body,
        lambda session, _: controls.resume(session, p, key, body),
    )


@router.post("/strategies/{key}/flatten", response_model=MutationResult)
def flatten_strategy(
    key: str, body: ReasonBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    return _mutate(
        p,
        idempotency_key,
        f"POST /strategies/{key}/flatten",
        body,
        lambda session, portfolio: controls.flatten(session, p, portfolio, key, body),
    )


@router.put("/portfolio/allocations/{key}", response_model=MutationResult)
def put_allocation_target(
    key: str, body: TargetBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    return _mutate(
        p,
        idempotency_key,
        f"PUT /portfolio/allocations/{key}",
        body,
        lambda session, portfolio: controls.set_target(session, p, portfolio, key, body),
    )


@router.put("/portfolio/allocations/{key}/bounds", response_model=MutationResult)
def put_allocation_bounds(
    key: str, body: BoundsBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """Admin-guarded: never in a tool registry (controls.py)."""
    return _mutate(
        p,
        idempotency_key,
        f"PUT /portfolio/allocations/{key}/bounds",
        body,
        lambda session, portfolio: controls.set_bounds(session, p, portfolio, key, body),
    )


@router.put("/risk-limits/{key}", response_model=MutationResult)
def put_risk_limit(
    key: str, body: RiskLimitBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """Admin-guarded: never in a tool registry (controls.py)."""
    return _mutate(
        p,
        idempotency_key,
        f"PUT /risk-limits/{key}",
        body,
        lambda session, portfolio: controls.set_risk_limit(session, p, portfolio, key, body),
    )


# --------------------------------------------------------------------------- activity
@router.get("/activity", response_model=ActivityPage)
def get_activity(
    p: Caller,
    after: str | None = None,
    limit: int = 100,
    kinds: str | None = None,
) -> ActivityPage:
    with session_scope() as session:
        try:
            return activity.page(session, p, after, limit, _kinds(kinds))
        except activity.BadCursor as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _sse(event: str, data: str = "") -> str:
    return f"event: {event}\ndata: {data}\n\n"


def _poll(view_as: str | None, cursor: str) -> ActivityPage:
    """One stream tick. The principal is resolved again each time, so a section or grant
    the admin removes stops reaching a stream that is already open."""
    with session_scope() as session:
        p = access.resolve(session, view_as)
        return activity.page(session, p, cursor, activity.MAX_LIMIT)


@router.get("/activity/stream")
async def activity_stream(request: Request, p: Caller) -> StreamingResponse:
    """Server-sent events: `activity` (one ActivityItem as JSON) as rows are written, and
    `ping` keep-alives. Starts at "now": history comes from `GET /activity`. The loop opens
    a short session every STREAM_INTERVAL_S and holds nothing in between, so it runs on a
    function platform; a client that loses the stream polls `GET /activity` instead."""

    view_as = request.headers.get(access.VIEW_AS_HEADER)

    async def events():
        cursor = activity.encode_cursor(datetime.now(UTC))
        sent: OrderedDict[str, None] = OrderedDict()
        # Rows stamped inside the overlap window before the stream opened are history.
        first = await run_in_threadpool(_poll, view_as, cursor)
        for item in first.items:
            sent[item.id] = None
        idle = 0.0
        yield _sse("ping")
        while not await request.is_disconnected():
            await asyncio.sleep(STREAM_INTERVAL_S)
            idle += STREAM_INTERVAL_S
            result = await run_in_threadpool(_poll, view_as, cursor)
            cursor = result.next_cursor
            for item in result.items:
                if item.id in sent:
                    continue
                sent[item.id] = None
                idle = 0.0
                yield _sse("activity", json.dumps(item.model_dump(mode="json")))
            while len(sent) > STREAM_REMEMBER:
                sent.popitem(last=False)
            if idle >= STREAM_PING_S:
                idle = 0.0
                yield _sse("ping")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------------- ops
@router.get("/ops/health", response_model=OpsHealth)
def ops_health(p: Admin) -> OpsHealth:
    from sova.intelligence.cost import spend_today
    from sova.worker import heartbeat as hb

    settings = get_settings()
    now = datetime.now(UTC)
    beat = hb.read_heartbeat(hb.heartbeat_path(settings))
    age = hb.heartbeat_age(beat, now)
    problems = hb.problems_of(beat)
    with session_scope() as session:
        spent = float(spend_today(session, now, settings=settings).total_usd)
        running = activity.running(session, now)
    return OpsHealth(
        version=sova.__version__,
        database="up",
        worker=WorkerHealth(
            healthy=hb.is_fresh(beat, now=now) and not problems,
            heartbeat_at=hb.heartbeat_time(beat),
            age_seconds=age.total_seconds() if age is not None else None,
            problems=problems,
        ),
        llm=LlmBudget(
            today_usd=round(spent, 4),
            budget_usd=float(settings.llm_daily_budget_usd or 0),
            hard_stop=bool(settings.llm_budget_hard_stop),
        ),
        running=running,
    )
