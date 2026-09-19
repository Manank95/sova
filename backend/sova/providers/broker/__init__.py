"""Broker adapters — paper only (ADR-0005).

`build_broker(settings, name)` is the single construction point; `default_broker_name`
picks Alpaca paper when keys are configured and the in-process simulator otherwise.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sova.providers.base import BrokerAdapter
from sova.providers.broker.alpaca_paper import AlpacaPaperBroker
from sova.providers.broker.sim import (
    FeeModel,
    FeeSchedule,
    PriceFn,
    SimulatedPaperBroker,
    classify_symbol,
)

if TYPE_CHECKING:
    from sova.config import Settings

BROKERS = ("sim", "alpaca_paper")

__all__ = [
    "BROKERS",
    "AlpacaPaperBroker",
    "FeeModel",
    "FeeSchedule",
    "SimulatedPaperBroker",
    "build_broker",
    "classify_symbol",
    "default_broker_name",
]


def default_broker_name(settings: Settings) -> str:
    return "alpaca_paper" if settings.alpaca_api_key and settings.alpaca_api_secret else "sim"


def _no_price(symbol: str, at: datetime) -> Decimal | None:
    """Placeholder when the caller wired no price source: orders are refused with a
    clear reason instead of filling at a made-up price."""
    return None


def build_broker(
    settings: Settings,
    name: str = "sim",
    price_fn: PriceFn | None = None,
    **kwargs: Any,
) -> BrokerAdapter:
    """`kwargs` pass through to the adapter (sim: allow_closed, now_fn, fee_model,
    starting_cash...; alpaca_paper: client, budget)."""
    if name == "sim":
        return SimulatedPaperBroker(price_fn or _no_price, **kwargs)
    if name == "alpaca_paper":
        return AlpacaPaperBroker(
            settings.alpaca_api_key,
            settings.alpaca_api_secret,
            settings.alpaca_base_url,
            **kwargs,
        )
    raise ValueError(f"unknown broker {name!r}; choose one of {', '.join(BROKERS)}")
