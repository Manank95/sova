"""`/api/v0/forecast/*`: read-only views of the forecast agents' evaluation
(intelligence/forecast_eval.py). Mounted from api/main.py; computes on read, stores nothing."""

from __future__ import annotations

from fastapi import APIRouter

from sova.db import session_scope

router = APIRouter(prefix="/api/v0/forecast", tags=["forecast"])

MAX_DAYS = 3660


@router.get("/compare")
def forecast_compare(
    days: int | None = None, symbols: str | None = None, model: str | None = None
) -> dict:
    """The stored TimesFM rows (sidecar removed 2026-12-05) vs the persistence null, like
    for like: per-agent and per-symbol 3-way
    Brier / CRPS / coverage / directional hit over scored rows registered in the last
    `days` days (all when omitted), the paired differences with bootstrap 90 % CIs, the gate
    verdict (NOT_READY / PASS / FAIL) and the open predictions' standing labelled `unscored`
    (docs/research/forecast-timesfm-2026-10.md)."""
    from sova.intelligence.forecast_eval import compare

    if days is not None:
        days = max(1, min(int(days), MAX_DAYS))
    wanted = [s.strip() for s in (symbols or "").split(",") if s.strip()] or None
    with session_scope() as session:
        return compare(session, days=days, symbols=wanted, model=(model or "").strip() or None)


@router.get("/gate")
def forecast_gate(days: int | None = None, model: str | None = None) -> dict:
    """Just the gate verdict (`forecast_eval.gate_status`): what any reader of the forecasts
    must check first."""
    from sova.intelligence.forecast_eval import gate_status

    if days is not None:
        days = max(1, min(int(days), MAX_DAYS))
    with session_scope() as session:
        return gate_status(session, days=days, model=(model or "").strip() or None)
