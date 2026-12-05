"""Forecast port and adapters.

`get_forecast_provider(settings)` returns the persistence baseline, the only adapter today.
To add a forecaster: subclass `ForecastProvider` (base.py), add its name to
`PROVIDER_NAMES` and a branch here; `worker/forecast_jobs.forecast_providers` decides what
the daily job runs. The TimesFM HTTP sidecar adapter was removed on 2026-12-05
(docs/operations.md "Forecast sidecar (removed 2026-12-05)")."""

from sova.config import Settings
from sova.providers.forecast.base import (
    DEFAULT_QUANTILES,
    MAX_HORIZON,
    Forecast,
    ForecastProvider,
    ForecastUnavailable,
    Series,
    normalise_quantiles,
    validate_request,
)
from sova.providers.forecast.persistence import PersistenceProvider, realized_vol

PROVIDER_NAMES = ("persistence",)


def get_forecast_provider(settings: Settings, name: str | None = None) -> ForecastProvider:
    name = (name or "").strip().lower() or "persistence"
    if name == "persistence":
        return PersistenceProvider()
    raise ValueError(f"unknown forecast provider {name!r}; known: {PROVIDER_NAMES}")


__all__ = [
    "DEFAULT_QUANTILES",
    "MAX_HORIZON",
    "PROVIDER_NAMES",
    "Forecast",
    "ForecastProvider",
    "ForecastUnavailable",
    "PersistenceProvider",
    "Series",
    "get_forecast_provider",
    "normalise_quantiles",
    "realized_vol",
    "validate_request",
]
