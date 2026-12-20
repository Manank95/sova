"""P5 M7 routes: access options, the caller's Display choices, the Operations reads and the
forecast evaluation (which lived under `/api/v0` until that prefix was removed).

Everything under `/ops` and `/access` takes `Admin`: an invited user, and an admin
previewing one, get 403. They only read (no reason, no Idempotency-Key, no audit row).
`PUT /me/display` is the one write: the caller's own row, refused while previewing
(`access.save_display`), not audited because a look is not a permission.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.orm import Session

from sova.api.v1 import access, ops, rows, users
from sova.api.v1.access import Admin, Caller
from sova.api.v1.schemas import (
    AccessOptions,
    AuditLogPage,
    CostBy,
    CostRange,
    DisplayPrefs,
    OpsAgentsOut,
    OpsBudgetOut,
    OpsCostOut,
    OpsDataQualityOut,
    OpsDoctorOut,
    OpsJobRunsPage,
    OpsJobsOut,
)
from sova.config import get_settings
from sova.db import session_scope

router = APIRouter()

PageLimit = Annotated[int, Query(ge=1, le=rows.MAX_LIMIT)]
FORECAST_MAX_DAYS = 3660


@contextmanager
def _read() -> Iterator[Session]:
    """One short session; a cursor this API did not issue is a 400."""
    with session_scope() as session:
        try:
            yield session
        except rows.BadCursor as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------------------------------------------ identity and access
@router.get("/access/options", response_model=AccessOptions)
def get_access_options(p: Admin) -> AccessOptions:
    """What an access row can hold: grantable sections, admin-only areas with the reason,
    report kinds, and the bounds `PATCH /users/{id}/access` validates against."""
    with session_scope() as session:
        return users.access_options(session)


@router.put("/me/display", response_model=DisplayPrefs)
def put_my_display(body: DisplayPrefs, p: Caller) -> DisplayPrefs:
    """Save the caller's Display choices (all six) on their own user row. 403 while
    previewing another user; 422 for a value outside the shipped sets."""
    with session_scope() as session:
        return access.save_display(session, p, body)


# --------------------------------------------------------------------------------- ops
@router.get("/ops/jobs", response_model=OpsJobsOut)
def ops_jobs(p: Admin) -> OpsJobsOut:
    with session_scope() as session:
        return ops.jobs(session, get_settings())


@router.get("/ops/jobs/{key}/runs", response_model=OpsJobRunsPage)
def ops_job_runs(
    key: str,
    p: Admin,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> OpsJobRunsPage:
    with _read() as session:
        return ops.job_runs(session, key[:100], cursor, limit)


@router.get("/ops/doctor", response_model=OpsDoctorOut)
def ops_doctor(p: Admin) -> OpsDoctorOut:
    """`sova doctor` as data, without the model probe; one answer is kept for 60 s. Runs
    outside any database session of its own (each probe opens what it needs)."""
    return ops.doctor(get_settings())


@router.get("/ops/cost", response_model=OpsCostOut)
def ops_cost(p: Admin, range: CostRange = "today", by: CostBy = "agent") -> OpsCostOut:
    with session_scope() as session:
        return ops.cost_report(session, get_settings(), range, by)


@router.get("/ops/budget", response_model=OpsBudgetOut)
def ops_budget(p: Admin) -> OpsBudgetOut:
    with session_scope() as session:
        return ops.budget(session, p, get_settings())


@router.get("/ops/agents", response_model=OpsAgentsOut)
def ops_agents(
    p: Admin, days: Annotated[int, Query(ge=1, le=366)] = 30, all: bool = False
) -> OpsAgentsOut:
    with session_scope() as session:
        return ops.agents(session, get_settings(), days=days, include_all=all)


@router.get("/ops/data-quality", response_model=OpsDataQualityOut)
def ops_data_quality(p: Admin) -> OpsDataQualityOut:
    with session_scope() as session:
        return ops.data_quality(session, get_settings())


@router.get("/ops/audit-log", response_model=AuditLogPage)
def ops_audit_log(
    p: Admin,
    actor: Annotated[str | None, Query(max_length=100)] = None,
    action: Annotated[str | None, Query(max_length=100)] = None,
    object_type: Annotated[str | None, Query(max_length=60)] = None,
    object_id: Annotated[str | None, Query(max_length=100)] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    id: Annotated[int | None, Query(ge=1, le=2**62)] = None,
    cursor: str | None = None,
    limit: PageLimit = rows.DEFAULT_LIMIT,
) -> AuditLogPage:
    """Newest first. `actor`: an actor kind (user, agent, system, risk_engine) or an exact
    actor id; `action`: exact, or a prefix ending in `*`; `id`: one pasted row id."""
    with _read() as session:
        return ops.audit_log(
            session,
            actor=actor,
            action=action,
            object_type=object_type,
            object_id=object_id,
            since=since,
            until=until,
            row_id=id,
            cursor=cursor,
            limit=limit,
        )


# ------------------------------------------------------------------------------ forecast
def _days(days: int | None) -> int | None:
    return None if days is None else max(1, min(int(days), FORECAST_MAX_DAYS))


@router.get("/ops/forecast/compare")
def ops_forecast_compare(
    p: Admin,
    days: int | None = None,
    symbols: Annotated[str | None, Query(max_length=2000)] = None,
    model: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    """The stored TimesFM rows (sidecar removed 2026-12-05) against the persistence null,
    like for like, as `sova forecast compare` computes it (`forecast_eval.compare`):
    computed on read, stores nothing. The body is that report, unchanged."""
    from sova.intelligence.forecast_eval import compare

    wanted = [s.strip() for s in (symbols or "").split(",") if s.strip()] or None
    with session_scope() as session:
        return compare(
            session, days=_days(days), symbols=wanted, model=(model or "").strip() or None
        )


@router.get("/ops/forecast/gate")
def ops_forecast_gate(
    p: Admin,
    days: int | None = None,
    model: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    """Just the gate verdict (`forecast_eval.gate_status`): NOT_READY / PASS / FAIL."""
    from sova.intelligence.forecast_eval import gate_status

    with session_scope() as session:
        return gate_status(session, days=_days(days), model=(model or "").strip() or None)
