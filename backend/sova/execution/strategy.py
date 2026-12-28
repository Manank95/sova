"""Strategy protocol and the context a strategy may read.

Binding shapes from docs/design/p3-execution-layout.md. A strategy never touches
brokers, risk limits or the allocation: it emits `SignalSpec`s and the engine
turns them into decisions, orders and fills (or records why it refused).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from sqlalchemy.orm import Session

from sova.models import Bar, Event, Portfolio, Prediction, Strategy
from sova.models.trading import SIGNAL_ACTIONS, STRATEGY_FAMILIES
from sova.providers.base import LLMProvider

HORIZONS = ("hours", "days", "weeks", "months")


class SignalValidationError(ValueError):
    pass


@dataclass
class SignalSpec:
    symbol: str
    action: str  # 'buy' | 'sell' | 'close' | 'hold' | 'rebalance'  (Signal.action CHECK)
    strength: float  # 0..1
    horizon: str  # 'hours' | 'days' | 'weeks' | 'months'
    rationale: str
    prediction_id: uuid.UUID | None = None
    size_pct_of_bucket: float | None = None  # strategy's own sizing rule; engine caps it
    stop_price: Decimal | None = None
    target_price: Decimal | None = None
    expires_at: datetime | None = None

    def validate(self) -> None:
        if not self.symbol or not self.symbol.strip():
            raise SignalValidationError("signal needs a symbol")
        if self.action not in SIGNAL_ACTIONS:
            raise SignalValidationError(
                f"action must be one of {SIGNAL_ACTIONS}, got {self.action!r}"
            )
        if not (0.0 <= float(self.strength) <= 1.0):
            raise SignalValidationError("strength must be within [0, 1]")
        if self.horizon not in HORIZONS:
            raise SignalValidationError(f"horizon must be one of {HORIZONS}, got {self.horizon!r}")
        if not self.rationale or not self.rationale.strip():
            raise SignalValidationError("every signal records a rationale")
        if self.size_pct_of_bucket is not None and not (0 < float(self.size_pct_of_bucket) <= 100):
            raise SignalValidationError("size_pct_of_bucket must be within (0, 100]")


@dataclass
class StrategyContext:
    """Everything a strategy may read. Code-only strategies should stick to the
    callables; `session` is there for LLM-operated strategies that need the graph."""

    now: datetime
    portfolio: Portfolio
    strategy: Strategy  # the DB row (params in .config)
    # (symbol, n, timeframe) -> bars newest last; nothing whose close is after `now`
    bars: Callable[[str, int, str], list[Bar]]
    # this strategy's open quantities by symbol
    positions: Callable[[], dict[str, Decimal]]
    # open predictions filtered by symbol / entity / min confidence, registered before `now`
    predictions: Callable[..., list[Prediction]]
    is_open: Callable[[str], bool]  # market key -> open at `now`
    llm: LLMProvider | None
    session: Session
    # the money this strategy may use at `now`: what `size_pct_of_bucket` is a share of
    bucket: Callable[[], Decimal] = lambda: Decimal(0)

    def config(self, key: str, default: Any = None) -> Any:
        return self.strategy.config.get(key, default)


@runtime_checkable
class StrategyProtocol(Protocol):
    key: str
    family: str  # in Strategy.family CHECK
    markets: list[str]

    def universe(self, ctx: StrategyContext) -> list[str]: ...

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]: ...

    def on_event(self, ctx: StrategyContext, event: Event) -> list[SignalSpec]: ...

    def on_bar(self, ctx: StrategyContext, symbol: str, bar: Bar) -> list[SignalSpec]: ...


class CodeStrategy:
    """Convenience base for code-only strategies: never calls the LLM, ignores
    event/bar hooks unless overridden, reads params from `default_config`
    overlaid by the DB row's `strategies.config`."""

    key: str = ""
    name: str = ""
    family: str = "quant"
    markets: list[str] = ["US"]
    is_custom: bool = False
    default_config: dict[str, Any] = {}

    def cfg(self, ctx: StrategyContext, key: str, default: Any = None) -> Any:
        if key in ctx.strategy.config:
            return ctx.strategy.config[key]
        return self.default_config.get(key, default)

    def universe(self, ctx: StrategyContext) -> list[str]:
        return list(self.cfg(ctx, "universe", []) or [])

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        return []

    def on_event(self, ctx: StrategyContext, event: Event) -> list[SignalSpec]:
        return []

    def on_bar(self, ctx: StrategyContext, symbol: str, bar: Bar) -> list[SignalSpec]:
        return []


def validate_strategy_class(cls: type) -> None:
    key = getattr(cls, "key", "")
    if not key:
        raise TypeError(f"{cls.__name__} has no `key`")
    family = getattr(cls, "family", None)
    if family not in STRATEGY_FAMILIES:
        raise TypeError(f"{cls.__name__}.family={family!r} not in {STRATEGY_FAMILIES}")
    for hook in ("universe", "on_schedule", "on_event", "on_bar"):
        if not callable(getattr(cls, hook, None)):
            raise TypeError(f"{cls.__name__} lacks {hook}()")
