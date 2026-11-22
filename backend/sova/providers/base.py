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
    tokens_in: int | None = None  # uncached input tokens billed at full price
    tokens_out: int | None = None
    # Prompt-cache accounting (Bedrock/Anthropic): reads bill ~10%, writes ~125%.
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def context_tokens(self) -> int:
        """Everything the model saw: uncached + cache reads + cache writes."""
        return (
            (self.tokens_in or 0) + (self.cache_read_tokens or 0) + (self.cache_write_tokens or 0)
        )

    @property
    def truncated(self) -> bool:
        """True when the provider reported that the reply hit the output-token limit
        (Bedrock Converse `stopReason == "max_tokens"`, Ollama `done_reason == "length"`)."""
        return self.raw.get("stopReason") == "max_tokens" or self.raw.get("done_reason") == "length"


class LLMRefusal(RuntimeError):
    """The model declined the request (a safety-classifier refusal, not an outage and not
    a malformed reply): retrying the same prompt is pointless. Provider-neutral, so callers
    catch `sova.providers.base.LLMRefusal` without importing an adapter. `model` is the
    model that refused, `usage` what that call still cost ({input, output, cache_read,
    cache_write}); `call_structured` adds `usage_by_model` (the refused call plus any
    earlier attempt of the same structured call) before re-raising."""

    def __init__(
        self,
        message: str,
        *,
        model: str,
        provider: str = "",
        category: str | None = None,
        explanation: str | None = None,
        usage: dict[str, int] | None = None,
    ):
        super().__init__(message)
        self.model = model
        self.provider = provider
        self.category = category
        self.explanation = explanation
        self.usage: dict[str, int] = dict(usage or {})
        self.usage_by_model: dict[str, dict[str, int]] = {}


class LLMProvider(ABC):
    """Chat + embeddings. Implementations: Bedrock (default), Ollama, echo.

    `messages` are {"role", "content"} dicts. A message may carry `"cache": True`,
    meaning "everything up to and including this block is a stable prefix worth
    caching" — providers with prompt caching place a breakpoint there; others
    ignore the flag. Consecutive same-role messages form one turn with several
    content blocks (system blocks share the `system` field)."""

    name: str

    @abstractmethod
    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse: ...

    # temperature is None by default: current frontier models reject explicit
    # sampling params; adapters pass it through only when a caller sets it.
    # max_tokens is None by default (provider/model default): a caller that knows the
    # size of the answer it wants (e.g. a budgeted structured reply) sets it and the
    # adapter maps it to its own knob (Bedrock inferenceConfig.maxTokens, Ollama
    # options.num_predict); adapters without one ignore it. A reply cut off at the
    # limit is reported in `LLMResponse.raw` (Bedrock stopReason, Ollama done_reason)
    # and `LLMResponse.truncated` reads it.

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...


# ------------------------------------------------------------------ Source check
@dataclass
class SourceCheck:
    """Result of a connectivity probe, shown by `sova check-sources`."""

    name: str
    ok: bool
    detail: str
    configured: bool = True  # False when the source needs a key that is blank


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
    """Historical/delayed bars for a set of asset classes.

    `symbol` is Sova's canonical symbol (e.g. 'AAPL', 'RELIANCE.NS', 'CL=F',
    'BTC-USD', 'EURUSD=X'); adapters translate to vendor formats internally.
    Adapters raise `SourceUnavailable` for quota/auth/network failures so the
    fallback chain can move on; they return [] for "no data for this symbol".
    """

    name: str
    asset_classes: frozenset[str] = frozenset()

    def supports(self, asset_class: str) -> bool:
        return not self.asset_classes or asset_class in self.asset_classes

    def is_configured(self) -> bool:
        """False when a required API key is blank; the chain skips such sources
        and `check-sources` lists them as SKIP instead of FAIL."""
        return True

    @abstractmethod
    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]: ...

    @abstractmethod
    def check(self) -> SourceCheck: ...


class SourceUnavailable(RuntimeError):
    """Quota exhausted, auth failed, or network down — try the next source."""


class SourceNotEntitled(SourceUnavailable):
    """The plan does not include this endpoint (premium-only, or the free quota is
    spent for the day). Not a failure of ours: ingestion records it as `skipped`,
    logs it once a day at INFO and falls back to the other sources."""


# -------------------------------------------------------------------------- News
@dataclass
class NewsItem:
    """One raw item from any news/OSINT source, before dedup/canonicalization."""

    title: str
    url: str | None
    published_at: datetime | None
    text: str | None = None
    external_id: str | None = None
    symbols: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


class NewsSource(ABC):
    """Pull-based news/OSINT source. Each call returns items newer than `since`
    (best effort; the ingestion service dedups by content hash anyway)."""

    name: str
    kind: str = "api"  # matches sources.kind CHECK

    def is_configured(self) -> bool:
        return True

    @abstractmethod
    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]: ...

    @abstractmethod
    def check(self) -> SourceCheck: ...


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
    # Simulators only: fill at this reference (e.g. the session open a deferred order was
    # waiting for) stamped `reference_at`, instead of the broker's own latest price. A real
    # broker ignores both and fills at its market.
    reference_price: Decimal | None = None
    reference_at: datetime | None = None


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
