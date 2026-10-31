"""`forecast.daily` (weekdays 22:40 UTC by default, `SOVA_CRON_FORECAST`): after the US
bars job (21:15) and the 22:05/22:20/22:25 LLM passes, forecast the `forecast_core`
universe `forecast_horizon_sessions` sessions ahead and register the calls as predictions
(intelligence/forecast_agent.py). No LLM, so no budget guard; a few seconds of DB work.

Two agents per run: the persistence null (`forecast.persistence`, always) and TimesFM 2.5
(`forecast.timesfm`) when `SOVA_FORECAST_URL` points at the `ml` compose sidecar
(`make ml-up`; docs/research/deferred-for-host-limitations.md). A blank URL records
`skipped` for TimesFM; a URL that does not answer raises `JobFailed` after the null's
predictions were written, so the run shows `failed` with the null's output kept.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sova.config import Settings, get_settings
from sova.providers.base import SchedulerPort
from sova.providers.forecast import (
    ForecastProvider,
    ForecastUnavailable,
    PersistenceProvider,
    TimesFMHTTPProvider,
)
from sova.worker.jobs import JobFailed, _record_run

log = logging.getLogger("sova.jobs.forecast")

JOB_KEY = "forecast.daily"
TIMESFM_SKIP = "SOVA_FORECAST_URL not set; persistence null only (make ml-up, then set the URL)"


def forecast_providers(settings: Settings) -> list[ForecastProvider]:
    """The null first (it never fails), then TimesFM when the sidecar URL is configured."""
    providers: list[ForecastProvider] = [PersistenceProvider()]
    if settings.forecast_url:
        providers.append(
            TimesFMHTTPProvider(settings.forecast_url, timeout=settings.forecast_timeout_s)
        )
    return providers


def run_forecast_job(
    session,
    settings: Settings | None = None,
    now: datetime | None = None,
    providers: list[ForecastProvider] | None = None,
    run_fn=None,
) -> dict[str, Any]:
    """One pass over every provider; returns {provider_name: run summary}. Raises `JobFailed`
    (with the partial output attached) when a provider could not answer."""
    s = settings or get_settings()
    if run_fn is None:
        from sova.intelligence.forecast_agent import run_forecast as run_fn
    out: dict[str, Any] = {
        "horizon": s.forecast_horizon_sessions,
        "universe": s.forecast_universe,
    }
    if not s.forecast_url:
        out["timesfm"] = {"skipped": TIMESFM_SKIP}
    failures: list[str] = []
    for provider in providers if providers is not None else forecast_providers(s):
        try:
            rep = run_fn(
                session,
                provider,
                horizon=s.forecast_horizon_sessions,
                now=now,
                universe_key=s.forecast_universe,
                trigger="schedule",
            )
            out[provider.name] = rep.as_dict()
        except ForecastUnavailable as exc:
            log.error("forecast provider %s unavailable: %s", provider.name, exc)
            out[provider.name] = {"error": str(exc)}
            failures.append(f"{provider.name}: {exc}")
    if failures:
        raise JobFailed("; ".join(failures), output=out)
    return out


def job_forecast_daily() -> None:
    _record_run(JOB_KEY, "Daily forecast (TimesFM 2.5 + persistence null)", run_forecast_job)


def register_forecast_jobs(scheduler: SchedulerPort, settings: Settings | None = None) -> None:
    s = settings or get_settings()
    scheduler.add_cron_job(JOB_KEY, s.cron_forecast, job_forecast_daily)
