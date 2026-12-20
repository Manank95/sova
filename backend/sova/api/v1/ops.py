"""Operations reads (admin): the worker's health and what the models cost. Service
functions for `/api/v1/ops/*` and for the `ops_health` / `llm_cost` tools."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

import sova
from sova.api.v1 import activity
from sova.api.v1.schemas import LlmBudget, OpsHealth, WorkerHealth
from sova.config import Settings


def health(session: Session, settings: Settings, now: datetime | None = None) -> OpsHealth:
    from sova.intelligence.cost import spend_today
    from sova.worker import heartbeat as hb

    now = now or datetime.now(UTC)
    beat = hb.read_heartbeat(hb.heartbeat_path(settings))
    age = hb.heartbeat_age(beat, now)
    problems = hb.problems_of(beat)
    spent = float(spend_today(session, now, settings=settings).total_usd)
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
        running=activity.running(session, now),
    )


def cost(session: Session, settings: Settings, days: int = 1, by: str = "agent") -> dict[str, Any]:
    """Priced LLM usage of the last `days` UTC days (1 = today), as `sova cost` prints."""
    from sova.intelligence.cost import day_start, spend

    now = datetime.now(UTC)
    since = day_start(now) - timedelta(days=max(1, int(days)) - 1)
    return spend(session, since, now + timedelta(seconds=1), by=by, settings=settings).as_dict()
