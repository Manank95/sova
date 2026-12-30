"""Like-for-like evaluation of the forecast agents (`forecast.timesfm` vs the
`forecast.persistence` null) and the gate nothing else may read forecasts before.

Status 2026-12-05: the TimesFM sidecar was switched off on 2026-11-22 and its code removed
(docs/operations.md "Forecast sidecar (removed 2026-12-05)"). No new `forecast.timesfm`
rows are written; this module keeps reading the stored ones so `sova forecast compare`
and the API still show the result, and a future forecaster can be judged the same way.

Why this exists (ledger B36): the scorer grades every prediction on a BINARY Brier of its
`confidence` in the graded outcome. The null always says `neutral` with confidence =
P(|move| <= 0.5 %) ~ 0.1-0.27, so its expected binary Brier is ~ p(1-p) ~ 0.1-0.2, while a
perfectly calibrated directional call at 0.56 scores ~ 0.25 on the same metric. "TimesFM
must beat the null on hit-Brier" can therefore never be won, even by a perfect model. The
scorer and `confidence` stay as they are (they serve every agent); this module reads the
stored quantile paths back and compares the two agents on metrics that treat them alike:

- **3-way Brier** `sum_k (p_k - 1[k = realized])^2` over k in {up, neutral, down} with
  P(.) read from the quantile CDF at the horizon step (`forecast_agent.three_way_probs`,
  the same reading as `confidence` but unclamped and for all three classes) and the
  realized class from the scorer's +-0.5 % band around the last close the model saw.
  0 is perfect, 2 is the worst; a flat 1/3-1/3-1/3 forecast scores 0.667 whatever happens.
- **CRPS** approximated as the mean pinball loss over the stored quantile levels times 2
  (the quantile-average form of the integral), in % of the last close so names of
  different price are comparable. 0 is perfect; it rewards sharp AND calibrated bands.
- **Directional hit rate** for rows whose median move is at least the band (TimesFM only
  in practice: the null's median never moves) - the scorer's hit on those rows.
- **Coverage of the 10-90 % band**: the realized close inside [q0.1, q0.9]; a calibrated
  model covers ~80 %.

Everything is computed on read from `predictions.attrs` (quantiles at h or the quantile
paths, last close, band) and `predictions.outcome` (the scorer's `p_end`, the close known
at horizon_end from 1d bars) - nothing new is stored. Older rows that lack a key are
tolerated (recomputed from what is there) or reported in `skipped` with the reason.

The gate (`gate_status`): NOT_READY while fewer than `GATE_MIN_N` (40) scored rows exist per
agent or fewer than 40 paired rows (same symbol and horizon_end for both agents); PASS when
TimesFM's 3-way Brier AND CRPS are both lower than the null's with a paired bootstrap 90 %
confidence interval of the mean difference that excludes 0; FAIL otherwise. Nothing -
swarm packs, strategy briefs, confirmations - reads the forecasts until PASS
(docs/research/forecast-timesfm-2026-10.md).
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.intelligence.forecast_agent import quantile_cdf, three_way_probs
from sova.intelligence.scorer import NEUTRAL_BAND_PCT, realized_direction
from sova.knowledge import calendar as mcal
from sova.models import Agent, Bar, Instrument, Prediction

TIMESFM_KEY = "forecast.timesfm"
PERSISTENCE_KEY = "forecast.persistence"
CLASSES = ("up", "neutral", "down")
GATE_MIN_N = 40
BOOTSTRAP_SAMPLES = 2000
BOOTSTRAP_CI = 0.90
BOOTSTRAP_SEED = 20261101  # deterministic: the same rows always give the same CI
GATE_RULE = (
    f"NOT_READY while < {GATE_MIN_N} scored rows per agent or < {GATE_MIN_N} paired rows; "
    "PASS when TimesFM's 3-way Brier AND CRPS are both lower than persistence with a paired "
    f"bootstrap {int(BOOTSTRAP_CI * 100)}% CI of the mean difference excluding 0; FAIL otherwise"
)


# ------------------------------------------------------------------ pure math
def parse_quantiles(raw: Mapping[Any, Any] | None) -> dict[float, float] | None:
    """{level: price} from stored attrs (levels are strings there); None when unusable."""
    if not isinstance(raw, Mapping) or not raw:
        return None
    out: dict[float, float] = {}
    for k, v in raw.items():
        try:
            q, price = round(float(k), 4), float(v)
        except (TypeError, ValueError):
            continue
        if 0.0 < q < 1.0 and math.isfinite(price):
            out[q] = price
    return dict(sorted(out.items())) if out else None


def quantiles_at_horizon(attrs: Mapping[str, Any]) -> dict[float, float] | None:
    """The quantile set at the horizon step: `quantiles_at_h` when present, else the last
    step of `quantile_paths` (older rows; the paths always end at the horizon)."""
    q = parse_quantiles(attrs.get("quantiles_at_h"))
    if q:
        return q
    paths = attrs.get("quantile_paths")
    if not isinstance(paths, Mapping) or not paths:
        return None
    h = attrs.get("horizon_step") or attrs.get("horizon_sessions")
    at: dict[Any, Any] = {}
    for k, path in paths.items():
        if not isinstance(path, Sequence) or isinstance(path, str) or not path:
            continue
        idx = int(h) - 1 if isinstance(h, int | float) and 1 <= int(h) <= len(path) else -1
        at[k] = path[idx]
    return parse_quantiles(at)


def three_way_brier(probs: Mapping[str, float], realized: str) -> float:
    """Multi-class Brier: sum over up/neutral/down of (p_k - 1[k == realized])^2 in [0, 2]."""
    if realized not in CLASSES:
        raise ValueError(f"realized class must be one of {CLASSES}; got {realized!r}")
    return sum((float(probs.get(k, 0.0)) - (1.0 if k == realized else 0.0)) ** 2 for k in CLASSES)


def pinball(level: float, q_value: float, y: float) -> float:
    """Quantile (pinball) loss of the level-`level` quantile `q_value` against outcome `y`."""
    u = y - q_value
    return u * level if u >= 0 else -u * (1.0 - level)


def crps_pct(q_at_h: Mapping[float, float], realized: float, last: float) -> float:
    """CRPS approximated from the stored quantiles: 2 x the mean pinball loss over the
    levels, expressed in % of `last` (the close the model anchored on)."""
    if last <= 0:
        raise ValueError("last close must be positive")
    levels = sorted((float(q), float(v)) for q, v in q_at_h.items())
    if not levels:
        raise ValueError("crps needs at least one quantile")
    mean_loss = sum(pinball(q, v, realized) for q, v in levels) / len(levels)
    return 2.0 * mean_loss / last * 100.0


def covered(q_at_h: Mapping[float, float], realized: float, lo: float = 0.1, hi: float = 0.9):
    """True when `realized` lies inside [q_lo, q_hi]; None when either level is missing."""
    levels = {round(float(q), 4): float(v) for q, v in q_at_h.items()}
    if lo not in levels or hi not in levels:
        return None
    a, b = sorted((levels[lo], levels[hi]))
    return a <= realized <= b


def median_direction(q_at_h: Mapping[float, float], last: float, band_pct: float) -> str | None:
    """up/down/neutral from the median move against the band; None without a median."""
    levels = {round(float(q), 4): float(v) for q, v in q_at_h.items()}
    if 0.5 not in levels or last <= 0:
        return None
    move = (levels[0.5] / last - 1.0) * 100.0
    return realized_direction(move, band_pct - 1e-12) if abs(move) >= band_pct else "neutral"


def bootstrap_ci(
    diffs: Sequence[float],
    samples: int = BOOTSTRAP_SAMPLES,
    ci: float = BOOTSTRAP_CI,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float] | None:
    """Percentile bootstrap CI of the mean of paired differences (resampling pairs)."""
    n = len(diffs)
    if n == 0:
        return None
    if n == 1:
        return (diffs[0], diffs[0])
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(samples))
    alpha = (1.0 - ci) / 2.0
    lo = means[min(len(means) - 1, max(0, int(alpha * samples)))]
    hi = means[min(len(means) - 1, max(0, int((1.0 - alpha) * samples) - 1))]
    return (lo, hi)


def paired_summary(diffs: Sequence[float], with_ci: bool = True) -> dict[str, Any]:
    """n, mean difference, share negative and (optionally) the bootstrap CI."""
    n = len(diffs)
    if n == 0:
        return {"n": 0, "mean_diff": None, "share_negative": None, "ci90": None}
    out: dict[str, Any] = {
        "n": n,
        "mean_diff": round(sum(diffs) / n, 5),
        "share_negative": round(sum(1 for d in diffs if d < 0) / n, 4),
        "ci90": None,
    }
    if with_ci:
        ci = bootstrap_ci(diffs)
        out["ci90"] = [round(ci[0], 5), round(ci[1], 5)] if ci else None
    return out


# -------------------------------------------------------------- one prediction
@dataclass
class PredictionEval:
    """One forecast prediction read back into like-for-like metrics (None when open)."""

    prediction_id: str
    agent: str
    symbol: str
    status: str
    registered_at: str
    horizon_end: str
    model: str | None
    context_bars: int | None
    horizon_sessions: int | None
    band_pct: float
    last_close: float | None
    median: float | None
    median_move_pct: float | None
    q10: float | None
    q90: float | None
    p_up: float | None
    p_neutral: float | None
    p_down: float | None
    direction: str  # the registered call
    confidence: float
    forecast_direction: str | None  # from the median move (same rule as the call)
    realized_close: float | None = None
    return_pct: float | None = None
    realized_class: str | None = None
    brier3: float | None = None
    crps_pct: float | None = None
    covered_10_90: bool | None = None
    direction_hit: bool | None = None
    scorer_hit: bool | None = None
    scorer_brier: float | None = None
    error: str | None = None

    @property
    def scored(self) -> bool:
        return self.brier3 is not None and self.crps_pct is not None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_prediction(pred: Prediction, agent_key: str, symbol: str) -> PredictionEval:
    """Read one prediction's attrs/outcome back into a `PredictionEval`. Never raises:
    rows the evaluator cannot read carry `error` and no metrics."""
    attrs = pred.attrs or {}
    outcome = pred.outcome or {}
    band = attrs.get("neutral_band_pct")
    band = float(band) if isinstance(band, int | float) and band > 0 else NEUTRAL_BAND_PCT
    ctx = attrs.get("context_bars")
    hs = attrs.get("horizon_sessions") or attrs.get("horizon_step")
    ev = PredictionEval(
        prediction_id=str(pred.id),
        agent=agent_key,
        symbol=symbol,
        status=pred.status,
        registered_at=pred.registered_at.isoformat(timespec="minutes"),
        horizon_end=pred.horizon_end.isoformat(timespec="minutes"),
        model=attrs.get("model"),
        context_bars=int(ctx) if isinstance(ctx, int | float) else None,
        horizon_sessions=int(hs) if isinstance(hs, int | float) else None,
        band_pct=band,
        last_close=None,
        median=None,
        median_move_pct=None,
        q10=None,
        q90=None,
        p_up=None,
        p_neutral=None,
        p_down=None,
        direction=pred.direction,
        confidence=float(pred.confidence),
        forecast_direction=None,
    )
    q = quantiles_at_horizon(attrs)
    if q is None:
        ev.error = "attrs carry no quantiles at the horizon (quantiles_at_h / quantile_paths)"
        return ev
    last = attrs.get("last_close")
    if not isinstance(last, int | float) or last <= 0:
        last = outcome.get("p_start")
    if not isinstance(last, int | float) or last <= 0:
        ev.error = "no last close in attrs (last_close) or outcome (p_start)"
        return ev
    last = float(last)
    ev.last_close = last
    ev.median = q.get(0.5)
    ev.median_move_pct = round((q[0.5] / last - 1.0) * 100.0, 4) if 0.5 in q else None
    ev.q10, ev.q90 = q.get(0.1), q.get(0.9)
    probs = three_way_probs(q, last, band)
    ev.p_up, ev.p_neutral, ev.p_down = (round(probs[k], 4) for k in CLASSES)
    ev.forecast_direction = median_direction(q, last, band)
    ev.scorer_hit = outcome.get("hit") if isinstance(outcome.get("hit"), bool) else None
    ev.scorer_brier = float(pred.brier) if pred.brier is not None else None
    if pred.status != "scored":
        return ev
    realized = outcome.get("p_end")
    if not isinstance(realized, int | float) or realized <= 0:
        ev.error = "scored row without outcome.p_end"
        return ev
    realized = float(realized)
    ret_pct = (realized / last - 1.0) * 100.0
    ev.realized_close = realized
    ev.return_pct = round(ret_pct, 4)
    ev.realized_class = realized_direction(ret_pct, band)
    ev.brier3 = round(three_way_brier(probs, ev.realized_class), 5)
    ev.crps_pct = round(crps_pct(q, realized, last), 5)
    ev.covered_10_90 = covered(q, realized)
    if ev.forecast_direction in ("up", "down"):
        ev.direction_hit = ev.realized_class == ev.forecast_direction
    return ev


# ------------------------------------------------------------------ aggregates
def _mean(xs: Iterable[float | None]) -> float | None:
    vals = [float(x) for x in xs if x is not None]
    return round(sum(vals) / len(vals), 5) if vals else None


def _rate(flags: Iterable[bool | None]) -> tuple[int, float | None]:
    vals = [bool(f) for f in flags if f is not None]
    return len(vals), (round(sum(vals) / len(vals), 4) if vals else None)


def aggregate(evals: Sequence[PredictionEval]) -> dict[str, Any]:
    """Metrics over SCORED evaluations (unscored and errored rows are ignored here)."""
    rows = [e for e in evals if e.scored]
    dir_n, dir_rate = _rate(e.direction_hit for e in rows)
    cov_n, cov_rate = _rate(e.covered_10_90 for e in rows)
    hit_n, hit_rate = _rate(e.scorer_hit for e in rows)
    return {
        "n": len(rows),
        "brier3_mean": _mean(e.brier3 for e in rows),
        "crps_pct_mean": _mean(e.crps_pct for e in rows),
        "coverage_10_90": cov_rate,
        "coverage_n": cov_n,
        "directional_n": dir_n,
        "directional_hit_rate": dir_rate,
        "scorer_hit_rate": hit_rate,
        "scorer_hit_n": hit_n,
        "scorer_brier_mean": _mean(e.scorer_brier for e in rows),
        "mean_p_realized": _mean(
            {"up": e.p_up, "neutral": e.p_neutral, "down": e.p_down}.get(e.realized_class or "")
            for e in rows
        ),
    }


def paired_diffs(
    evals: Sequence[PredictionEval], a: str = TIMESFM_KEY, b: str = PERSISTENCE_KEY
) -> dict[str, Any]:
    """Pairs scored rows of agent `a` with agent `b` on (symbol, horizon_end) and returns
    the per-pair differences a - b (negative = `a` better) for brier3 and crps_pct."""
    by_key: dict[tuple[str, str], dict[str, PredictionEval]] = {}
    for e in evals:
        if e.scored and e.agent in (a, b):
            by_key.setdefault((e.symbol, e.horizon_end), {})[e.agent] = e
    brier: list[float] = []
    crps: list[float] = []
    symbols: list[str] = []
    for (sym, _), pair in sorted(by_key.items()):
        if a in pair and b in pair:
            brier.append(pair[a].brier3 - pair[b].brier3)
            crps.append(pair[a].crps_pct - pair[b].crps_pct)
            symbols.append(sym)
    return {"brier3": brier, "crps_pct": crps, "symbols": symbols}


def _gate(n_a: int, n_b: int, pairs: dict[str, Any], min_n: int) -> dict[str, Any]:
    brier = paired_summary(pairs["brier3"])
    crps = paired_summary(pairs["crps_pct"])
    n_pairs = brier["n"]
    out: dict[str, Any] = {
        "status": "NOT_READY",
        "min_n": min_n,
        "n": {"timesfm": n_a, "persistence": n_b, "pairs": n_pairs},
        "brier3": brier,
        "crps_pct": crps,
        "rule": GATE_RULE,
        "reason": "",
    }
    if min(n_a, n_b, n_pairs) < min_n:
        out["reason"] = (
            f"{n_a} timesfm / {n_b} persistence scored rows, {n_pairs} pairs; need {min_n} of each"
        )
        return out
    checks = []
    for name, summ in (("3-way Brier", brier), ("CRPS", crps)):
        lo, hi = summ["ci90"]
        better = hi < 0.0
        checks.append((name, better, summ["mean_diff"], lo, hi))
    if all(c[1] for c in checks):
        out["status"] = "PASS"
        out["reason"] = "; ".join(
            f"{c[0]} mean diff {c[2]:+.4f} (90% CI {c[3]:+.4f}..{c[4]:+.4f}) < 0" for c in checks
        )
    else:
        out["status"] = "FAIL"
        out["reason"] = "; ".join(
            f"{c[0]} mean diff {c[2]:+.4f} (90% CI {c[3]:+.4f}..{c[4]:+.4f}) "
            + ("< 0" if c[1] else "does not exclude 0 on the right side")
            for c in checks
        )
    return out


# ------------------------------------------------------------------------- DB
def _load(
    session: Session,
    days: int | None,
    symbols: Sequence[str] | None,
    now: datetime,
    model: str | None = None,
) -> list[tuple[Prediction, str, Instrument]]:
    """`model` is a prefix filter on `attrs.model` applied to the TimesFM rows only (the null
    has no model of its own and pairs by symbol + horizon), so a sidecar model swap
    (2.5 -> 3.0 on 2026-11-02) can be evaluated per model instead of pooled."""
    stmt = (
        select(Prediction, Agent.key, Instrument)
        .join(Agent, Agent.id == Prediction.agent_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .where(Agent.key.like("forecast.%"), Prediction.mode == "live")
        .order_by(Prediction.registered_at, Instrument.symbol, Agent.key)
    )
    if days is not None:
        stmt = stmt.where(Prediction.registered_at >= now - timedelta(days=int(days)))
    if symbols:
        stmt = stmt.where(Instrument.symbol.in_(list(dict.fromkeys(symbols))))
    rows = [(p, k, i) for p, k, i in session.execute(stmt).all()]
    if model:
        rows = [
            (p, k, i)
            for p, k, i in rows
            if k != TIMESFM_KEY or str((p.attrs or {}).get("model") or "").startswith(model)
        ]
    return rows


def _latest_close(
    session: Session, inst: Instrument, now: datetime
) -> tuple[float, datetime] | None:
    """The most recent stored 1d close whose session has ENDED by `now` (today's crypto bar
    is a live print until 00:00 UTC); falls back to the newest bar when none has closed."""
    bars = (
        session.execute(
            select(Bar)
            .where(Bar.instrument_id == inst.id, Bar.timeframe == "1d")
            .order_by(Bar.ts.desc())
            .limit(3)
        )
        .scalars()
        .all()
    )
    if not bars:
        return None
    market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange or "")
    stamped = [(float(b.close), mcal.bar_close_time(market, b.ts)) for b in bars]
    closed = [s for s in stamped if s[1] <= now]
    return closed[0] if closed else stamped[0]


def _open_row(
    ev: PredictionEval, latest: tuple[float, datetime] | None, now: datetime
) -> dict[str, Any]:
    """An UNSCORED prediction's current standing: latest stored close vs the model's
    median. A snapshot, not a result - the horizon has not ended."""
    row = {
        **ev.as_dict(),
        "label": "unscored",
        "latest_close": None,
        "latest_close_at": None,
        "move_so_far_pct": None,
        "standing": "no bars yet",
    }
    if latest is None or ev.last_close is None:
        return row
    px, at = latest
    if at > now:  # today's bar whose session has not closed: a live print, not a close
        row["standing"] = "awaiting today's close"
        return row
    move = (px / ev.last_close - 1.0) * 100.0
    row.update(
        latest_close=px,
        latest_close_at=at.isoformat(timespec="minutes"),
        move_so_far_pct=round(move, 4),
    )
    if abs(move) < 1e-9:
        row["standing"] = "flat (no close after the anchor yet)"
    elif ev.direction in ("up", "down"):
        same_side = (move > 0) if ev.direction == "up" else (move < 0)
        beyond = abs(move) >= ev.band_pct
        row["standing"] = (
            "ahead (beyond band)" if same_side and beyond else "ahead" if same_side else "behind"
        )
    else:
        row["standing"] = "inside band" if abs(move) <= ev.band_pct else "outside band"
    return row


def evaluate_all(
    session: Session,
    days: int | None = None,
    symbols: Sequence[str] | None = None,
    now: datetime | None = None,
) -> list[PredictionEval]:
    """Every live forecast prediction (both agents) read back into evaluations."""
    now = now or datetime.now(UTC)
    return [
        evaluate_prediction(p, key, inst.symbol)
        for p, key, inst in _load(session, days, symbols, now)
    ]


def compare(
    session: Session,
    days: int | None = None,
    symbols: Sequence[str] | None = None,
    now: datetime | None = None,
    min_n: int = GATE_MIN_N,
    include_open: bool = True,
    model: str | None = None,
) -> dict[str, Any]:
    """The full like-for-like comparison: per-agent and per-symbol tables over scored rows,
    the paired TimesFM - persistence differences with bootstrap CIs, the gate verdict, the
    rows the evaluator could not read, and (optionally) the open predictions' standing,
    labelled `unscored`. Computed on read; stores nothing. `model` restricts the TimesFM
    rows to one sidecar model (prefix of `attrs.model`); the `models` block always lists the
    TimesFM row counts per model so a pooled verdict is never read blind."""
    now = now or datetime.now(UTC)
    loaded = _load(session, days, symbols, now, model=model)
    evals = [evaluate_prediction(p, key, inst.symbol) for p, key, inst in loaded]
    scored = [e for e in evals if e.scored]
    models: dict[str, dict[str, int]] = {}
    for e in evals:
        if e.agent == TIMESFM_KEY:
            slot = models.setdefault(str(e.model or "unknown"), {"scored": 0, "open": 0})
            slot["scored" if e.scored else "open"] += 1
    agents = sorted({e.agent for e in evals} | {TIMESFM_KEY, PERSISTENCE_KEY})
    by_agent = {a: aggregate([e for e in scored if e.agent == a]) for a in agents}
    by_symbol: dict[str, dict[str, Any]] = {}
    for a in agents:
        rows = [e for e in scored if e.agent == a]
        by_symbol[a] = {
            s: aggregate([e for e in rows if e.symbol == s])
            for s in sorted({e.symbol for e in rows})
        }
    pairs = paired_diffs(scored)
    per_symbol_pairs: dict[str, dict[str, Any]] = {}
    for sym in sorted(set(pairs["symbols"])):
        idx = [i for i, s in enumerate(pairs["symbols"]) if s == sym]
        per_symbol_pairs[sym] = {
            "brier3": paired_summary([pairs["brier3"][i] for i in idx], with_ci=False),
            "crps_pct": paired_summary([pairs["crps_pct"][i] for i in idx], with_ci=False),
        }
    gate = _gate(by_agent[TIMESFM_KEY]["n"], by_agent[PERSISTENCE_KEY]["n"], pairs, min_n)
    open_rows: list[dict[str, Any]] = []
    if include_open:
        latest: dict[Any, tuple[float, datetime] | None] = {}
        for (p, _key, inst), ev in zip(loaded, evals, strict=True):
            if ev.scored or ev.error or p.status not in ("open", "matured"):
                continue
            if inst.id not in latest:
                latest[inst.id] = _latest_close(session, inst, now)
            open_rows.append(_open_row(ev, latest[inst.id], now))
    first_end = min((e.horizon_end for e in evals if not e.scored and not e.error), default=None)
    return {
        "model_filter": model,
        "models": models,
        "as_of": now.isoformat(timespec="minutes"),
        "days": days,
        "symbols": list(symbols) if symbols else None,
        "band_pct": NEUTRAL_BAND_PCT,
        "agents": agents,
        "rows": len(evals),
        "scored": {
            "n": len(scored),
            "by_agent": by_agent,
            "by_symbol": by_symbol,
        },
        "paired": {
            "a": TIMESFM_KEY,
            "b": PERSISTENCE_KEY,
            "sign": "a - b per (symbol, horizon_end); negative = TimesFM better",
            "n": len(pairs["brier3"]),
            "brier3": paired_summary(pairs["brier3"]),
            "crps_pct": paired_summary(pairs["crps_pct"]),
            "by_symbol": per_symbol_pairs,
        },
        "gate": gate,
        "open": open_rows,
        "first_open_horizon_end": first_end,
        "skipped": [
            {
                "prediction_id": e.prediction_id,
                "agent": e.agent,
                "symbol": e.symbol,
                "reason": e.error,
            }
            for e in evals
            if e.error
        ],
        "metrics": {
            "brier3": "sum_k (p_k - 1[k=realized])^2 over up/neutral/down; 0 best, 2 worst, "
            "0.667 for a flat 1/3 forecast",
            "crps_pct": "2 x mean pinball loss over the stored quantile levels, in % of the "
            "last close; 0 best",
            "coverage_10_90": "share of realized closes inside [q0.1, q0.9]; ~0.8 when calibrated",
            "directional_hit_rate": "scorer hit on rows whose median move >= band "
            "(the null never makes one)",
        },
    }


def gate_status(
    session: Session,
    days: int | None = None,
    symbols: Sequence[str] | None = None,
    now: datetime | None = None,
    min_n: int = GATE_MIN_N,
    model: str | None = None,
) -> dict[str, Any]:
    """NOT_READY / PASS / FAIL for TimesFM vs the persistence null (module docstring).
    The single function anything that wants to read a forecast must consult first. Pass
    `model` (an `attrs.model` prefix such as "google/timesfm-3.0") to judge one sidecar
    model; without it the verdict pools every TimesFM model that ever ran."""
    out = compare(
        session,
        days=days,
        symbols=symbols,
        now=now,
        min_n=min_n,
        include_open=False,
        model=model,
    )
    gate = dict(out["gate"])
    gate["model_filter"] = model
    gate["models"] = out["models"]
    return gate


__all__ = [
    "BOOTSTRAP_CI",
    "BOOTSTRAP_SAMPLES",
    "CLASSES",
    "GATE_MIN_N",
    "GATE_RULE",
    "PERSISTENCE_KEY",
    "TIMESFM_KEY",
    "PredictionEval",
    "aggregate",
    "bootstrap_ci",
    "compare",
    "covered",
    "crps_pct",
    "evaluate_all",
    "evaluate_prediction",
    "gate_status",
    "median_direction",
    "paired_diffs",
    "paired_summary",
    "parse_quantiles",
    "pinball",
    "quantile_cdf",
    "quantiles_at_horizon",
    "three_way_brier",
    "three_way_probs",
]
