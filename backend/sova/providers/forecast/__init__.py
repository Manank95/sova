"""Forecast port and adapters (docs/research/deferred-for-host-limitations.md, TimesFM row).

`get_forecast_provider(settings)` returns the TimesFM sidecar client when
`SOVA_FORECAST_URL` is set and the persistence null otherwise; `name="persistence"` /
`name="timesfm"` force one (the job runs both so the scorer always has the null)."""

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
from sova.providers.forecast.timesfm_http import TimesFMHTTPProvider

PROVIDER_NAMES = ("timesfm", "persistence")


def get_forecast_provider(settings: Settings, name: str | None = None) -> ForecastProvider:
    name = (name or "").strip().lower() or ("timesfm" if settings.forecast_url else "persistence")
    if name == "persistence":
        return PersistenceProvider()
    if name == "timesfm":
        if not settings.forecast_url:
            raise ValueError(
                "SOVA_FORECAST_URL is not set; start the sidecar with `make ml-up` and set "
                "SOVA_FORECAST_URL=http://127.0.0.1:8100"
            )
        return TimesFMHTTPProvider(settings.forecast_url, timeout=settings.forecast_timeout_s)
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
    "TimesFMHTTPProvider",
    "get_forecast_provider",
    "normalise_quantiles",
    "realized_vol",
    "validate_request",
]
