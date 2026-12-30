"""Shared 12-1 cross-sectional momentum engine behind `momentum_us` and
`momentum_india` (design §3 "Quant momentum US" / "Quant momentum India").

The classic recipe, made explicit and configurable:

1. Universe: a named list from `knowledge/seed/universes.yaml` (config
   `universe_key`), or an explicit `universe` list in the strategy config.
   Names without `min_history_bars` daily bars are dropped for that run (with a
   reason); names whose seeded currency is not the strategy's
   `expected_currency` are dropped too, so an unseeded NSE name can never be
   sized as if it were USD.
2. Score: close[t - skip] / close[t - lookback] - 1 (twelve months of return
   skipping the most recent month; `momentum_scores`).
3. Select: top-N by score, optionally positive-only (absolute momentum per name).
4. Regime: no new buys while the regime symbol (SPY / ^NSEI) closes below its
   200-day SMA; positions are kept unless `regime_exit_positions`. Insufficient
   history for the SMA fails closed (no buys).
5. Weights: 100 / top_n per selected name (a partial basket leaves the rest in
   cash), or inverse-volatility weights with the same total exposure when
   `vol_scaling` is on.
6. Cadence: `weekly` = the last session of the ISO week (Friday, or Thursday
   when Friday is a holiday); `monthly` = the last session of the month. Between
   rebalance days the book is held; a flat book enters on any session (first run,
   or the first session after the regime turns back on).
7. Churn control: a held name that stays in the top only gets a `rebalance`
   signal when its weight has drifted more than `rebalance_band_pct` (relative)
   from its target, measured against the other held top names.
8. Exit timing: two exits are checked EVERY session - regime-off with
   `regime_exit_positions` (go to cash) and a held name that is no longer eligible
   (left the universe, no bars / delisted, too little history, currency guard).
   "Left the top-N" (including a 12-1 score that turned negative) is a rebalance-day
   exit only: rotating on the cadence is standard momentum practice and caps churn.

Everything here is code-only: the LLM is never consulted, and `ctx.session` is
touched only for the read-only currency guard (skipped when it is None, e.g. in
pure tests). Sizing itself belongs to the execution engine: the strategy emits
`size_pct_of_bucket`, the engine converts the instrument's close to the
portfolio's base currency (fails closed without an FX bar) and caps by bucket
headroom and cash above the reserve.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select

from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext
from sova.knowledge import calendar as mcal
from sova.models import Instrument

UNIVERSES_PATH = Path(__file__).resolve().parents[1] / "knowledge" / "seed" / "universes.yaml"
TRADING_DAYS = 252
REBALANCE_CADENCES = ("weekly", "monthly")

COMMON_DEFAULTS: dict[str, Any] = {
    "universe": [],  # explicit override; empty -> `universe_key`
    "universe_key": "",
    "lookback_days": 252,  # trading days ~ 12 months
    "skip_days": 21,  # trading days ~ 1 month
    "top_n": 8,
    "long_only_positive": True,  # absolute momentum per name: negative 12-1 -> not bought
    "min_history_bars": 200,  # universe eligibility (also what the 200d SMA needs)
    "rebalance": "weekly",  # 'weekly' (last session of the ISO week) | 'monthly'
    "rebalance_band_pct": 20,  # relative drift before a held top name is resized
    "regime_filter": True,
    "regime_symbol": "SPY",
    "regime_sma_days": 200,
    "regime_exit_positions": False,  # True: close everything while the regime is off
    "vol_scaling": False,  # inverse-volatility weights instead of equal weight
    "vol_lookback_days": 63,
    "expected_currency": "USD",  # names seeded in another currency are dropped
    "default_size_pct": 5,
    "asset_class": "equity",
    "benchmark": "SPY",
}


# ------------------------------------------------------------------ universes
@lru_cache(maxsize=1)
def load_universes() -> dict[str, dict[str, Any]]:
    """Named universes from the seed pack (`universes.yaml`), keyed by name."""
    if not UNIVERSES_PATH.exists():
        return {}
    data = yaml.safe_load(UNIVERSES_PATH.read_text()) or {}
    return dict(data.get("universes", {}) or {})


def momentum_scores(
    closes_by_symbol: dict[str, Sequence[Decimal | float]], lookback: int = 252, skip: int = 21
) -> dict[str, float]:
    """12-1 momentum per symbol; symbols without `lookback + 1` closes are omitted."""
    scores: dict[str, float] = {}
    for symbol, closes in closes_by_symbol.items():
        if len(closes) <= lookback or skip >= lookback:
            continue
        end = float(closes[-1 - skip])
        start = float(closes[-1 - lookback])
        if start <= 0:
            continue
        scores[symbol] = end / start - 1.0
    return scores


def rank_symbols(scores: dict[str, float], top_n: int, positive_only: bool) -> list[str]:
    ranked = sorted(scores, key=lambda s: (scores[s], s), reverse=True)
    if positive_only:
        ranked = [s for s in ranked if scores[s] > 0]
    return ranked[:top_n]


def universe_symbols(key: str) -> list[str]:
    spec = load_universes().get(key)
    if spec is None:
        raise KeyError(f"unknown universe {key!r}; known: {sorted(load_universes())}")
    return list(dict.fromkeys(spec.get("symbols", []) or []))


# ------------------------------------------------------------------ arithmetic
def sma(closes: Sequence[float], n: int) -> float | None:
    if n <= 0 or len(closes) < n:
        return None
    return sum(float(c) for c in closes[-n:]) / n


def annualised_vol(closes: Sequence[float], n: int) -> float | None:
    """Annualised stdev of daily log returns over the last `n` closes; None when
    fewer than three returns are available or the series is flat/non-positive."""
    window = [float(c) for c in closes[-(n + 1) :]] if n > 0 else []
    if len(window) < 4 or any(c <= 0 for c in window):
        return None
    rets = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
    sd = statistics.stdev(rets)
    return sd * math.sqrt(TRADING_DAYS) if sd > 0 else None


def inverse_vol_weights(vols: dict[str, float], total: float) -> dict[str, float]:
    """Weights proportional to 1/vol, summing to `total`."""
    inv = {s: 1.0 / v for s, v in vols.items() if v and v > 0}
    if not inv or len(inv) != len(vols):
        return {}
    denom = sum(inv.values())
    return {s: round(total * w / denom, 4) for s, w in inv.items()}


def next_session_after(market: str, day: date) -> date:
    """First session strictly after `day`; falls back to the next calendar day when
    the calendar has no coverage (a period boundary is then the calendar's)."""
    try:
        upcoming = mcal.sessions_between(market, day, day + timedelta(days=14))
    except Exception:
        upcoming = []
    nxt = next((d for d in upcoming if d > day), None)
    return nxt or (day + timedelta(days=1))


def is_last_session_of_week(market: str, day: date) -> bool:
    nxt = next_session_after(market, day)
    return nxt.isocalendar()[:2] != day.isocalendar()[:2]


def is_last_session_of_month(market: str, day: date) -> bool:
    nxt = next_session_after(market, day)
    return (nxt.year, nxt.month) != (day.year, day.month)


def is_rebalance_day(market: str, day: date, cadence: str) -> bool:
    if cadence == "monthly":
        return is_last_session_of_month(market, day)
    if cadence == "weekly":
        return is_last_session_of_week(market, day)
    raise ValueError(f"rebalance must be one of {REBALANCE_CADENCES}, got {cadence!r}")


# ------------------------------------------------------------------------ plan
@dataclass
class MomentumPlan:
    """One evaluation, fully explainable: what was ranked, what was dropped and why,
    the regime verdict, the target weights and whether today is a rebalance day."""

    scores: dict[str, float]
    ranked: list[str]  # every scored name, best first
    top: list[str]  # the names to hold
    weights: dict[str, float]  # size_pct_of_bucket per name in `top`
    regime: bool | None  # True on, False off, None unknown (fails closed)
    regime_note: str
    rebalance_day: bool
    dropped: dict[str, str] = field(default_factory=dict)
    drift: dict[str, float] = field(default_factory=dict)  # held top names: relative drift
    notes: list[str] = field(default_factory=list)

    @property
    def regime_off(self) -> bool:
        return self.regime is not True


class CrossSectionalMomentum(CodeStrategy):
    """Base for the market-specific momentum strategies; subclasses set `key`,
    `name`, `markets`, `market` (calendar key) and their `default_config`."""

    family = "quant"
    market = "US"  # sova.knowledge.calendar market key
    default_config = COMMON_DEFAULTS

    # ------------------------------------------------------------- universe
    def universe(self, ctx: StrategyContext) -> list[str]:
        explicit = self.cfg(ctx, "universe", None)
        if explicit:
            return list(dict.fromkeys(explicit))
        key = self.cfg(ctx, "universe_key", "")
        return universe_symbols(key) if key else []

    def _currency_mismatch(self, ctx: StrategyContext, symbols: list[str]) -> dict[str, str]:
        """Names whose seeded currency is not `expected_currency` (or, for non-USD
        strategies, names with no instrument row: the engine would create them as
        USD and mis-size them). Read-only; skipped without a session."""
        expected = (self.cfg(ctx, "expected_currency") or "").upper()
        session = getattr(ctx, "session", None)
        if not expected or session is None or not symbols:
            return {}
        rows = session.execute(
            select(Instrument.symbol, Instrument.currency).where(
                Instrument.symbol.in_(symbols), Instrument.is_active.is_(True)
            )
        ).all()
        seen: dict[str, set[str]] = {}
        for sym, ccy in rows:
            seen.setdefault(sym, set()).add((ccy or "").upper())
        bad: dict[str, str] = {}
        for sym in symbols:
            ccys = seen.get(sym)
            if ccys is None:
                if expected != "USD":
                    bad[sym] = f"no instrument row; would be created as USD, expected {expected}"
            elif expected not in ccys:
                bad[sym] = f"seeded in {','.join(sorted(ccys))}, expected {expected}"
        return bad

    # --------------------------------------------------------------- pieces
    def _regime(self, ctx: StrategyContext) -> tuple[bool | None, str]:
        if not self.cfg(ctx, "regime_filter"):
            return True, "regime filter off"
        sym = self.cfg(ctx, "regime_symbol")
        n = int(self.cfg(ctx, "regime_sma_days"))
        closes = [float(b.close) for b in ctx.bars(sym, n + 5, "1d")]
        avg = sma(closes, n)
        if avg is None:
            return None, f"{sym}: {len(closes)} bars < {n} needed for the SMA (no buys)"
        last = closes[-1]
        on = last >= avg
        return on, f"{sym} {last:.2f} {'>=' if on else '<'} {n}d SMA {avg:.2f}"

    def _weights(
        self, ctx: StrategyContext, top: list[str], closes: dict[str, list[float]]
    ) -> dict[str, float]:
        if not top:
            return {}
        top_n = max(int(self.cfg(ctx, "top_n")), len(top))
        total = 100.0 * len(top) / top_n  # a partial basket keeps the remainder in cash
        equal = {s: round(total / len(top), 4) for s in top}
        if not self.cfg(ctx, "vol_scaling"):
            return equal
        n = int(self.cfg(ctx, "vol_lookback_days"))
        vols = {s: annualised_vol(closes[s], n) for s in top}
        if any(v is None for v in vols.values()):
            return equal
        return inverse_vol_weights({s: float(v) for s, v in vols.items()}, total) or equal

    @staticmethod
    def _drift(
        held: dict[str, Decimal],
        closes: dict[str, list[float]],
        weights: dict[str, float],
    ) -> dict[str, float]:
        """Relative drift of each held top name from its target share of the held
        top basket (instrument currency; one market per strategy so no FX needed)."""
        names = [s for s in weights if s in held and s in closes and closes[s]]
        if len(names) < 2:
            return dict.fromkeys(names, 0.0)
        notional = {s: float(held[s]) * closes[s][-1] for s in names}
        total_notional = sum(notional.values())
        total_weight = sum(weights[s] for s in names)
        if total_notional <= 0 or total_weight <= 0:
            return dict.fromkeys(names, 0.0)
        return {s: (notional[s] / total_notional) / (weights[s] / total_weight) - 1 for s in names}

    # ----------------------------------------------------------------- plan
    def plan(self, ctx: StrategyContext, held: dict[str, Decimal] | None = None) -> MomentumPlan:
        held = held or {}
        lookback = int(self.cfg(ctx, "lookback_days"))
        skip = int(self.cfg(ctx, "skip_days"))
        top_n = int(self.cfg(ctx, "top_n"))
        positive_only = bool(self.cfg(ctx, "long_only_positive"))
        min_hist = int(self.cfg(ctx, "min_history_bars"))
        vol_n = int(self.cfg(ctx, "vol_lookback_days"))
        cadence = str(self.cfg(ctx, "rebalance"))

        universe = self.universe(ctx)
        dropped = self._currency_mismatch(ctx, universe)
        n_bars = max(lookback + skip + 5, min_hist, vol_n + 2)
        closes: dict[str, list[float]] = {}
        for sym in universe:
            if sym in dropped:
                continue
            bars = ctx.bars(sym, n_bars, "1d")
            if not bars:
                dropped[sym] = "no bars"
                continue
            if len(bars) < min_hist:
                dropped[sym] = f"{len(bars)} bars < min_history_bars {min_hist}"
                continue
            closes[sym] = [float(b.close) for b in bars]
        scores = momentum_scores(closes, lookback, skip)
        for sym in closes:
            if sym not in scores:
                dropped[sym] = f"{len(closes[sym])} bars < lookback+1 ({lookback + 1}) for 12-1"
        ranked = rank_symbols(scores, len(scores), positive_only=False)
        top = rank_symbols(scores, top_n, positive_only)
        regime, regime_note = self._regime(ctx)
        weights = self._weights(ctx, top, closes)
        notes: list[str] = []
        if not universe:
            notes.append("empty universe")
        if dropped:
            notes.append(f"{len(dropped)} of {len(universe)} names dropped")
        return MomentumPlan(
            scores=scores,
            ranked=ranked,
            top=top,
            weights=weights,
            regime=regime,
            regime_note=regime_note,
            rebalance_day=is_rebalance_day(self.market, ctx.now.date(), cadence),
            dropped=dropped,
            drift=self._drift(held, closes, weights),
            notes=notes,
        )

    # ---------------------------------------------------------------- hooks
    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        held = {s: q for s, q in ctx.positions().items() if q > 0}
        plan = self.plan(ctx, held)
        top_n = int(self.cfg(ctx, "top_n"))
        band = float(self.cfg(ctx, "rebalance_band_pct")) / 100.0
        n_ranked = len(plan.ranked)
        signals: list[SignalSpec] = []

        # -- every session: regime-off exit-all (when configured)
        if plan.regime_off and bool(self.cfg(ctx, "regime_exit_positions")):
            for sym in sorted(held):
                signals.append(
                    SignalSpec(
                        symbol=sym,
                        action="close",
                        strength=0.6,
                        horizon="months",
                        rationale=f"regime off ({plan.regime_note}); exiting all positions",
                    )
                )
            return signals

        # -- every session: held names that could not be scored this run are no longer
        # eligible (left the universe, no bars / delisted, history or currency guard)
        for sym in sorted(held):
            if sym in plan.scores:
                continue
            why = plan.dropped.get(sym, "no longer in the universe")
            signals.append(
                SignalSpec(
                    symbol=sym,
                    action="close",
                    strength=0.5,
                    horizon="months",
                    rationale=f"no longer eligible: {why}",
                )
            )
        if held and not plan.rebalance_day:
            return signals  # hold between rebalance days (top-N rotation waits)

        # -- rebalance day (or a flat book): rotate out of names that left the top-N
        for sym in sorted(held):
            if sym in plan.top or sym not in plan.scores:
                continue
            signals.append(
                SignalSpec(
                    symbol=sym,
                    action="close",
                    strength=0.5,
                    horizon="months",
                    rationale=f"left top-{top_n}: 12-1 momentum {plan.scores[sym]:+.2%}",
                )
            )
        if plan.regime_off:
            return signals  # no new buys, no top-ups while the regime is off

        for i, sym in enumerate(plan.top):
            if sym in held:
                drift = plan.drift.get(sym, 0.0)
                if abs(drift) <= band:
                    continue
                action = "rebalance"
                extra = f"; drift {drift:+.1%} > band {band:.0%}"
            else:
                action, extra = "buy", ""
            signals.append(
                SignalSpec(
                    symbol=sym,
                    action=action,
                    strength=round(1.0 - i / max(n_ranked, 1), 2),
                    horizon="months",
                    rationale=(
                        f"12-1 momentum {plan.scores[sym]:+.2%}, rank {i + 1}/{n_ranked}; "
                        f"{plan.regime_note}; weight {plan.weights[sym]:.2f}%{extra}"
                    ),
                    size_pct_of_bucket=plan.weights[sym],
                )
            )
        return signals
