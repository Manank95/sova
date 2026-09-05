from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select, text

import sova
from sova.config import get_settings
from sova.db import session_scope
from sova.models import AgentRun, Event, Prediction, Source, Strategy

app = FastAPI(title="Sova", version=sova.__version__)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/version")
def version() -> dict:
    return {"name": "sova", "version": sova.__version__, "mode": "paper"}


@app.get("/health")
def health() -> dict:
    try:
        with session_scope() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "up"}
    except Exception as exc:  # pragma: no cover - depends on environment
        return {"status": "degraded", "database": f"down: {type(exc).__name__}"}


@app.get("/api/v0/summary")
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


@app.get("/api/v0/events/recent")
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


@app.get("/api/v0/sources")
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
