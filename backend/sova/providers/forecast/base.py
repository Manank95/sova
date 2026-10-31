"""ForecastProvider port: probabilistic multi-step forecasts for numeric series.

A forecast is a set of quantile paths over `horizon` steps; the point forecast is the
median (q = 0.5) path. Adapters: `timesfm_http.TimesFMHTTPProvider` (TimesFM 2.5 running
CPU-only in the `ml` compose sidecar, docs/research/deferred-for-host-limitations.md) and
`persistence.PersistenceProvider`, the null every forecaster has to beat: flat last value
with bands from realized volatility.

The port knows nothing about instruments, bars or calendars: `intelligence/forecast_agent.py`
turns stored closes into `Series` and quantile paths into scoreable predictions, and the
scorer grades those like any other agent's - that is the calibration gate. Nothing reads
the forecasts for trading until an agent has earned calibration (project plan P3/P4).
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# TimesFM 2.5's quantile heads (deciles). The persistence null produces the same set so
# the two agents are compared like for like.
DEFAULT_QUANTILES: tuple[float, ...] = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
MAX_HORIZON = 128  # the sidecar compiles TimesFM for this many steps; plenty for sessions


class ForecastUnavailable(RuntimeError):
    """The model could not answer: sidecar down or still loading, network error, a malformed
    reply, or a request it rejected. Callers record the miss and move on."""


def normalise_quantiles(quantiles: Sequence[float] | None) -> tuple[float, ...]:
    """Sorted, de-duplicated quantile levels in (0, 1) with the median always present
    (the point forecast is the median path)."""
    levels = {round(float(q), 4) for q in (quantiles or DEFAULT_QUANTILES)}
    levels.add(0.5)
    for q in levels:
        if not 0.0 < q < 1.0:
            raise ValueError(f"quantile levels must lie in (0, 1); got {q}")
    return tuple(sorted(levels))


@dataclass
class Series:
    """One univariate input series, oldest value first. `freq` is a hint ('D' = one value
    per session/day); TimesFM 2.5 ignores it, other models may not."""

    id: str
    values: list[float]
    freq: str = "D"

    def __post_init__(self) -> None:
        self.id = str(self.id)
        self.values = [float(v) for v in self.values]
        if len(self.values) < 2:
            raise ValueError(f"series {self.id!r} needs at least 2 values")
        if any(not math.isfinite(v) for v in self.values):
            raise ValueError(f"series {self.id!r} contains non-finite values")

    @property
    def last(self) -> float:
        return self.values[-1]


@dataclass
class Forecast:
    """Quantile paths for one series: `quantiles[q][k]` is the level-q quantile of the value
    `k + 1` steps ahead. `point` is the median path; `mean` is the model's mean path when it
    reports one (TimesFM does; persistence returns the flat last value)."""

    id: str
    horizon: int
    quantiles: dict[float, list[float]]
    model: str
    mean: list[float] | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.horizon = int(self.horizon)
        if self.horizon < 1:
            raise ValueError("horizon must be >= 1")
        self.quantiles = {
            round(float(q), 4): [float(v) for v in path] for q, path in self.quantiles.items()
        }
        if 0.5 not in self.quantiles:
            raise ValueError(f"forecast {self.id!r} has no median path")
        for q, path in self.quantiles.items():
            if len(path) != self.horizon:
                raise ValueError(
                    f"forecast {self.id!r}: quantile {q} path has {len(path)} steps, "
                    f"expected {self.horizon}"
                )
            if any(not math.isfinite(v) for v in path):
                raise ValueError(f"forecast {self.id!r}: quantile {q} path is not finite")
        if self.mean is not None:
            self.mean = [float(v) for v in self.mean]
            if len(self.mean) != self.horizon:
                raise ValueError(f"forecast {self.id!r}: mean path length mismatch")

    @property
    def point(self) -> list[float]:
        return self.quantiles[0.5]

    @property
    def levels(self) -> list[float]:
        return sorted(self.quantiles)

    def at(self, step: int, q: float = 0.5) -> float:
        """Quantile `q` of the value `step` steps ahead (1-based)."""
        if not 1 <= step <= self.horizon:
            raise ValueError(f"step must be within 1..{self.horizon}")
        return self.quantiles[round(float(q), 4)][step - 1]

    def step_quantiles(self, step: int) -> dict[float, float]:
        """{level: value} at `step` (1-based), levels ascending."""
        return {q: self.at(step, q) for q in self.levels}

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "horizon": self.horizon,
            "model": self.model,
            "point": list(self.point),
            "mean": list(self.mean) if self.mean is not None else None,
            "quantiles": {f"{q:g}": list(path) for q, path in sorted(self.quantiles.items())},
        }


def validate_request(series: Sequence[Series], horizon: int, quantiles: Sequence[float] | None):
    """Shared argument checks for every adapter; returns (horizon, quantile levels)."""
    if not series:
        raise ValueError("forecast() needs at least one series")
    ids = [s.id for s in series]
    if len(set(ids)) != len(ids):
        raise ValueError("series ids must be unique within one request")
    horizon = int(horizon)
    if not 1 <= horizon <= MAX_HORIZON:
        raise ValueError(f"horizon must be within 1..{MAX_HORIZON}")
    return horizon, normalise_quantiles(quantiles)


class ForecastProvider(ABC):
    """`forecast(series, horizon, quantiles)` -> one `Forecast` per input series, same order.
    Raises `ForecastUnavailable` when the model cannot answer and `ValueError` for a bad
    request. `model` identifies the weights (used in prediction attrs and agent config)."""

    name: str
    model: str = ""

    @abstractmethod
    def forecast(
        self,
        series: Sequence[Series],
        horizon: int,
        quantiles: Sequence[float] | None = None,
    ) -> list[Forecast]: ...
