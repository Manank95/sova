"""Null baselines every real strategy must beat (design §3, project plan P4):

- `null_buy_hold`: buy the benchmark once, hold.
- `null_random`: each session, long or flat on the benchmark by a seeded coin flip.
  The flip is keyed by (seed, session date), so the series is reproducible
  regardless of how many times or in what order it is evaluated.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import date

from sova.execution import manifest
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext

KEYS = manifest.YARDSTICKS


def random_direction_series(days: Sequence[date], seed: int, p_long: float = 0.5) -> list[int]:
    """1 = long, 0 = flat for each day; deterministic per (seed, day)."""
    return [1 if random.Random(f"{seed}:{d.isoformat()}").random() < p_long else 0 for d in days]


@register
class BuyAndHold(CodeStrategy):
    key = "null_buy_hold"
    name = "Null baseline: buy and hold benchmark"
    family = "quant"
    markets = ["US"]
    default_config = {"benchmark": "SPY", "universe": ["SPY"], "asset_class": "etf"}

    def universe(self, ctx: StrategyContext) -> list[str]:
        return [self.cfg(ctx, "benchmark", "SPY")]

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        bench = self.cfg(ctx, "benchmark", "SPY")
        if ctx.positions().get(bench, 0) > 0:
            return []
        return [
            SignalSpec(
                symbol=bench,
                action="buy",
                strength=1.0,
                horizon="months",
                rationale="null baseline: buy and hold the benchmark",
                size_pct_of_bucket=100.0,
            )
        ]


@register
class RandomDirection(CodeStrategy):
    key = "null_random"
    name = "Null baseline: seeded random long/flat on benchmark"
    family = "quant"
    markets = ["US"]
    default_config = {
        "benchmark": "SPY",
        "universe": ["SPY"],
        "seed": 42,
        "p_long": 0.5,
        "asset_class": "etf",
    }

    def universe(self, ctx: StrategyContext) -> list[str]:
        return [self.cfg(ctx, "benchmark", "SPY")]

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        bench = self.cfg(ctx, "benchmark", "SPY")
        seed = int(self.cfg(ctx, "seed", 42))
        p_long = float(self.cfg(ctx, "p_long", 0.5))
        want_long = random_direction_series([ctx.now.date()], seed, p_long)[0] == 1
        held = ctx.positions().get(bench, 0) > 0
        if want_long and not held:
            return [
                SignalSpec(
                    symbol=bench,
                    action="buy",
                    strength=0.5,
                    horizon="days",
                    rationale=f"null baseline: coin flip long (seed {seed})",
                    size_pct_of_bucket=100.0,
                )
            ]
        if not want_long and held:
            return [
                SignalSpec(
                    symbol=bench,
                    action="close",
                    strength=0.5,
                    horizon="days",
                    rationale=f"null baseline: coin flip flat (seed {seed})",
                )
            ]
        return []
