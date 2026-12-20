"""`/api/v1`: the identity-scoped API the P5 dashboard, chat tools and MCP server share
(docs/design/p5-dashboard-plan.md §4-§5). Handlers are thin: resolve the principal, open
one short session, call a service function, return a typed model. Nothing here imports
the scheduler, and no session is held while a stream is idle or a model is called."""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

import sova
from sova.api.v1 import access, activity, desk, users
from sova.api.v1.access import Admin, AdminWrite, Caller, Performance
from sova.api.v1.schemas import (
    AccessPatch,
    ActivityItem,
    ActivityPage,
    AttentionItem,
    DeskSummary,
    LlmBudget,
    MarketSession,
    Me,
    MutationResult,
    OpsHealth,
    PlanOut,
    StrategyRow,
    UserCreate,
    UserWithAccess,
    WorkerHealth,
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
                status_code=503, detail=f"the book cannot be valued: {exc}"
            ) from exc


@router.get("/strategies", response_model=list[StrategyRow])
def strategies(p: Performance) -> list[StrategyRow]:
    from sova.execution.fx import FxRateMissing
    from sova.execution.portfolio import LedgerError

    with session_scope() as session:
        try:
            return desk.strategy_board(session, p, access.portfolio_for(session, p))
        except (FxRateMissing, LedgerError) as exc:
            raise HTTPException(
                status_code=503, detail=f"the book cannot be valued: {exc}"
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


# --------------------------------------------------------------------------- activity
def _kinds(value: str | None) -> tuple[str, ...] | None:
    return tuple(k.strip() for k in value.split(",") if k.strip()) if value else None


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
