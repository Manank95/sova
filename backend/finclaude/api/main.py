from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select, text

import finclaude
from finclaude.config import get_settings
from finclaude.db import session_scope
from finclaude.models import Event, Prediction, Strategy

app = FastAPI(title="fin-claude", version=finclaude.__version__)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/version")
def version() -> dict:
    return {"name": "fin-claude", "version": finclaude.__version__, "mode": "paper"}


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
            select(func.count())
            .select_from(Prediction)
            .where(Prediction.status == "open")
        ).scalar_one()

        return {
            "events": count(Event),
            "predictions_total": count(Prediction),
            "predictions_open": open_predictions,
            "strategies": count(Strategy),
            "execution_mode": "paper",
        }
