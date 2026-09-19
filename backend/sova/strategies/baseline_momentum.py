"""Baseline 12-1 cross-sectional momentum over a configurable ETF universe.

Score = close[t - skip] / close[t - lookback] - 1 (the classic 12-1: twelve
months of return, skipping the most recent month). Top-N by score, equal
weight inside the strategy's bucket, rebalanced weekly (first run enters
immediately). Code only, family 'quant' (design §3 "Quant momentum US").
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext

DEFAULTS = {
    "universe": ["SPY", "QQQ", "IWM", "XLE", "GLD", "TLT", "EFA", "EEM", "VNQ", "DBC"],
    "lookback_days": 252,  # trading days ~ 12 months
    "skip_days": 21,  # trading days ~ 1 month
    "top_n": 3,
    "rebalance_weekday": 4,  # Friday close -> executes next session open
    "long_only_positive": True,  # skip names with negative momentum (stay in cash)
    "default_size_pct": 5,
    "benchmark": "SPY",
    "asset_class": "etf",
}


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


@register
class BaselineMomentum(CodeStrategy):
    key = "baseline_momentum"
    name = "Baseline 12-1 momentum (US ETFs, top-N equal weight, weekly)"
    family = "quant"
    markets = ["US"]
    default_config = DEFAULTS

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        lookback = int(self.cfg(ctx, "lookback_days"))
        skip = int(self.cfg(ctx, "skip_days"))
        top_n = int(self.cfg(ctx, "top_n"))
        positive_only = bool(self.cfg(ctx, "long_only_positive"))
        held = {s: q for s, q in ctx.positions().items() if q > 0}
        rebalance_day = ctx.now.weekday() == int(self.cfg(ctx, "rebalance_weekday"))
        if held and not rebalance_day:
            return []

        universe = self.universe(ctx)
        closes = {
            sym: [b.close for b in ctx.bars(sym, lookback + skip + 5, "1d")] for sym in universe
        }
        scores = momentum_scores(closes, lookback, skip)
        if not scores:
            return []
        top = rank_symbols(scores, top_n, positive_only)
        weight = 100.0 / len(top) if top else 0.0
        n_ranked = len(scores)
        signals: list[SignalSpec] = []
        for sym in sorted(held):
            if sym not in top:
                score = scores.get(sym)
                why = f"12-1 momentum {score:+.2%}" if score is not None else "insufficient history"
                signals.append(
                    SignalSpec(
                        symbol=sym,
                        action="close",
                        strength=0.5,
                        horizon="months",
                        rationale=f"left top-{top_n}: {why}",
                    )
                )
        for i, sym in enumerate(top):
            signals.append(
                SignalSpec(
                    symbol=sym,
                    action="rebalance" if sym in held else "buy",
                    strength=round(1.0 - i / max(n_ranked, 1), 2),
                    horizon="months",
                    rationale=f"12-1 momentum {scores[sym]:+.2%}, rank {i + 1}/{n_ranked}",
                    size_pct_of_bucket=weight,
                )
            )
        return signals
