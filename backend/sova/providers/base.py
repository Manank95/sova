"""Ports (hexagonal architecture). Every environment-dependent concern lives
behind one of these interfaces so the same core runs on a laptop, a VPS, or
AWS-managed services by swapping adapters, never rewriting the core.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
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


# ------------------------------------------------------- LLM: tools and streaming
# A second, optional capability beside `LLMProvider.chat` (P5 M3, the chat dock). Nothing
# that calls `chat()` is affected: an adapter that can run a tool-using, streamed turn
# also subclasses `ToolChatProvider`; the others do not, and `require_tool_chat` says so.
#
# Message list for `stream_chat` (a superset of the `chat()` shape):
#   {"role": "system", "content": str, "cache": bool}
#   {"role": "user", "content": str}
#   {"role": "assistant", "content": str}                    a turn from stored history
#   <the dict a StopEvent returned as `message`>             this turn's assistant step,
#       {"role": "assistant", "content": str, "tool_calls": [{id, name, arguments}],
#        "provider": name, "native": <the provider's own content blocks>}
#   {"role": "tool", "results": [{"id", "name", "content": str, "is_error": bool}]}
# The assistant step is passed back as it was returned: `native` keeps what the provider
# needs to see again (Anthropic thinking blocks and their signatures, Bedrock reasoning
# blocks). An adapter given a step another provider wrote (the backup took over inside
# a turn) rebuilds it from `content` and `tool_calls`.
@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    # The parsed arguments; None when the model's JSON could not be parsed (`invalid`
    # then says why and `raw` holds what was received). The caller validates the
    # arguments against the tool's own schema before running anything.
    arguments: dict[str, Any] | None
    raw: str = ""
    invalid: str | None = None


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolCallEvent:
    call: ToolCall


@dataclass
class UsageEvent:
    """Tokens of ONE model call, in the split the cost ledger prices. `partial` is the
    early reading some providers give (Anthropic: the input side, at message start), so
    a call abandoned mid-stream can still be metered; the final event replaces it."""

    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    provider: str = ""
    partial: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    def as_usage(self) -> dict[str, int]:
        return {
            "input": self.tokens_in,
            "output": self.tokens_out,
            "cache_read": self.cache_read_tokens,
            "cache_write": self.cache_write_tokens,
        }


# Stop reasons, provider-neutral. Anything else a provider reports is passed through.
STOP_END = "end_turn"
STOP_TOOLS = "tool_use"
STOP_MAX_TOKENS = "max_tokens"
STOP_REFUSAL = "refusal"


@dataclass
class StopEvent:
    reason: str
    message: dict[str, Any] = field(default_factory=dict)  # append to the message list
    detail: str | None = None  # a refusal's category / explanation


@dataclass
class Heartbeat:
    """The model is producing something the caller is not shown (thinking, a tool
    input). It carries nothing; it exists so a caller's clock and cancel flag are read
    while a call is otherwise silent."""


ChatEvent = TextDelta | ToolCallEvent | UsageEvent | StopEvent | Heartbeat


# The only stop reason on which a caller may run the tool calls of a reply. Under any
# other (the output limit, a refusal, a context-window stop, a paused turn, a malformed
# tool call) a tool input can be incomplete and still parse, so adapters hand on NO
# tool call, and the chat loop checks again.
RUNNABLE_STOP = STOP_TOOLS


class ToolChatUnsupported(RuntimeError):
    """The selected provider cannot run a tool-using, streamed turn."""


class ChatStreamError(RuntimeError):
    """The provider's stream broke the protocol (it ended without a stop reason). The
    message is ours and safe to show; it never quotes model output."""


class ToolChatProvider(ABC):
    """One model call of a tool loop, streamed. Yields, in order: `TextDelta`s as the
    text arrives, one `ToolCallEvent` per COMPLETE tool call, `UsageEvent` (possibly a
    partial one first), and last a `StopEvent` whose `message` is the assistant step to
    append before the tool results. Outage fallback and model-id dialects behave as in
    `chat()`. A refusal is a `StopEvent(reason="refusal")`, not an exception: the text
    already streamed has reached the reader. A `Heartbeat` may come at any point before
    the stop: an adapter sends one whenever the model produced something that is not
    text (thinking, a piece of a tool input).

    `timeout_s` is the caller's deadline for THIS call: the adapter uses it as its
    network timeout and makes one attempt, with no retries of its own (a retry would
    outlive the deadline). Running into it is the caller's limit, not a provider outage:
    it raises and is neither remembered nor answered by a backup. None = the adapter's
    own timeout and retries. An adapter that takes `timeout_s` on `chat()` too says so
    with `call_timeout = True` (the chat reader's call is bounded the same way)."""

    name: str
    call_timeout: bool = False

    @abstractmethod
    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> Iterator[ChatEvent]: ...


def require_tool_chat(provider: Any) -> ToolChatProvider:
    if isinstance(provider, ToolChatProvider):
        return provider
    name = getattr(provider, "name", type(provider).__name__)
    raise ToolChatUnsupported(
        f"the '{name}' provider cannot run chat tools: chat needs a provider with tool "
        "use and streaming (SOVA_LLM_PROVIDER=anthropic or bedrock)"
    )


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
