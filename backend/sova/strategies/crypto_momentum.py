"""Crypto dual momentum with volatility-targeted sizing (code only, 24/7).

Universe BTC-USD / ETH-USD / SOL-USD (config). Daily bars (00:00 UTC candles).

- Dual momentum: 12-week (84d) and 4-week (28d) simple returns; an asset is eligible
  when both are positive (absolute momentum), ranked by their mean (relative
  momentum); the top-N eligible are held.
- Regime filter: BTC close above its 100-day SMA, else the strategy is flat (closes
  everything, opens nothing) - playbook 07 §7: BTC "trend" in liquidity regimes is
  Nasdaq trend with leverage, so the filter is the falsifier for every position.
- Sizing: volatility targeting. weight_i = target_vol / realized_vol_i (30-day
  annualised, sqrt(365)), capped per asset and at a gross cap. Recomputed every tick,
  but a position is only re-sized when the drift exceeds `rebalance_band_pct` - the
  simulator's 25 bps taker fee makes daily fine-tuning a losing habit.
- Cadence: the worker ticks `on_schedule` every 4h (`rebalance: "4h"`) or once per new
  daily bar (`rebalance: "daily"`, default). Extra ticks are idempotent: same bars,
  same targets, drift inside the band, no signals.

Expected-edge note (fees): each full turnover of the bucket costs 2 x 25 bps + slippage
(5-10 bps) = 60-70 bps. Weekly-scale weight refreshes with a 5-point band turn over
roughly 10-20% of the bucket per week -> 0.3-0.7%/month of fee drag, so the momentum
premium has to clear ~4-8%/year before the strategy is worth its costs. Membership
changes (entering/exiting on the 84/28-day signals) are the other cost centre: a
choppy range (2019, 2022 style) that flips eligibility every few weeks roughly
doubles the drag. See docs/strategies/crypto-momentum.md.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sova.execution import portfolio as pf
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext

DAYS_PER_YEAR = 365  # crypto trades every calendar day

DEFAULTS: dict[str, Any] = {
    "universe": ["BTC-USD", "ETH-USD", "SOL-USD"],
    "long_lookback_days": 84,  # 12 weeks
    "short_lookback_days": 28,  # 4 weeks
    "require_both_positive": True,  # absolute-momentum gate on both horizons
    # Hysteresis (playbook 07 §7 "require confirmation"): enter only when the gated
    # returns exceed +buffer, exit a holding only when one drops below -buffer.
    "momentum_buffer_pct": 2.0,
    "top_n": 3,
    "vol_window_days": 30,
    "target_vol_pct": 20.0,  # annualised volatility each position is sized to
    "max_weight_pct": 50.0,  # per-asset cap, % of the strategy bucket
    "gross_cap_pct": 100.0,  # sum of weights cap, % of the bucket (no leverage)
    "regime_symbol": "BTC-USD",
    "regime_sma_days": 100,
    "regime_buffer_pct": 5.0,  # while invested, exit only when BTC < SMA x (1 - 5%)
    "rebalance": "daily",  # 'daily' (once per new bar) | '4h' (every tick)
    "rebalance_band_pct": 5.0,  # re-size only when |target - current| >= this (pp of bucket)
    "fee_bps": 25,  # sim taker fee (documented; the sim applies it, the strategy plans for it)
    "fractional_units": True,
    "default_size_pct": 10,
    "asset_class": "crypto",
    "benchmark": "BTC-USD",
    "slippage_buffer_bps": 10,
}


# ------------------------------------------------------------------ pure math
def simple_return(closes: Sequence[Decimal | float], lookback: int) -> float | None:
    """close[-1] / close[-1 - lookback] - 1, or None without enough history."""
    if lookback <= 0 or len(closes) <= lookback:
        return None
    start = float(closes[-1 - lookback])
    if start <= 0:
        return None
    return float(closes[-1]) / start - 1.0


def dual_momentum_scores(
    closes_by_symbol: dict[str, Sequence[Decimal | float]],
    long_days: int = 84,
    short_days: int = 28,
    require_both_positive: bool = True,
    buffer_pct: float = 0.0,
) -> dict[str, dict[str, float]]:
    """Per symbol: long/short returns, mean score, `eligible` (entry: gated returns
    above +buffer) and `exit` (a gated return below -buffer). Between the two bands a
    holding is kept and a new entry is not made - the hysteresis that stops the 28-day
    leg from flipping membership every other day. Symbols without `long_days + 1`
    closes are omitted."""
    b = float(buffer_pct) / 100.0
    out: dict[str, dict[str, float]] = {}
    for sym, closes in closes_by_symbol.items():
        r_long = simple_return(closes, long_days)
        r_short = simple_return(closes, short_days)
        if r_long is None or r_short is None:
            continue
        if require_both_positive:
            eligible = r_long > b and r_short > b
            exit_ = r_long < -b or r_short < -b
        else:
            eligible = r_long > b
            exit_ = r_long < -b
        out[sym] = {
            "long": r_long,
            "short": r_short,
            "score": (r_long + r_short) / 2.0,
            "eligible": bool(eligible),
            "exit": bool(exit_),
        }
    return out


def rank_eligible(scores: dict[str, dict[str, float]], top_n: int) -> list[str]:
    ranked = sorted(
        (s for s, v in scores.items() if v["eligible"]),
        key=lambda s: (scores[s]["score"], s),
        reverse=True,
    )
    return ranked[: max(int(top_n), 0)]


def realized_vol_pct(closes: Sequence[Decimal | float], window: int = 30) -> float | None:
    """Annualised volatility (%) of daily log returns over the last `window` returns."""
    if window < 2 or len(closes) < window + 1:
        return None
    tail = [float(c) for c in closes[-(window + 1) :]]
    rets = [math.log(tail[i] / tail[i - 1]) for i in range(1, len(tail)) if tail[i - 1] > 0]
    if len(rets) < 2:
        return None
    sd = statistics.stdev(rets)
    return sd * math.sqrt(DAYS_PER_YEAR) * 100.0


def vol_target_weights(
    vols_pct: dict[str, float | None],
    target_vol_pct: float,
    max_weight_pct: float,
    gross_cap_pct: float,
) -> dict[str, float]:
    """weight_i = target / vol_i (as % of bucket), capped per asset, then scaled so the
    sum never exceeds the gross cap. Assets without a vol estimate get nothing."""
    raw: dict[str, float] = {}
    for sym, vol in vols_pct.items():
        if vol is None or vol <= 0:
            continue
        raw[sym] = min(float(target_vol_pct) / float(vol) * 100.0, float(max_weight_pct))
    gross = sum(raw.values())
    if gross > float(gross_cap_pct) > 0:
        scale = float(gross_cap_pct) / gross
        raw = {s: w * scale for s, w in raw.items()}
    return {s: round(w, 4) for s, w in raw.items()}


def regime_ok(
    closes: Sequence[Decimal | float],
    sma_days: int = 100,
    buffer_pct: float = 0.0,
    invested: bool = False,
) -> bool | None:
    """True when the last close is above the `sma_days` simple moving average. While
    `invested`, the regime only turns off below SMA x (1 - buffer): a close that dips a
    hair under the average does not flatten the book (hysteresis). None without enough
    history (callers treat None as risk-off)."""
    if sma_days <= 0 or len(closes) < sma_days:
        return None
    window = [float(c) for c in closes[-sma_days:]]
    sma = sum(window) / len(window)
    last = float(closes[-1])
    if invested:
        return last >= sma * (1 - float(buffer_pct) / 100.0)
    return last > sma


# ------------------------------------------------------------------- strategy
@register
class CryptoMomentum(CodeStrategy):
    key = "crypto_momentum"
    name = "Crypto dual momentum (12w/4w), vol-targeted, BTC>SMA100 regime filter"
    family = "quant"
    markets = ["CRYPTO"]
    default_config = DEFAULTS

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        long_days = int(self.cfg(ctx, "long_lookback_days"))
        short_days = int(self.cfg(ctx, "short_lookback_days"))
        vol_window = int(self.cfg(ctx, "vol_window_days"))
        sma_days = int(self.cfg(ctx, "regime_sma_days"))
        regime_symbol = str(self.cfg(ctx, "regime_symbol"))
        band = float(self.cfg(ctx, "rebalance_band_pct"))
        universe = self.universe(ctx)
        need = max(long_days, sma_days, vol_window) + 2

        closes = {sym: [b.close for b in ctx.bars(sym, need, "1d")] for sym in universe}
        regime_closes = (
            closes[regime_symbol]
            if regime_symbol in closes
            else [b.close for b in ctx.bars(regime_symbol, need, "1d")]
        )
        held = {s: q for s, q in ctx.positions().items() if q > 0}
        regime_buffer = float(self.cfg(ctx, "regime_buffer_pct"))
        regime = regime_ok(regime_closes, sma_days, regime_buffer, invested=bool(held))
        signals: list[SignalSpec] = []

        if not regime:
            why = (
                f"{regime_symbol} below SMA{sma_days}"
                + (f" x (1 - {regime_buffer:g}%)" if held else "")
                if regime is False
                else f"no regime read ({regime_symbol} needs {sma_days} closes)"
            )
            for sym in sorted(held):
                signals.append(
                    SignalSpec(
                        symbol=sym,
                        action="close",
                        strength=1.0,
                        horizon="weeks",
                        rationale=f"regime filter off: {why}; flat",
                    )
                )
            return signals

        buffer = float(self.cfg(ctx, "momentum_buffer_pct"))
        top_n = int(self.cfg(ctx, "top_n"))
        scores = dual_momentum_scores(
            closes, long_days, short_days, bool(self.cfg(ctx, "require_both_positive")), buffer
        )
        # hysteresis: keep holdings that have not breached the exit band, then fill the
        # remaining top-N slots with the best new entries
        keep = [s for s in sorted(held) if s in scores and not scores[s]["exit"]]
        new = [s for s in rank_eligible(scores, top_n) if s not in held]
        top = keep + new[: max(top_n - len(keep), 0)]
        top.sort(key=lambda s: (scores[s]["score"], s), reverse=True)
        vols = {sym: realized_vol_pct(closes[sym], vol_window) for sym in top}
        weights = vol_target_weights(
            vols,
            float(self.cfg(ctx, "target_vol_pct")),
            float(self.cfg(ctx, "max_weight_pct")),
            float(self.cfg(ctx, "gross_cap_pct")),
        )
        current = self._current_weights(ctx, held, closes)

        # exits: held but no longer eligible (or unpriceable)
        for sym in sorted(held):
            if sym in weights:
                continue
            v = scores.get(sym)
            why = (
                f"12w {v['long']:+.1%} / 4w {v['short']:+.1%} breached the -{buffer:g}% exit buffer"
                if v is not None and v["exit"]
                else f"left top-{top_n} or no volatility estimate"
                if v is not None
                else "insufficient history"
            )
            signals.append(
                SignalSpec(symbol=sym, action="close", strength=0.7, horizon="weeks", rationale=why)
            )

        for sym in top:
            pct = weights.get(sym)
            if pct is None or pct <= 0:
                continue
            v = scores[sym]
            why = (
                f"12w {v['long']:+.1%} / 4w {v['short']:+.1%}, rank {top.index(sym) + 1}/{len(top)}"
                f"; vol {vols[sym]:.1f}% -> target {pct:.1f}% of bucket "
                f"(target vol {float(self.cfg(ctx, 'target_vol_pct')):.0f}%)"
            )
            strength = round(min(max(v["score"], 0.0) * 2 + 0.2, 1.0), 2)
            if sym not in held:
                signals.append(
                    SignalSpec(
                        symbol=sym,
                        action="buy",
                        strength=strength,
                        horizon="weeks",
                        rationale=f"enter: {why}",
                        size_pct_of_bucket=pct,
                    )
                )
                continue
            cur = current.get(sym)
            if cur is not None and abs(pct - cur) < band:
                continue  # inside the band: not worth 25 bps
            drift = f" (held {cur:.1f}%)" if cur is not None else ""
            signals.append(
                SignalSpec(
                    symbol=sym,
                    action="rebalance",
                    strength=strength,
                    horizon="weeks",
                    rationale=f"re-size: {why}{drift}",
                    size_pct_of_bucket=pct,
                )
            )
        return signals

    # ---------------------------------------------------------------- weights
    def _current_weights(
        self,
        ctx: StrategyContext,
        held: dict[str, Decimal],
        closes: dict[str, list],
    ) -> dict[str, float]:
        """Held notional as % of the bucket the engine would size against (allocator
        target x equity, else config.bucket_pct x equity). Empty without a session -
        callers then re-size on every tick (pure tests)."""
        if not held or ctx.session is None:
            return {}
        try:
            from sova.execution.engine import ExecutionEngine

            price_fn = _closes_price_fn(closes)
            val = pf.valuation(ctx.session, ctx.portfolio, ctx.now, price_fn=price_fn)
            probe = ExecutionEngine(
                ctx.session,
                broker=None,
                risk_engine=None,
                portfolio=ctx.portfolio,
                now_fn=lambda: ctx.now,
                write_snapshot=False,
            )
            bucket, _ = probe.bucket_notional(ctx.strategy, ctx.now, Decimal(val.equity))
        except Exception:
            return {}
        if bucket <= 0:
            return {}
        out: dict[str, float] = {}
        for sym, qty in held.items():
            px = price_fn(sym)
            if px is None:
                continue
            out[sym] = float(Decimal(qty) * Decimal(px) / bucket * 100)
        return out


def _closes_price_fn(closes: dict[str, list]):
    def price_fn(symbol: str, at=None) -> Decimal | None:
        series = closes.get(symbol)
        return Decimal(str(series[-1])) if series else None

    return price_fn
