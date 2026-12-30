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

from sova.api.v1 import (
    access,
    activity,
    audit_chain,
    controls,
    desk,
    history,
    indexes,
    news,
    ops,
    reports,
    rows,
    search,
    theme_views,
    users,
    watchlist,
)
from sova.api.v1 import calls as call_views
from sova.api.v1 import portfolio as views
from sova.api.v1 import strategies as strategy
from sova.api.v1.access import (
    Admin,
    AdminWrite,
    Caller,
    Calls,
    News,
    Performance,
    PortfolioView,
    Positions,
    Principal,
    Reports,
    Themes,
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
    CalibrationOut,
    CallFacets,
    DecisionPage,
    DeskSummary,
    EventDetail,
    EventFacets,
    EventPage,
    ExposureOut,
    FillPage,
    InstrumentDetail,
    LedgerPage,
    LotPage,
    MarketIndex,
    MarketSession,
    Me,
    MutationResult,
    OpsHealth,
    OrderPage,
    PlanOut,
    PortfolioSummary,
    PositionsOut,
    PredictionDetail,
    RangeKey,
    ReasonBody,
    ReportIndex,
    ReportOut,
    RiskLimitBody,
    RiskLimitsOut,
    ScoreboardOut,
    SearchOut,
    SourcesOut,
    StrategyCalls,
    StrategyConfig,
    StrategyDetail,
    StrategyRow,
    StrategySpec,
    TargetBody,
    ThemeDetail,
    ThemeDuplicatesOut,
    ThemeEventPage,
    ThemeMergeBody,
    ThemesOut,
    ThemeWatchOut,
    TickerOut,
    TreemapNode,
    UserCreate,
    UserWithAccess,
    WatchGroup,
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


@router.get("/markets/indexes", response_model=list[MarketIndex])
def market_indexes(p: Caller) -> list[MarketIndex]:
    with session_scope() as session:
        return indexes.closes(session)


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


@router.get("/desk/watchlist", response_model=list[WatchGroup])
def desk_watchlist(p: Performance) -> list[WatchGroup]:
    with session_scope() as session:
        return watchlist.watchlist(session, p, access.portfolio_for(session, p))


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
            return strategy.calls(session, key, cursor, limit, p)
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
def get_audit_chain(kind: str, row_id: str, p: Caller) -> AuditChain:
    """The section depends on the kind (`audit_chain._start`): `positions` for a trading
    row, `calls` for a prediction, `news` for an event."""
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
        # The route (not the chat or MCP `search` tool) also offers an admin the review
        # and audit kinds of plan §6.8.
        return search.search(session, p, get_settings(), q, _kinds(kinds), limit, admin_kinds=True)


@router.get("/risk-limits", response_model=RiskLimitsOut)
def get_risk_limits(p: Admin) -> RiskLimitsOut:
    with session_scope() as session:
        return controls.risk_limits(session, access.portfolio_for(session, p))


# -------------------------------------------------------------------- fund controls
# Owner only (`AdminWrite`), a reason, an Idempotency-Key, an audit row (controls.py).
# Promotion, orders for the fund, the owner reserve and credentials have no route, on purpose.
# The owner's own manual account is the one place that takes orders (manual_routes.py).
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


# --------------------------------------------------------------- intelligence views
# P5 M2 (plan §6.4, §6.5): calls, themes, news and reports. Each route names the section
# it needs; a second section a route also reads (a theme's events are news) is checked in
# the handler. Reads only, except the theme merge at the end.
def _need(p: Principal, section: str) -> None:
    if not p.can_see(section):
        raise HTTPException(status_code=403, detail=f"section '{section}' is not granted")


@contextmanager
def _read() -> Iterator[Session]:
    """One short session; a cursor this API did not issue is a 400."""
    with session_scope() as session:
        try:
            yield session
        except rows.BadCursor as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/scoreboard", response_model=ScoreboardOut)
def get_scoreboard(
    p: Calls,
    by: Literal["agent", "strategy", "skill_version"] = "agent",
    since: datetime | None = None,
    market: Annotated[str | None, Query(max_length=40)] = None,
    steered: Literal["all", "only", "none"] = "all",
) -> ScoreboardOut:
    """`steered`: all calls, `only` those made with owner notes in the prompt (P5 M4), or
    `none` of them; each row's `steered_n` counts the steered scored calls. `by=
    skill_version` (P5 M5, admin only): one row per skill version the calls record, so a
    version on trial is compared with the one it replaced."""
    if by == "skill_version" and (not p.is_admin or p.viewing_as):
        raise HTTPException(status_code=403, detail="the split by skill version is the owner's")
    with _read() as session:
        return call_views.scoreboard(session, p, by, since, market, steered=steered)


@router.get("/calibration", response_model=CalibrationOut)
def get_calibration(
    p: Calls,
    agent: Annotated[str | None, Query(max_length=100)] = None,
    strategy_key: Annotated[str | None, Query(alias="strategy", max_length=100)] = None,
    since: datetime | None = None,
    market: Annotated[str | None, Query(max_length=40)] = None,
    steered: Literal["all", "only", "none"] = "all",
) -> CalibrationOut:
    with _read() as session:
        return call_views.calibration(
            session, p, agent, strategy_key, since, market, steered=steered
        )


@router.get("/predictions", response_model=LedgerPage)
def get_predictions(
    p: Calls,
    status: str | None = None,
    agent: Annotated[str | None, Query(max_length=100)] = None,
    strategy_key: Annotated[str | None, Query(alias="strategy", max_length=100)] = None,
    symbol: Annotated[str | None, Query(max_length=64)] = None,
    market: Annotated[str | None, Query(max_length=40)] = None,
    direction: str | None = None,
    theme: str | None = None,
    order: Literal["registered_desc", "horizon_asc"] = "registered_desc",
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
    steered: Literal["all", "only", "none"] = "all",
) -> LedgerPage:
    """The ledger. `order=registered_desc` (default) is newest first; `horizon_asc` is
    the calls that mature soonest first, and unless `status` is given it lists open calls
    only (the Desk's "Calls maturing"). A cursor belongs to the order that issued it.
    `steered`: all calls, `only` those made with owner notes in the prompt, `none` of them."""
    with _read() as session:
        return call_views.predictions_page(
            session,
            p,
            status=status,
            agent=agent,
            strategy=strategy_key,
            symbol=symbol,
            market=market,
            direction=direction,
            theme=theme,
            order=order,
            cursor=cursor,
            limit=limit,
            steered=steered,
        )


# Declared with the other fixed paths, before any `{id}` route could read them as ids.
@router.get("/calls/facets", response_model=CallFacets)
def get_call_facets(p: Calls) -> CallFacets:
    """The values the ledger's filters can take, with how many calls carry each."""
    with _read() as session:
        return call_views.facets(session, p)


@router.get("/predictions/{prediction_id}", response_model=PredictionDetail)
def get_prediction(prediction_id: str, p: Calls) -> PredictionDetail:
    with _read() as session:
        return call_views.prediction_detail(session, p, prediction_id)


@router.get("/themes", response_model=ThemesOut)
def get_themes(
    p: Themes,
    status: Literal["active", "dormant", "all"] = "active",
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
) -> ThemesOut:
    """`limit` keeps the first N in the list's order (active first, newest event first);
    `total` says how many matched."""
    with _read() as session:
        return theme_views.list_themes(session, p, status, q, limit=limit)


# Declared before `/themes/{theme_id}` so "duplicates" is never read as an id.
@router.get("/themes/duplicates", response_model=ThemeDuplicatesOut)
def get_theme_duplicates(
    p: Admin,
    min_similarity: Annotated[float, Query(ge=0.3, le=1.0)] = theme_views.DEFAULT_MIN_SIMILARITY,
) -> ThemeDuplicatesOut:
    with _read() as session:
        return theme_views.duplicates(session, min_similarity)


@router.get("/themes/{theme_id}", response_model=ThemeDetail)
def get_theme(theme_id: str, p: Themes) -> ThemeDetail:
    with _read() as session:
        return theme_views.detail(session, p, theme_id)


@router.get("/themes/{theme_id}/events", response_model=ThemeEventPage)
def get_theme_events(
    theme_id: str, p: Themes, cursor: str | None = None, limit: PageLimit = rows.DEFAULT_LIMIT
) -> ThemeEventPage:
    _need(p, "news")  # the rows are event titles
    with _read() as session:
        return theme_views.events_page(session, p, theme_id, cursor, limit)


@router.get("/themes/{theme_id}/watch", response_model=ThemeWatchOut)
def get_theme_watch(theme_id: str, p: Themes) -> ThemeWatchOut:
    _need(p, "news")  # the matches are headlines
    with _read() as session:
        return theme_views.watch(session, p, theme_id)


@router.post("/themes/merge", response_model=MutationResult)
def merge_themes(
    body: ThemeMergeBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """Owner only, a reason, an Idempotency-Key, one audit row: `sova themes merge`."""
    with session_scope() as session:
        return controls.idempotent(
            session,
            p,
            idempotency_key,
            "POST /themes/merge",
            body,
            lambda: theme_views.merge(session, p, body),
        )


@router.get("/events", response_model=EventPage)
def get_events(
    p: News,
    since: datetime | None = None,
    until: datetime | None = None,
    min_importance: Annotated[float | None, Query(ge=0, le=1)] = None,
    theme: str | None = None,
    symbol: Annotated[str | None, Query(max_length=32)] = None,
    country: Annotated[str | None, Query(max_length=3)] = None,
    source: Annotated[str | None, Query(max_length=100)] = None,
    event_type: Annotated[str | None, Query(alias="type", max_length=100)] = None,
    triaged: Literal["true", "false", "all"] = "true",
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> EventPage:
    """The news stream. `triaged=true` (default) is what triage has scored, `false` what
    is still waiting, `all` both."""
    with _read() as session:
        return news.events_page(
            session,
            p,
            get_settings(),
            since=since,
            until=until,
            min_importance=min_importance,
            theme=theme,
            symbol=symbol,
            country=country,
            source=source,
            event_type=event_type,
            triaged={"true": True, "false": False, "all": None}[triaged],
            q=q,
            cursor=cursor,
            limit=limit,
        )


@router.get("/events/facets", response_model=EventFacets)
def get_event_facets(p: News) -> EventFacets:
    """Feeds, event-type families and countries of the last 30 days, with counts."""
    with _read() as session:
        return news.facets(session, p)


# Declared before `/events/{event_id}` so "ticker" and "facets" are never read as ids.
@router.get("/events/ticker", response_model=TickerOut)
def get_ticker(
    p: News, limit: Annotated[int, Query(ge=1, le=news.TICKER_MAX)] = news.TICKER_DEFAULT
) -> TickerOut:
    with _read() as session:
        return news.ticker(session, p, get_settings(), limit)


@router.get("/events/{event_id}", response_model=EventDetail)
def get_event(event_id: str, p: News) -> EventDetail:
    with _read() as session:
        return news.event_detail(session, p, get_settings(), event_id)


@router.get("/sources", response_model=SourcesOut)
def get_sources(p: News) -> SourcesOut:
    with _read() as session:
        return news.sources(session, p)


@router.get("/reports", response_model=ReportIndex)
def get_reports(
    p: Reports, kind: Annotated[str | None, Query(max_length=60)] = None
) -> ReportIndex:
    return reports.index(p, reports.local_store(get_settings()), kind)


@router.get("/reports/{kind}/{date}", response_model=ReportOut)
def get_report(
    kind: str,
    date: str,
    p: Reports,
    market: Annotated[str | None, Query(max_length=10)] = None,
    variant: Annotated[str | None, Query(max_length=80)] = None,
) -> ReportOut:
    return reports.read(p, reports.local_store(get_settings()), kind, date, market, variant)


@router.get("/strategies/{key}/reports", response_model=ReportIndex)
def strategy_reports(key: str, p: Reports) -> ReportIndex:
    """The report index narrowed to one strategy (the strategy page's Reports tab)."""
    with session_scope() as session:
        found = strategy.get_strategy(session, key).key
    return reports.index(p, reports.local_store(get_settings()), strategy=found)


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
    with session_scope() as session:
        return ops.health(session, get_settings())


# ------------------------------------------------- chat, proposals, research (P5 M3)
from sova.api.v1.chat_routes import router as _chat_router  # noqa: E402

router.include_router(_chat_router)

# ------------------------------------------------------------- owner memory (P5 M4)
from sova.api.v1.memory_routes import router as _memory_router  # noqa: E402

router.include_router(_memory_router)

# --------------------------------------------- skills and the weekly review (P5 M5)
from sova.api.v1.review_routes import router as _review_router  # noqa: E402

router.include_router(_review_router)

# ------------------------------------------------------------- graph and map (P5 M6)
from sova.api.v1.graph_routes import router as _graph_router  # noqa: E402

router.include_router(_graph_router)

# ----------------------- access options, display, operations, forecast (P5 M7)
from sova.api.v1.ops_routes import router as _ops_router  # noqa: E402

router.include_router(_ops_router)

# --- the owner's manual account: the only order entry in the API (manual_routes.py).
from sova.api.v1.manual_routes import router as _manual_router  # noqa: E402

router.include_router(_manual_router)
