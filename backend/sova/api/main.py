from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select, text

import sova
from sova.config import get_settings
from sova.db import session_scope
from sova.models import AgentRun, Event, Instrument, Prediction, Source, Strategy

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


@app.get("/api/v0/predictions")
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


@app.get("/api/v0/calibration")
def calibration(group_by: str = "agent", mode: str = "live") -> list[dict]:
    from sova.intelligence.scorer import calibration_table

    with session_scope() as session:
        return calibration_table(
            session, group_by="strategy" if group_by == "strategy" else "agent", mode=mode
        )


@app.get("/api/v0/calendar")
def calendar_status() -> list[dict]:
    from sova.knowledge import calendar

    return calendar.status_now()
