"""Ports (hexagonal architecture). Every environment-dependent concern lives
behind one of these interfaces so the same core runs on a laptop, a VPS, or
AWS-managed services by swapping adapters, never rewriting the core.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any


# --------------------------------------------------------------------------- LLM
@dataclass
class LLMResponse:
    text: str
    model: str
    tokens_in: int | None = None
    tokens_out: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class LLMProvider(ABC):
    """Chat + embeddings. Implementations: Ollama (now), Bedrock/Anthropic (later)."""

    name: str

    @abstractmethod
    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
    ) -> LLMResponse: ...
    # temperature is None by default: current frontier models reject explicit
    # sampling params; adapters pass it through only when a caller sets it.

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...


# ------------------------------------------------------------------- Market data
@dataclass
class BarData:
    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None = None


class MarketDataSource(ABC):
    """Historical/delayed bars. Implementations arrive in Phase 1 ingestion."""

    name: str

    @abstractmethod
    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]: ...


# ------------------------------------------------------------------------ Broker
class LiveTradingLockedError(RuntimeError):
    """Raised on any attempt to route a live order. The live gate (ADR-0005)
    is opened only by explicit owner approval in a future phase — there is
    deliberately no code path or configuration flag that bypasses this today."""


def assert_paper_mode(mode: str) -> None:
    if mode != "paper":
        raise LiveTradingLockedError(
            "Live trading is hard-gated: paper is the only execution mode. "
            "See docs/decisions/ADR-0005-live-trading-gate.md"
        )


@dataclass
class OrderRequest:
    symbol: str
    side: str  # 'buy' | 'sell'
    quantity: Decimal
    order_type: str = "market"
    limit_price: Decimal | None = None
    mode: str = "paper"


@dataclass
class FillResult:
    quantity: Decimal
    price: Decimal
    fee: Decimal
    filled_at: datetime


@dataclass
class OrderResult:
    status: str  # 'filled' | 'rejected' | 'submitted'
    broker_order_id: str | None = None
    fills: list[FillResult] = field(default_factory=list)
    reason: str | None = None


class BrokerAdapter(ABC):
    """Order routing. All Phase 3 implementations are paper (Alpaca paper,
    Tradier sandbox, internal simulator). Live adapters do not exist yet."""

    name: str
    mode: str = "paper"

    @abstractmethod
    def submit_order(self, request: OrderRequest) -> OrderResult: ...

    @abstractmethod
    def get_positions(self) -> dict[str, Decimal]: ...


# --------------------------------------------------------------------- Scheduler
class SchedulerPort(ABC):
    """Cron-style job registration. Local APScheduler now; EventBridge later."""

    @abstractmethod
    def add_cron_job(self, key: str, cron: str, fn: Callable[[], None]) -> None: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def shutdown(self) -> None: ...
