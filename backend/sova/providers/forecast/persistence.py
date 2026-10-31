"""Persistence null: the forecast every model must beat.

Median path = the last observed value, flat (a random walk's best point forecast).
Bands come from realized volatility: with `sigma` the sample standard deviation of the
last `vol_lookback` log returns, the level-q quantile `k` steps ahead is
`last * exp(z_q * sigma * sqrt(k))` (lognormal diffusion, square-root-of-time scaling).
That makes the null honestly probabilistic: when the market is calm its bands are tight,
when it is wild they are wide, and the scorer can tell whether TimesFM's bands are
better calibrated than "no information beyond recent vol".

Registered under agent `forecast.persistence` by `intelligence/forecast_agent.py`.
Since its median move is always 0 %, its direction call is always `neutral` with
confidence = P(|move| <= band) under its own distribution - the climatology baseline.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence

from sova.providers.forecast.base import (
    Forecast,
    ForecastProvider,
    ForecastUnavailable,
    Series,
    validate_request,
)

DEFAULT_VOL_LOOKBACK = 60  # ~ one quarter of daily returns
MIN_POINTS = 20
SIGMA_FLOOR = 1e-6  # a constant series still gets (degenerate, ordered) bands

_NORMAL = statistics.NormalDist()


def realized_vol(values: Sequence[float], lookback: int = DEFAULT_VOL_LOOKBACK) -> float:
    """Sample std of log returns over the last `lookback` returns. Non-positive points
    (zero / negative prices, bad ticks) are DROPPED before the logs are taken, so the series
    must keep >= 3 positive points; a constant series returns `SIGMA_FLOOR`."""
    xs = [float(v) for v in values if float(v) > 0]
    if len(xs) < 3:
        raise ForecastUnavailable("persistence: need >= 3 positive points for realized vol")
    rets = [math.log(b / a) for a, b in zip(xs[:-1], xs[1:], strict=True)]
    rets = rets[-max(2, int(lookback)) :]
    sigma = statistics.stdev(rets) if len(rets) >= 2 else 0.0
    return max(float(sigma), SIGMA_FLOOR)


class PersistenceProvider(ForecastProvider):
    name = "persistence"

    def __init__(self, vol_lookback: int = DEFAULT_VOL_LOOKBACK, min_points: int = MIN_POINTS):
        self._lookback = int(vol_lookback)
        self._min_points = int(min_points)
        self.model = f"persistence-vol{self._lookback}"

    def forecast(
        self,
        series: Sequence[Series],
        horizon: int,
        quantiles: Sequence[float] | None = None,
    ) -> list[Forecast]:
        horizon, levels = validate_request(series, horizon, quantiles)
        out: list[Forecast] = []
        for s in series:
            if len(s.values) < self._min_points:
                raise ForecastUnavailable(
                    f"persistence: {s.id!r} has {len(s.values)} points, needs >= {self._min_points}"
                )
            if s.last <= 0:
                raise ForecastUnavailable(f"persistence: {s.id!r} last value must be positive")
            sigma = realized_vol(s.values, self._lookback)
            paths = {
                q: [
                    s.last * math.exp(_NORMAL.inv_cdf(q) * sigma * math.sqrt(k))
                    for k in range(1, horizon + 1)
                ]
                for q in levels
            }
            out.append(
                Forecast(
                    id=s.id,
                    horizon=horizon,
                    quantiles=paths,
                    model=self.model,
                    mean=[s.last] * horizon,
                    raw={"sigma_daily": sigma, "vol_lookback": self._lookback},
                )
            )
        return out
