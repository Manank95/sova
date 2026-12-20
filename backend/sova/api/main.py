"""The Sova API. Routes live on `router`; `create_app(settings)` assembles an application
(CORS origins from `SOVA_CORS_ORIGINS`, the optional bearer-token gate from
`SOVA_API_AUTH` / `SOVA_API_TOKEN` - sova.api.auth). `app` is the module-level instance
uvicorn serves (`sova api`, the compose `api` service); `sova gateway` mounts the built
dashboard onto a fresh one (sova.gateway.build_app). Nothing here touches the file system
outside `Settings.data_dir` / the report directories, and every setting comes from the
environment, so the same code serves the self-hosted and the managed shape
(docs/design/deployment-shapes.md)."""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select, text

import sova
from sova.config import Settings, get_settings
from sova.db import session_scope
from sova.models import AgentRun, Event, Instrument, Prediction, Source, Strategy

router = APIRouter()


def create_app(settings: Settings | None = None) -> FastAPI:
    """A FastAPI application with every route and the middleware the settings ask for.
    Raises `ValueError` (fail closed) when `SOVA_API_AUTH=token` has no token."""
    from fastapi.middleware.gzip import GZipMiddleware
    from sqlalchemy.exc import OperationalError

    from sova.api.auth import BearerTokenMiddleware, validate_auth_settings
    from sova.api.read_limits import ReadTimeoutMiddleware, read_took_too_long

    s = settings or get_settings()
    validate_auth_settings(s)
    application = FastAPI(title="Sova", version=sova.__version__)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(s.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    if (getattr(s, "api_auth", "none") or "none").lower() == "token":
        application.add_middleware(BearerTokenMiddleware, token=s.api_token.strip())
    # P5 M6: reads run under a statement limit, and answers are compressed when the client
    # accepts it (a graph is ~900 KB of JSON). Starlette never compresses text/event-stream,
    # so the activity and chat streams are sent as they are.
    application.add_middleware(ReadTimeoutMiddleware, ms=s.api_statement_timeout_ms)
    # A read the limit cancels: 503 with one sentence, never the statement.
    application.add_exception_handler(OperationalError, read_took_too_long)
    application.add_middleware(GZipMiddleware, minimum_size=1024)
    application.include_router(router)
    return application


@router.get("/version")
def version() -> dict:
    return {"name": "sova", "version": sova.__version__, "mode": "paper"}


@router.get("/health")
def health() -> dict:
    try:
        with session_scope() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "up"}
    except Exception as exc:  # pragma: no cover - depends on environment
        return {"status": "degraded", "database": f"down: {type(exc).__name__}"}


@router.get("/api/v0/summary")
def summary() -> dict:
    """Counts for the dashboard shell. Grows into the operating picture in Phase 5."""
    with session_scope() as session:

        def count(model) -> int:
            return session.execute(select(func.count()).select_from(model)).scalar_one()

        open_predictions = session.execute(
            select(func.count()).select_from(Prediction).where(Prediction.status == "open")
        ).scalar_one()

        return {
            "events": count(Event),
            "predictions_total": count(Prediction),
            "predictions_open": open_predictions,
            "strategies": count(Strategy),
            "execution_mode": "paper",
        }


@router.get("/api/v0/events/recent")
def recent_events(limit: int = 50, event_type: str | None = None) -> list[dict]:
    """Latest canonical events for the dashboard stream (P1 shape; P5 enriches)."""
    with session_scope() as session:
        stmt = select(Event).order_by(Event.discovered_at.desc()).limit(min(limit, 200))
        if event_type:
            stmt = stmt.where(Event.event_type == event_type)
        return [
            {
                "id": str(e.id),
                "title": e.title,
                "event_type": e.event_type,
                "occurred_at": e.occurred_at.isoformat() if e.occurred_at else None,
                "geo": e.geo,
                "tags": e.tags,
                "importance": float(e.importance) if e.importance is not None else None,
                "source_count": e.attrs.get("source_count", 1),
            }
            for e in session.execute(stmt).scalars()
        ]


@router.get("/api/v0/sources")
def sources_status() -> list[dict]:
    """Per-source freshness: last fetch + last stats, and the last ingest run."""
    with session_scope() as session:
        last_run = session.execute(
            select(AgentRun).order_by(AgentRun.started_at.desc()).limit(1)
        ).scalar_one_or_none()
        rows = session.execute(select(Source).order_by(Source.name)).scalars()
        return [
            {
                "name": s.name,
                "kind": s.kind,
                "active": s.is_active,
                "reliability": float(s.reliability),
                "last_fetch_at": s.config.get("last_fetch_at"),
                "last_stats": s.config.get("last_stats"),
                "last_worker_run": last_run.status if last_run else None,
            }
            for s in rows
        ]


@router.get("/api/v0/predictions")
def predictions(status: str | None = None, mode: str = "live", limit: int = 50) -> list[dict]:
    """Pre-registered predictions with outcomes (the ledger the dashboard rail shows)."""
    with session_scope() as session:
        stmt = (
            select(Prediction)
            .where(Prediction.mode == mode)
            .order_by(Prediction.registered_at.desc())
        )
        if status:
            stmt = stmt.where(Prediction.status == status)
        rows = session.execute(stmt.limit(min(limit, 200))).scalars().all()
        symbols = (
            {
                i.id: i.symbol
                for i in session.execute(
                    select(Instrument).where(
                        Instrument.id.in_([r.instrument_id for r in rows if r.instrument_id])
                    )
                ).scalars()
            }
            if rows
            else {}
        )
        return [
            {
                "id": str(p.id),
                "claim": p.claim,
                "instrument": symbols.get(p.instrument_id),
                "market": p.market,
                "direction": p.direction,
                "confidence": float(p.confidence),
                "magnitude_pct": [
                    float(p.magnitude_min_pct) if p.magnitude_min_pct is not None else None,
                    float(p.magnitude_max_pct) if p.magnitude_max_pct is not None else None,
                ],
                "horizon_end": p.horizon_end.isoformat(),
                "registered_at": p.registered_at.isoformat(),
                "status": p.status,
                "brier": float(p.brier) if p.brier is not None else None,
                "outcome": p.outcome,
                "falsifier": p.attrs.get("falsifier"),
            }
            for p in rows
        ]


@router.get("/api/v0/calibration")
def calibration(group_by: str = "agent", mode: str = "live") -> list[dict]:
    from sova.intelligence.scorer import calibration_table

    with session_scope() as session:
        return calibration_table(
            session, group_by="strategy" if group_by == "strategy" else "agent", mode=mode
        )


@router.get("/api/v0/calendar")
def calendar_status() -> list[dict]:
    from sova.knowledge import calendar

    return calendar.status_now()


@router.get("/api/v0/cost")
def cost(days: int = 30) -> dict:
    """LLM spend from agent_runs at list prices (intelligence/cost.py): per UTC day and per
    agent over the last `days` days, today's total, and the daily budget guard settings."""
    from datetime import UTC, datetime, timedelta

    from sova.intelligence.cost import day_start, spend

    days = max(1, min(int(days), 366))
    now = datetime.now(UTC)
    since = day_start(now) - timedelta(days=days - 1)
    settings = get_settings()
    with session_scope() as session:
        by_day = spend(session, since, now, by="day", settings=settings)
        by_agent = spend(session, since, now, by="agent", settings=settings)
        today = spend(session, day_start(now), now, by="agent", settings=settings)
    return {
        "since": since.isoformat(),
        "until": now.isoformat(),
        "days": days,
        "total_usd": round(by_day.total_usd, 6),
        "runs": by_day.runs,
        "today_usd": round(today.total_usd, 6),
        "budget_usd": settings.llm_daily_budget_usd,
        "hard_stop": settings.llm_budget_hard_stop,
        "by_day": [r.as_dict() for r in by_day.rows],
        "by_agent": [r.as_dict() for r in by_agent.rows],
        "unknown_models": by_day.unknown_models,
        "prices": "list prices; verify against your Bedrock bill",
    }


@router.get("/api/v0/decision/compare")
def decision_compare(days: int = 14, band: float = 0.6, provider: str = "jev") -> dict:
    """Jev shadow trial vs triage (Haiku) over the last `days` UTC days: importance
    correlation and mean absolute difference, agreement on the >= `band` promotion band
    (precision / recall of Jev against Haiku), event-type and injection-flag agreement,
    Jev latency and cost per event vs Haiku's, and Brier by importance band for the
    predictions that followed (docs/research/jev-typesafe-2026-10.md)."""
    from sova.intelligence.decision_shadow import compare_shadow

    days = max(1, min(int(days), 366))
    band = max(0.0, min(float(band), 1.0))
    with session_scope() as session:
        return compare_shadow(session, days=days, provider=provider[:20], band=band)


app = create_app()

# --- Forecast evaluation views (sova/api/forecast.py; intelligence/forecast_eval.py). Appended
# so the forecast workstream never edits the routes above: the sub-router joins the module
# `router` for every later create_app() and the module-level `app` built just above.
from sova.api.forecast import router as _forecast_router  # noqa: E402

router.include_router(_forecast_router)

from sova.api.v1 import router as _v1_router  # noqa: E402

# `app` includes `router` by reference, so one include serves both the module-level app and
# every later create_app(); a second include on `app` would register each route twice.
router.include_router(_v1_router)
