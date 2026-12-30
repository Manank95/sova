"""Model-only forecast agents turn stored daily closes into pre-registered, scoreable
predictions: the persistence null (`forecast.persistence`) today, and until 2026-11-22
TimesFM (`forecast.timesfm`; sidecar code removed 2026-12-05, its stored rows stay and are
still read by `forecast_eval`). No LLM, no news: the only evidence is the series itself,
recorded in a per-run `market.forecast_run` event the predictions cite (the pattern
strategies use for their data packs), so provenance stays intact
and the retrospection scorer grades these agents exactly like the research roles. That is
the calibration gate (docs/decisions/ADR-0003): nothing reads these forecasts for trading
until `sova score` shows the model beating the null on Brier / reliability.

Mapping from quantile paths to a prediction (per series, at step h = horizon):

- `last`   the last CLOSED daily bar (a bar whose session close is still ahead of `now`
           is dropped); `median` = the q0.5 path at step h; `move` = median/last - 1.
- direction  `up` when move >= +0.5 %, `down` when move <= -0.5 %, else `neutral`. The
           0.5 % is `scorer.NEUTRAL_BAND_PCT`, the band the scorer itself uses to call the
           realized direction, so the call and its grading share one definition.
- confidence  the model's own probability of the graded outcome, read off the forecast
           CDF at step h: F is the piecewise-linear interpolation of the decile paths
           (q0.1..q0.9), extrapolated linearly in the tails. up -> 1 - F(last * 1.005);
           down -> F(last * 0.995); neutral -> F(last * 1.005) - F(last * 0.995). Clamped to
           [0.05, 0.95]. A directional call therefore always has confidence >= 0.5 (its
           median sits beyond the band) and a wider spread lowers it - which is exactly
           what Brier/reliability should punish or reward.
- magnitude  directional: [0.5 %, |far-decile move|] with the far decile q0.9 for up and
           q0.1 for down (floored at 0.5 % so min <= max); neutral: [None, 0.5 %] so the
           scorer's `magnitude_in_band` means "stayed inside the band". The scorer reads
           `magnitude_min_pct` as the neutral band, hence 0.5 and never a smaller number.
- horizon_end  the session close h sessions after the last bar's session on the
           instrument's calendar (`calendar.market_for`); CRYPTO = h x 24 h.
- horizon_start  the last bar's close, so the scorer's p0 is the close the model saw.
- attrs    model id, the decile values at h, the full decile paths, F(last), context size.

Skips (never a failure): no instrument row, < 300 daily bars, last close older than
4 days (the bars job did not run; a forecast anchored on a stale close would be graded
against a window the model never saw), or an identical open prediction (same agent,
instrument and horizon_end) - the job is idempotent per session.

Judging TimesFM against the null (ledger B36, resolved 2026-11-01): the scorer's binary
Brier on `confidence` is structurally biased TOWARD the always-neutral persistence agent.
The null's confidence is P(stays inside the +-0.5 % band), typically 0.1-0.2, so its Brier
when the band breaks is ~p^2 and when it holds ~(1-p)^2 - averaging near p(1-p) ~ 0.1-0.2 -
while a calibrated directional call at 0.56 scores ~0.25 on the same metric. A lower Brier
for persistence therefore does not mean it forecasts better. The gate is therefore defined
in `intelligence/forecast_eval.py` on like-for-like metrics computed on read from `attrs`:
a THREE-WAY Brier from each model's P(up) / P(neutral) / P(down) (`three_way_probs`, the
same CDF reading as `confidence` but unclamped and for all three classes) and the CRPS of
the stored quantile path at h (`sova forecast compare`, `GET /api/v1/ops/forecast/compare`).
`confidence` stays as defined above so the existing scorer / calibration table keep
working. Nothing reads the forecasts until `forecast_eval.gate_status` says PASS.

Self-describing rows: every prediction's `attrs` carries what the evaluator needs - model
id, `context_bars` (closes actually fed; `context_requested` is the cap), `quantiles_at_h`
as {level: price}, `quantile_paths`, `last_close`, `horizon_sessions`, `neutral_band_pct`
and (since 2026-11-01) `p_up` / `p_neutral` / `p_down`, `band_lo` / `band_hi` prices and
`attrs_schema`. `forecast_eval` tolerates the older rows (it recomputes the probabilities).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.intelligence.agents import ensure_agent, finish_run, start_run
from sova.intelligence.predictions import (
    PredictionSpec,
    PredictionValidationError,
    register_prediction,
)
from sova.intelligence.scorer import NEUTRAL_BAND_PCT
from sova.knowledge import calendar as mcal
from sova.models import Agent, Bar, Event, Instrument, Prediction
from sova.providers.forecast.base import (
    DEFAULT_QUANTILES,
    Forecast,
    ForecastProvider,
    Series,
)

log = logging.getLogger(__name__)

AGENT_KIND = "research"
RUN_EVENT_TYPE = "market.forecast_run"
UNIVERSE_KEY = "forecast_core"
UNIVERSES_PATH = Path(__file__).resolve().parents[1] / "knowledge" / "seed" / "universes.yaml"
MIN_HISTORY_BARS = 300
CONTEXT_BARS = 1024  # closes offered to a provider (what TimesFM saw); the null uses its own
MAX_STALE = timedelta(days=4)  # Friday close is still fresh on a Monday-evening run
MIN_CONFIDENCE, MAX_CONFIDENCE = 0.05, 0.95
BAND_PCT = NEUTRAL_BAND_PCT
ATTRS_SCHEMA = "forecast/2"  # attrs layout version; forecast_eval tolerates rows without it


def agent_key_for(provider_name: str) -> str:
    return f"forecast.{provider_name}"


def universe_symbols(key: str = UNIVERSE_KEY) -> list[str]:
    """Symbols of a named universe from the seed pack (`universes.yaml`), de-duplicated."""
    data = yaml.safe_load(UNIVERSES_PATH.read_text()) or {}
    spec = (data.get("universes") or {}).get(key)
    if spec is None:
        raise KeyError(f"unknown universe {key!r} in {UNIVERSES_PATH.name}")
    return list(dict.fromkeys(str(s) for s in (spec.get("symbols") or [])))


# ------------------------------------------------------------------ quantile math
def quantile_cdf(points: Mapping[float, float], x: float) -> float:
    """P(X <= x) from quantile points {level: value}: linear between the points, linear
    extrapolation in the tails (slope of the outermost non-flat segment), clamped to [0, 1].
    Levels are sorted and values made monotone first (quantile crossing in a model output);
    on a tie the highest level whose value is <= x wins (right-continuous CDF)."""
    levels = sorted(float(q) for q in points)
    if not levels:
        raise ValueError("quantile_cdf needs at least one quantile point")
    values: list[float] = []
    for q in levels:
        v = float(points[q])
        values.append(max(v, values[-1]) if values else v)
    slopes = [
        (levels[i + 1] - levels[i]) / (values[i + 1] - values[i])
        if values[i + 1] > values[i]
        else None
        for i in range(len(levels) - 1)
    ]
    if x < values[0]:
        slope = next((s for s in slopes if s is not None), None)
        return max(0.0, min(1.0, levels[0] - (values[0] - x) * slope)) if slope else 0.0
    if x > values[-1]:
        slope = next((s for s in reversed(slopes) if s is not None), None)
        return max(0.0, min(1.0, levels[-1] + (x - values[-1]) * slope)) if slope else 1.0
    j = max(i for i, v in enumerate(values) if v <= x)
    if j == len(values) - 1 or values[j] == x:
        return levels[j]
    return levels[j] + (x - values[j]) / (values[j + 1] - values[j]) * (levels[j + 1] - levels[j])


def three_way_probs(
    q_at_h: Mapping[float | str, float], last: float, band_pct: float = BAND_PCT
) -> dict[str, float]:
    """P(up), P(neutral), P(down) of the close at the horizon step relative to `last` and
    the +-`band_pct` band, read off the quantile CDF (`quantile_cdf`): down = F(last*(1-b)),
    up = 1 - F(last*(1+b)), neutral = the rest. Unclamped (unlike `confidence`), sums to 1.
    Accepts string levels ("0.1") as stored in prediction attrs."""
    if last <= 0:
        raise ValueError("last close must be positive")
    levels = {round(float(q), 4): float(v) for q, v in q_at_h.items()}
    if not levels:
        raise ValueError("three_way_probs needs at least one quantile point")
    hi, lo = last * (1 + band_pct / 100.0), last * (1 - band_pct / 100.0)
    f_hi = quantile_cdf(levels, hi)
    f_lo = min(quantile_cdf(levels, lo), f_hi)
    return {"up": 1.0 - f_hi, "neutral": f_hi - f_lo, "down": f_lo}


@dataclass
class Call:
    """One series' prediction-shaped reading of a forecast at the horizon step."""

    symbol: str
    direction: str
    confidence: float
    last_close: float
    median: float
    median_move_pct: float
    magnitude_min_pct: float | None
    magnitude_max_pct: float | None
    quantiles_at_h: dict[float, float]
    cdf_at_last: float
    probs: dict[str, float] = field(default_factory=dict)  # up / neutral / down, unclamped
    band_pct: float = BAND_PCT

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction,
            "confidence": round(self.confidence, 4),
            "last_close": self.last_close,
            "median": round(self.median, 6),
            "median_move_pct": round(self.median_move_pct, 4),
            "magnitude_min_pct": self.magnitude_min_pct,
            "magnitude_max_pct": self.magnitude_max_pct,
            "quantiles_at_h": {f"{q:g}": round(v, 6) for q, v in self.quantiles_at_h.items()},
            "cdf_at_last": round(self.cdf_at_last, 4),
            "p_up": round(self.probs.get("up", 0.0), 4),
            "p_neutral": round(self.probs.get("neutral", 0.0), 4),
            "p_down": round(self.probs.get("down", 0.0), 4),
            "band_pct": self.band_pct,
        }


def call_from_quantiles(
    symbol: str, last: float, q_at_h: Mapping[float, float], band_pct: float = BAND_PCT
) -> Call:
    """Direction, confidence and magnitude band from the quantile values at the horizon
    step (module docstring, "Mapping")."""
    if last <= 0:
        raise ValueError("last close must be positive")
    levels = {round(float(q), 4): float(v) for q, v in q_at_h.items()}
    if 0.5 not in levels:
        raise ValueError("quantiles at horizon must include the median (0.5)")
    median = levels[0.5]
    move = (median / last - 1.0) * 100.0
    hi, lo = last * (1 + band_pct / 100.0), last * (1 - band_pct / 100.0)
    f_hi, f_lo = quantile_cdf(levels, hi), quantile_cdf(levels, lo)
    if move >= band_pct:
        direction, p = "up", 1.0 - f_hi
        far = (max(levels.values()) / last - 1.0) * 100.0
        band = (band_pct, round(max(band_pct, far), 4))
    elif move <= -band_pct:
        direction, p = "down", f_lo
        far = (1.0 - min(levels.values()) / last) * 100.0
        band = (band_pct, round(max(band_pct, far), 4))
    else:
        direction, p = "neutral", f_hi - f_lo
        band = (None, band_pct)
    p = max(MIN_CONFIDENCE, min(MAX_CONFIDENCE, p))
    return Call(
        symbol=symbol,
        direction=direction,
        confidence=p,
        last_close=last,
        median=median,
        median_move_pct=move,
        magnitude_min_pct=band[0],
        magnitude_max_pct=band[1],
        quantiles_at_h=dict(sorted(levels.items())),
        cdf_at_last=quantile_cdf(levels, last),
        probs=three_way_probs(levels, last, band_pct),
        band_pct=band_pct,
    )


# ---------------------------------------------------------------------- calendar
def horizon_end_after(market: str, last_close: datetime, horizon: int) -> datetime:
    """Close of the `horizon`-th session after the session that closed at `last_close`.
    CRYPTO (24x7, daily bars close at 00:00 UTC) = `horizon` x 24 h; other markets walk the
    exchange calendar and take that session's close (`calendar.next_close`)."""
    h = max(1, int(horizon))
    if last_close.tzinfo is None:
        last_close = last_close.replace(tzinfo=UTC)
    if market == "CRYPTO":
        return last_close + timedelta(days=h)
    d0 = last_close.astimezone(UTC).date()
    days = mcal.sessions_between(market, d0 + timedelta(days=1), d0 + timedelta(days=3 * h + 14))
    if len(days) < h:  # calendar coverage ran out: fall back to weekdays
        return last_close + timedelta(days=h + 2 * ((h + d0.weekday()) // 5))
    target = days[h - 1]
    return mcal.next_close(market, datetime.combine(target, dtime(0, 0), tzinfo=UTC))


# -------------------------------------------------------------------------- bars
@dataclass
class SeriesInput:
    instrument: Instrument
    market: str
    bars: list[Bar]
    last_close_at: datetime

    @property
    def closes(self) -> list[float]:
        return [float(b.close) for b in self.bars]

    @property
    def last(self) -> Bar:
        return self.bars[-1]


def load_series(
    session: Session,
    symbol: str,
    now: datetime,
    min_bars: int = MIN_HISTORY_BARS,
    context: int = CONTEXT_BARS,
    max_stale: timedelta = MAX_STALE,
) -> tuple[SeriesInput | None, str | None]:
    """The last `context` CLOSED 1d bars for `symbol`, or (None, reason) when it must be
    skipped (module docstring, "Skips")."""
    inst = (
        session.execute(
            select(Instrument).where(Instrument.symbol == symbol, Instrument.is_active.is_(True))
        )
        .scalars()
        .first()
    )
    if inst is None:
        return None, "no active instrument row"
    rows = (
        session.execute(
            select(Bar)
            .where(Bar.instrument_id == inst.id, Bar.timeframe == "1d")
            .order_by(Bar.ts.desc())
            .limit(max(context, min_bars) + 2)
        )
        .scalars()
        .all()
    )
    bars = list(reversed(rows))
    market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange or "")
    while bars and mcal.bar_close_time(market, bars[-1].ts) > now:
        bars.pop()  # today's bar whose session has not closed yet is a live print, not a close
    if len(bars) < min_bars:
        return None, f"insufficient history ({len(bars)} < {min_bars} closed daily bars)"
    bars = bars[-context:]
    if any(float(b.close) <= 0 for b in bars):
        return None, "non-positive close in the window"
    last_close_at = mcal.bar_close_time(market, bars[-1].ts)
    age = now - last_close_at
    if age > max_stale:
        return None, (
            f"stale bars (last close {last_close_at:%Y-%m-%d}, {age.total_seconds() / 86400:.1f} "
            "days ago; run the bars job / `sova bars` first)"
        )
    return SeriesInput(instrument=inst, market=market, bars=bars, last_close_at=last_close_at), None


# --------------------------------------------------------------------------- run
@dataclass
class ForecastRun:
    provider: str
    model: str
    horizon: int
    agent_key: str
    registered: list[dict[str, Any]] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    duplicates: dict[str, str] = field(default_factory=dict)
    dry_run: bool = False
    agent_run_id: str | None = None
    event_id: str | None = None
    seconds: float = 0.0
    inference_ms: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "horizon": self.horizon,
            "agent_key": self.agent_key,
            "registered": list(self.registered),
            "skipped": dict(self.skipped),
            "errors": dict(self.errors),
            "duplicates": dict(self.duplicates),
            "dry_run": self.dry_run,
            "agent_run_id": self.agent_run_id,
            "event_id": self.event_id,
            "seconds": round(self.seconds, 3),
            "inference_ms": self.inference_ms,
            "counts": {
                "registered": len(self.registered),
                "skipped": len(self.skipped),
                "errors": len(self.errors),
                "duplicates": len(self.duplicates),
            },
        }


def _claim(call: Call, horizon: int, horizon_end: datetime, model: str) -> str:
    end = horizon_end.strftime("%Y-%m-%d")
    base = f"{call.symbol} closes "
    if call.direction == "up":
        base += f"more than {BAND_PCT:.1f}% above {call.last_close:.2f}"
    elif call.direction == "down":
        base += f"more than {BAND_PCT:.1f}% below {call.last_close:.2f}"
    else:
        base += f"within +/-{BAND_PCT:.1f}% of {call.last_close:.2f}"
    return (
        f"{base} by the {end} close ({horizon} sessions): {model} median "
        f"{call.median:.2f} ({call.median_move_pct:+.2f}%)"
    )


def _existing_prediction(session: Session, agent: Agent, inst: Instrument, horizon_end: datetime):
    return (
        session.execute(
            select(Prediction.id).where(
                Prediction.agent_id == agent.id,
                Prediction.instrument_id == inst.id,
                Prediction.horizon_end == horizon_end,
                Prediction.status.in_(("open", "matured", "scored")),
            )
        )
        .scalars()
        .first()
    )


def run_forecast(
    session: Session,
    provider: ForecastProvider,
    symbols: Sequence[str] | None = None,
    horizon: int = 5,
    now: datetime | None = None,
    universe_key: str = UNIVERSE_KEY,
    trigger: str = "schedule",
    dry_run: bool = False,
    quantiles: Sequence[float] = DEFAULT_QUANTILES,
) -> ForecastRun:
    """Forecast `symbols` (default: the `universe_key` universe) `horizon` sessions ahead
    with `provider` and register one prediction per series under agent
    `forecast.<provider.name>`. Raises `ForecastUnavailable` (from the provider) when the
    model cannot answer; per-series problems are recorded, never raised."""
    t0 = time.perf_counter()
    now = now or datetime.now(UTC)
    horizon = max(1, int(horizon))
    names = list(dict.fromkeys(symbols)) if symbols else universe_symbols(universe_key)
    key = agent_key_for(provider.name)
    report = ForecastRun(
        provider=provider.name,
        model=provider.model,
        horizon=horizon,
        agent_key=key,
        dry_run=dry_run,
    )

    inputs: dict[str, SeriesInput] = {}
    series: list[Series] = []
    for sym in names:
        si, reason = load_series(session, sym, now)
        if si is None:
            report.skipped[sym] = reason or "skipped"
            continue
        inputs[sym] = si
        series.append(Series(id=sym, values=si.closes, freq="D"))
    if not series:
        report.seconds = time.perf_counter() - t0
        return report

    t1 = time.perf_counter()
    forecasts: list[Forecast] = provider.forecast(series, horizon, quantiles)
    report.inference_ms = int((time.perf_counter() - t1) * 1000)
    report.model = provider.model
    by_id = {f.id: f for f in forecasts}

    agent = ensure_agent(
        session,
        key,
        f"Forecast agent ({provider.name})",
        AGENT_KIND,
        config={"provider": provider.name, "model": provider.model, "horizon_sessions": horizon},
    )
    run = start_run(
        session,
        agent,
        trigger,
        {"symbols": names, "horizon": horizon, "provider": provider.name, "dry_run": dry_run},
    )
    report.agent_run_id = str(run.id)

    event: Event | None = None
    if not dry_run:
        event = Event(
            title=(
                f"Forecast run {now:%Y-%m-%d %H:%M} UTC: {provider.model} on {len(series)} "
                f"daily-close series, horizon {horizon} sessions"
            )[:300],
            summary=(
                f"Model-only forecast ({provider.model}); no news evidence. Series: "
                + ", ".join(f"{s.id} ({len(s.values)} closes)" for s in series)
            )[:4000],
            event_type=RUN_EVENT_TYPE,
            occurred_at=now,
            tags=["forecast", provider.name, f"horizon:{horizon}"],
            dedup_key=f"forecast:{provider.name}:{now:%Y%m%dT%H%M%S}:{uuid.uuid4().hex[:6]}",
            triaged_at=now,  # never opens a research swarm
            created_by_kind="agent",
            created_by_id=key,
            attrs={
                "provider": provider.name,
                "model": provider.model,
                "horizon_sessions": horizon,
                "symbols": [s.id for s in series],
                "agent_run_id": str(run.id),
            },
        )
        session.add(event)
        session.flush()
        report.event_id = str(event.id)

    for s in series:
        si = inputs[s.id]
        fc = by_id.get(s.id)
        if fc is None:
            report.errors[s.id] = "provider returned no forecast"
            continue
        try:
            call = call_from_quantiles(s.id, s.last, fc.step_quantiles(horizon))
        except ValueError as exc:
            report.errors[s.id] = f"mapping failed: {exc}"
            continue
        try:
            horizon_end = horizon_end_after(si.market, si.last_close_at, horizon)
        except Exception as exc:  # a calendar that cannot answer must not strand the run
            report.errors[s.id] = f"horizon end unavailable: {type(exc).__name__}: {exc}"[:200]
            continue
        row = {
            **call.as_dict(),
            "market": si.market,
            "last_close_at": si.last_close_at.isoformat(timespec="minutes"),
            "horizon_end": horizon_end.isoformat(timespec="minutes"),
            "context_bars": len(s.values),
            "prediction_id": None,
        }
        if dry_run:
            report.registered.append(row)
            continue
        dup = _existing_prediction(session, agent, si.instrument, horizon_end)
        if dup is not None:
            report.duplicates[s.id] = str(dup)
            continue
        spec = PredictionSpec(
            claim=_claim(call, horizon, horizon_end, provider.model),
            direction=call.direction,
            confidence=round(call.confidence, 4),
            horizon_end=horizon_end,
            horizon_start=si.last_close_at,
            instrument_symbol=s.id,
            market=si.market,
            magnitude_min_pct=call.magnitude_min_pct,
            magnitude_max_pct=call.magnitude_max_pct,
            rationale=(
                f"Model-only forecast by {provider.model} from the last {len(s.values)} daily "
                f"closes; confidence is the model's own probability of the graded outcome read "
                f"from its decile paths at step {horizon} (intelligence/forecast_agent.py)."
            ),
            falsifier=(
                f"{s.id} does not close {call.direction} by more than {BAND_PCT:.1f}% "
                f"(neutral band) at the {horizon_end:%Y-%m-%d} close"
                if call.direction != "neutral"
                else f"{s.id} closes more than {BAND_PCT:.1f}% away from {call.last_close:.2f}"
            ),
            evidence_event_ids=[event.id] if event is not None else [],
            agent_key=key,
            mode="live",
            attrs={
                "source": "forecast",
                "provider": provider.name,
                "model": provider.model,
                "horizon_sessions": horizon,
                "last_close": call.last_close,
                "last_close_at": si.last_close_at.isoformat(timespec="minutes"),
                "bars_source": si.last.source,
                "context_bars": len(s.values),
                "median": round(call.median, 6),
                "median_move_pct": round(call.median_move_pct, 4),
                "mean_at_h": round(fc.mean[horizon - 1], 6) if fc.mean else None,
                "quantiles_at_h": {f"{q:g}": round(v, 6) for q, v in call.quantiles_at_h.items()},
                "quantile_paths": {
                    f"{q:g}": [round(v, 6) for v in p] for q, p in sorted(fc.quantiles.items())
                },
                "cdf_at_last": round(call.cdf_at_last, 4),
                "neutral_band_pct": BAND_PCT,
                # --- self-describing extras (forecast_eval reads these; older rows lack them)
                "attrs_schema": ATTRS_SCHEMA,
                "quantile_levels": [f"{q:g}" for q in sorted(call.quantiles_at_h)],
                "context_requested": CONTEXT_BARS,
                "horizon_step": horizon,
                "band_lo": round(call.last_close * (1 - BAND_PCT / 100.0), 6),
                "band_hi": round(call.last_close * (1 + BAND_PCT / 100.0), 6),
                "p_up": round(call.probs["up"], 4),
                "p_neutral": round(call.probs["neutral"], 4),
                "p_down": round(call.probs["down"], 4),
                "agent_run_id": str(run.id),
                "run_event_id": str(event.id) if event is not None else None,
            },
        )
        try:
            with session.begin_nested():
                pred = register_prediction(session, spec, actor_id=key)
            row["prediction_id"] = str(pred.id)
            report.registered.append(row)
        except PredictionValidationError as exc:
            report.errors[s.id] = f"{type(exc).__name__}: {exc}"
    report.seconds = time.perf_counter() - t0
    finish_run(run, output=report.as_dict())
    return report


# -------------------------------------------------------------------------- read
def show_forecasts(session: Session, symbol: str, limit: int = 20) -> list[dict[str, Any]]:
    """Recent forecast predictions for `symbol` (both agents), newest first, with outcome and
    the evaluator's reading of the stored row (`forecast_eval.evaluate_prediction`): context
    length, last close, median / q10 / q90 at h, derived P(up / neutral / down), the registered
    call and - once scored - the like-for-like metrics. Tolerates older attrs layouts."""
    from sova.intelligence.forecast_eval import evaluate_prediction  # avoids an import cycle

    rows = session.execute(
        select(Prediction, Agent.key)
        .join(Agent, Agent.id == Prediction.agent_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .where(Agent.key.like("forecast.%"), Instrument.symbol == symbol)
        .order_by(Prediction.registered_at.desc())
        .limit(limit)
    ).all()
    out = []
    for pred, agent_key in rows:
        attrs = pred.attrs or {}
        outcome = pred.outcome or {}
        ev = evaluate_prediction(pred, agent_key, symbol)
        out.append(
            {
                "id": str(pred.id),
                "agent": agent_key,
                "model": attrs.get("model"),
                "registered_at": pred.registered_at.isoformat(timespec="minutes"),
                "horizon_start": pred.horizon_start.isoformat(timespec="minutes")
                if pred.horizon_start
                else None,
                "horizon_end": pred.horizon_end.isoformat(timespec="minutes"),
                "horizon_sessions": ev.horizon_sessions,
                "context_bars": ev.context_bars,
                "context_requested": attrs.get("context_requested"),
                "band_pct": ev.band_pct,
                "direction": pred.direction,
                "confidence": float(pred.confidence),
                "claim": pred.claim,
                "magnitude_pct": [
                    float(pred.magnitude_min_pct) if pred.magnitude_min_pct is not None else None,
                    float(pred.magnitude_max_pct) if pred.magnitude_max_pct is not None else None,
                ],
                "last_close": ev.last_close
                if ev.last_close is not None
                else attrs.get("last_close"),
                "median": ev.median if ev.median is not None else attrs.get("median"),
                "median_move_pct": ev.median_move_pct
                if ev.median_move_pct is not None
                else attrs.get("median_move_pct"),
                "q10": ev.q10,
                "q90": ev.q90,
                "p_up": ev.p_up,
                "p_neutral": ev.p_neutral,
                "p_down": ev.p_down,
                "status": pred.status,
                "hit": outcome.get("hit"),
                "return_pct": outcome.get("return_pct"),
                "realized_close": ev.realized_close,
                "realized_class": ev.realized_class,
                "brier": float(pred.brier) if pred.brier is not None else None,
                "brier3": ev.brier3,
                "crps_pct": ev.crps_pct,
                "covered_10_90": ev.covered_10_90,
                "eval_error": ev.error,
            }
        )
    return out
