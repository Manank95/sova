"""Direct Anthropic API adapter (Messages API via the official `anthropic` SDK).

Why it exists: the owner's AWS account is not entitled to Claude Haiku 5.5 on Bedrock
(ledger B33), so Bedrock bills every call on Haiku 4.5; the Anthropic API serves
`claude-haiku-5-5` directly (owner decision 2026-11-21). Bedrock stays in the picture twice:

- EMBEDDINGS. The Anthropic API has no embedding endpoint and `events.embedding` is
  `vector(1024)` filled by Amazon Titan v2, so `embed()` always delegates to the Bedrock
  provider passed in as `embedder` (same region / profile settings as SOVA_LLM_PROVIDER=bedrock).
- BACKUP. When a chat call fails in a way a retry will not fix soon (`classify_outage`),
  the call is answered by the Bedrock chat path (`backup`) with the REQUESTED model in
  Bedrock's dialect, and the failure is remembered PROCESS-WIDE for `backup_cooldown_s`,
  during which every provider instance sends calls straight to Bedrock; after it one call
  probes Anthropic again (the cooldown pattern of BedrockLLM's entitlement fallback). The
  response carries the model Bedrock actually billed and `raw["provider"] == "bedrock"`.
  The last outcome is also written to `<data>/llm-provider-state.json` so `sova doctor`
  can FAIL on a rejected key without a network call (`read_state`).
  A `refusal` stop reason, a 400 and a 404 are NOT outages: they raise.

API shape (checked against the SDK 2.x reference, not older habits):
- Claude Haiku 5.5 runs adaptive thinking by default; depth is `output_config.effort`.
  `thinking.budget_tokens`, `temperature` / `top_p` / `top_k` and an assistant prefill are
  400s, so none is ever sent: the port's `temperature` argument is ignored here.
- Thinking tokens count against `max_tokens` and the newer tokenizer counts ~30 % more
  tokens for the same text, so a caller's cap is sent as cap x `max_tokens_scale` +
  `max_tokens_headroom`; a call without a cap gets `default_max_tokens`.
- `response.content` is a list of typed blocks; only `text` blocks are the answer.
- `stop_reason` is read before the content: `refusal` raises `AnthropicRefusal`,
  `max_tokens` is reported as `raw["stopReason"] == "max_tokens"` (`LLMResponse.truncated`).
- `usage.input_tokens` is the UNCACHED remainder; cache reads / writes are separate
  fields - the same split `LLMResponse` and the cost ledger use.
- The SDK retries connection errors, 408, 409, 429 and >= 500 itself (twice by default);
  nothing here retries on top of that.

The API key is read by the factory from `ANTHROPIC_API_KEY` (exported from the repo-root
.env by `config._export_aws_env`, lessons/0010) and is never logged or put in a repr.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sova.providers.base import (
    RUNNABLE_STOP,
    STOP_REFUSAL,
    ChatEvent,
    ChatStreamError,
    Heartbeat,
    LLMProvider,
    LLMRefusal,
    LLMResponse,
    StopEvent,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolChatProvider,
    ToolChatUnsupported,
    ToolSpec,
    UsageEvent,
)
from sova.providers.llm.model_ids import to_anthropic_model_id, to_bedrock_model_id
from sova.providers.llm.tool_calls import parse_tool_call

log = logging.getLogger(__name__)

API_KEY_ENV = "ANTHROPIC_API_KEY"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
# Models that reject `output_config.effort` (no effort parameter before the 4.6 line,
# Opus 4.5 excepted).
NO_EFFORT_PREFIXES = ("claude-haiku-4-5", "claude-sonnet-4-5", "claude-3")
# Models on the tokenizer of the 4.6 line and earlier; every later model (Haiku 5.5
# included) counts the same text as about 30 % more tokens.
OLD_TOKENIZER_PREFIXES = (
    "claude-haiku-4-5",
    "claude-sonnet-4-5",
    "claude-sonnet-4-6",
    "claude-opus-4-5",
    "claude-opus-4-6",
    "claude-3",
)
MAX_CACHE_BREAKPOINTS = 4  # API limit per request
STATE_FILENAME = "llm-provider-state.json"
# Outage kinds: `auth` / `billing` do not heal by themselves (a revoked key, no credit) -
# `sova doctor` FAILs on them; `no_key` and `transient` are a WARN.
PERSISTENT_KINDS = ("auth", "billing")
# A call under a caller's deadline (`timeout_s`: a chat turn's model call, its reader)
# makes no SDK retries. One overloaded or rate-limited reply is still not an outage: the
# call is tried ONCE more here, after a short wait, when the failure is transient, enough
# of the deadline is left and (for a stream) no text has reached the reader. Only a
# second failure is remembered and answered by the backup.
DEADLINE_RETRY_MIN_LEFT_S = 20.0
DEADLINE_RETRY_WAIT_S = 1.5
DEADLINE_RETRY_AFTER_MAX_S = 5.0

# PROCESS-WIDE outage memory: the worker builds a provider per job step, so "Anthropic is
# down until T" must outlive the instance that found out - otherwise every step waits out
# its own SDK retries before the backup answers. `since` is a reading of the injected clock.
_OUTAGE: dict[str, Any] = {"since": None, "reason": None, "kind": None}
_RECOVERY_CHECKED = {"done": False}  # stale state file cleared once per process


def reset_outage_state() -> None:
    """Forget the process-wide outage (tests; nothing in production calls this)."""
    _OUTAGE.update(since=None, reason=None, kind=None)
    _RECOVERY_CHECKED["done"] = False


def read_state(path: Path | str | None) -> dict[str, Any]:
    """The last recorded Anthropic outcome ({} when none): what `sova doctor` and
    `sova check-llm` show without a network call. Written by the worker and the CLI alike
    (the compose worker's /app/data is ./data on the host)."""
    try:
        data = json.loads(Path(path).read_text()) if path else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(path: Path | None, state: dict[str, Any]) -> None:
    if path is None:
        return
    try:  # best effort: bookkeeping must never fail a model call
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, sort_keys=True))
        tmp.replace(path)
    except OSError as exc:
        log.debug("could not write %s: %s", path, type(exc).__name__)


CACHE_CONTROL = {"type": "ephemeral"}  # 5-minute TTL: a worker pass sends its calls back to back


class AnthropicKeyMissing(RuntimeError):
    """ANTHROPIC_API_KEY is not set (an outage for backup purposes: Bedrock answers)."""


class AnthropicRefusal(LLMRefusal):
    """The model's safety classifiers declined the request (HTTP 200,
    `stop_reason == "refusal"`). Not an outage: never retried on the backup provider.
    Catch the provider-neutral `sova.providers.base.LLMRefusal`."""

    def __init__(
        self,
        model: str,
        category: str | None,
        explanation: str | None = None,
        usage: dict[str, int] | None = None,
    ):
        detail = f": {explanation}" if explanation else ""
        super().__init__(
            f"{model} refused the request (stop_reason=refusal, category={category}){detail}",
            model=model,
            provider="anthropic",
            category=category,
            explanation=explanation,
            usage=usage,
        )


def supports_effort(model_id: str) -> bool:
    return not (model_id or "").startswith(NO_EFFORT_PREFIXES)


def classify_outage(exc: BaseException) -> tuple[str, str] | None:
    """(kind, reason) when `exc` means "Anthropic cannot answer for a while" (-> use the
    backup), None when it is the caller's problem (400 / 404 / 413 / 422) and must surface
    as is. kind: no_key | auth | billing | transient (see PERSISTENT_KINDS)."""
    if isinstance(exc, AnthropicKeyMissing):
        return "no_key", "no API key"
    import anthropic

    if isinstance(exc, anthropic.APITimeoutError):
        return "transient", "request timed out"
    if isinstance(exc, anthropic.APIConnectionError):
        return "transient", "connection failure"
    if isinstance(exc, anthropic.AuthenticationError):
        return "auth", "authentication error (401): the API key is invalid or revoked"
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "auth", "permission error (403)"
    spend = tuple(
        cls
        for name in (
            "EnforcedSpendLimitReachedError",
            "ContractSpendLimitReachedError",
            "LinkedOrganizationSpendLimitReachedError",
        )
        if (cls := getattr(anthropic, name, None)) is not None
    )
    if spend and isinstance(exc, spend):
        return "billing", "spend limit reached (429)"
    if isinstance(exc, anthropic.RateLimitError):
        return "transient", "rate limit (429) after the SDK's retries"
    if isinstance(exc, anthropic.InternalServerError):
        return "transient", f"server error ({exc.status_code}) after the SDK's retries"
    on_hold = getattr(anthropic, "OrganizationOnHoldError", None)
    if on_hold is not None and isinstance(exc, on_hold):
        return "billing", "organization on hold"
    if isinstance(exc, anthropic.APIStatusError) and exc.status_code == 402:
        return "billing", "billing error (402)"
    if isinstance(exc, anthropic.APIStatusError) and exc.status_code == 408:
        return "transient", "request timeout (408)"
    return None


# Error types an SSE `error` event can carry in the middle of a stream that mean "not
# now", not "your request is wrong". The SDK raises them as a plain APIStatusError.
STREAM_TRANSIENT_TYPES = ("overloaded_error", "api_error", "rate_limit_error", "timeout_error")


def classify_stream_outage(exc: BaseException) -> tuple[str, str] | None:
    """`classify_outage` plus what only a stream can do: fail after the response
    started. An `overloaded_error` (or similar) event and a connection that drops or
    stalls while the body is read are outages; `chat()` does not use this."""
    found = classify_outage(exc)
    if found is not None:
        return found
    import anthropic
    import httpx2

    if isinstance(exc, anthropic.APIStatusError):
        body = exc.body if isinstance(exc.body, dict) else {}
        error = body.get("error") if isinstance(body.get("error"), dict) else body
        kind = str((error or {}).get("type") or "")
        if kind in STREAM_TRANSIENT_TYPES:
            return "transient", f"{kind} while the reply was streaming"
    if isinstance(exc, httpx2.TransportError | httpx2.StreamError):
        return "transient", f"the stream was interrupted ({type(exc).__name__})"
    return None


def outage_reason(exc: BaseException) -> str | None:
    found = classify_outage(exc)
    return found[1] if found else None


class AnthropicLLM(LLMProvider, ToolChatProvider):
    name = "anthropic"
    call_timeout = True

    def __init__(
        self,
        chat_model: str,
        *,
        api_key: str | None = None,
        client: Any = None,
        effort: str | None = "low",
        default_max_tokens: int = 8192,
        max_tokens_headroom: int = 1024,
        max_tokens_scale: float = 1.3,
        timeout_s: float = 120.0,
        max_retries: int = 2,
        prompt_cache: bool = True,
        embedder: LLMProvider | None = None,
        backup: LLMProvider | None = None,
        backup_model: str | None = None,
        backup_cooldown_s: int = 600,
        state_path: Path | str | None = None,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        effort = (effort or "").strip().lower() or None
        if effort is not None and effort not in EFFORT_LEVELS:
            raise ValueError(
                f"SOVA_ANTHROPIC_EFFORT={effort!r} is not one of {', '.join(EFFORT_LEVELS)} "
                "(blank = the model's default)"
            )
        self._chat_model = to_anthropic_model_id(chat_model)
        self._api_key = api_key or None
        self._client = client
        self._effort = effort
        self._default_max_tokens = int(default_max_tokens)
        self._headroom = max(0, int(max_tokens_headroom))
        self._scale = max(1.0, float(max_tokens_scale))
        self._timeout_s = float(timeout_s)
        self._max_retries = int(max_retries)
        self._prompt_cache = prompt_cache
        self._embedder = embedder
        self._backup = backup
        self._backup_model = backup_model
        self._backup_cooldown_s = backup_cooldown_s
        self._state_path = Path(state_path) if state_path else None
        self._clock = clock
        self._sleep = sleep

    def __repr__(self) -> str:  # never the key
        return (
            f"AnthropicLLM(model={self._chat_model!r}, effort={self._effort!r}, "
            f"api_key={'set' if self._api_key or self._client is not None else 'missing'}, "
            f"backup={'on' if self._backup is not None else 'off'})"
        )

    # ------------------------------------------------------------------ request
    def _get_client(self) -> Any:
        if self._client is None:
            if not self._api_key:
                raise AnthropicKeyMissing(
                    f"{API_KEY_ENV} is not set: add `{API_KEY_ENV}=...` to the repo-root .env "
                    "(platform.claude.com > API keys)"
                )
            import anthropic

            self._client = anthropic.Anthropic(
                api_key=self._api_key, timeout=self._timeout_s, max_retries=self._max_retries
            )
        return self._client

    def _client_for(self, timeout_s: float | None) -> Any:
        """The client for one call. With a caller's deadline: that timeout and a single
        attempt (`ToolChatProvider.stream_chat`)."""
        client = self._get_client()
        if timeout_s is None:
            return client
        return client.with_options(timeout=max(0.05, float(timeout_s)), max_retries=0)

    @staticmethod
    def _retry_wait(exc: BaseException, kind: str, left: float | None) -> float | None:
        """Seconds to wait before the one retry of a call under a caller's deadline, or
        None when it must not be retried: no deadline was given (the SDK retried), the
        failure will not heal in a second (key, billing), or too little time is left.
        The server's `Retry-After` is honoured up to DEADLINE_RETRY_AFTER_MAX_S."""
        if left is None or kind != "transient" or left <= DEADLINE_RETRY_MIN_LEFT_S:
            return None
        wait = DEADLINE_RETRY_WAIT_S
        headers = getattr(getattr(exc, "response", None), "headers", None)
        try:
            asked = float(headers.get("retry-after")) if headers is not None else None
        except (TypeError, ValueError):
            asked = None
        if asked is not None and asked >= 0:
            wait = min(asked, DEADLINE_RETRY_AFTER_MAX_S)
        return wait

    @staticmethod
    def _callers_deadline(exc: BaseException, timeout_s: float | None) -> bool:
        """A timeout under a caller's deadline is the caller's limit, not an outage."""
        if timeout_s is None:
            return False
        import anthropic
        import httpx2

        return isinstance(exc, anthropic.APITimeoutError | httpx2.TimeoutException)

    def build_request(
        self, messages: list[dict[str, Any]], model: str, max_tokens: int | None = None
    ) -> dict[str, Any]:
        """`messages.create` keyword arguments for the port's message list: system
        messages become `system` text blocks, consecutive same-role messages one turn with
        several blocks, `"cache": True` a `cache_control` breakpoint on that block."""
        system: list[dict[str, Any]] = []
        turns: list[dict[str, Any]] = []
        for m in messages:
            role, text = m.get("role"), m.get("content") or ""
            if not text.strip():
                continue  # the API rejects empty text blocks (e.g. a thinking-only reply)
            block: dict[str, Any] = {"type": "text", "text": text}
            if self._prompt_cache and m.get("cache"):
                block["cache_control"] = dict(CACHE_CONTROL)
            if role == "system":
                system.append(block)
            elif role in ("user", "assistant"):
                if turns and turns[-1]["role"] == role:
                    turns[-1]["content"].append(block)
                else:
                    turns.append({"role": role, "content": [block]})
        # The API allows 4 breakpoints per request; in prefix order (system, then messages)
        # keep the last 4 - a later breakpoint still covers everything before it.
        marked = [b for b in system if "cache_control" in b]
        marked += [b for t in turns for b in t["content"] if "cache_control" in b]
        for block in marked[:-MAX_CACHE_BREAKPOINTS]:
            del block["cache_control"]
        return self._request(model, max_tokens, system, turns)

    def _wire_cap(self, model: str, max_tokens: int | None) -> int:
        if max_tokens is None:
            return self._default_max_tokens
        # A caller's cap was tuned in Haiku 4.5 tokens for the ANSWER alone. On the
        # wire it is scaled for the newer tokenizer (~30 % more tokens for the same
        # text) and gets headroom for thinking, which shares max_tokens.
        scale = 1.0 if model.startswith(OLD_TOKENIZER_PREFIXES) else self._scale
        return int(int(max_tokens) * scale + 0.999) + self._headroom

    def _request(
        self, model: str, max_tokens: int | None, system: list[dict], turns: list[dict]
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": self._wire_cap(model, max_tokens),
            "messages": turns,
        }
        if system:
            request["system"] = system
        if self._effort and supports_effort(model):
            request["output_config"] = {"effort": self._effort}
        return request

    def build_tool_request(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """`messages.stream` keyword arguments for one call of a tool loop (the message
        shapes are in providers/base.py). Render order on the wire is tools, system,
        messages, so a `cache` flag on a system block caches the tool definitions with
        it. The tool list and its order must not change between calls of a conversation,
        or the cached prefix is lost.

        `eager_input_streaming` is deliberately not set: the tool inputs here are a few
        short fields, and with the default buffering the API validates each input
        against the schema before it arrives. The caller still validates."""
        system: list[dict[str, Any]] = []
        turns: list[dict[str, Any]] = []

        def push(role: str, blocks: list[Any]) -> None:
            if not blocks:
                return
            if turns and turns[-1]["role"] == role:
                turns[-1]["content"].extend(blocks)
            else:
                turns.append({"role": role, "content": list(blocks)})

        for m in messages:
            role, text = m.get("role"), m.get("content") or ""
            if role == "tool":
                push(
                    "user",
                    [
                        {
                            "type": "tool_result",
                            "tool_use_id": r["id"],
                            "content": r.get("content") or "(no output)",
                            **({"is_error": True} if r.get("is_error") else {}),
                        }
                        for r in m.get("results") or []
                    ],
                )
                continue
            if role == "assistant" and (m.get("native") is not None or m.get("tool_calls")):
                if m.get("provider") == self.name and m.get("native") is not None:
                    # As the API returned it: thinking blocks must come back unchanged.
                    push("assistant", list(m["native"]))
                    continue
                blocks: list[Any] = [{"type": "text", "text": text}] if text.strip() else []
                blocks += [
                    {
                        "type": "tool_use",
                        "id": c["id"],
                        "name": c["name"],
                        "input": c.get("arguments") or {},
                    }
                    for c in m.get("tool_calls") or []
                ]
                push("assistant", blocks)
                continue
            if not isinstance(text, str) or not text.strip():
                continue
            block: dict[str, Any] = {"type": "text", "text": text}
            if self._prompt_cache and m.get("cache"):
                block["cache_control"] = dict(CACHE_CONTROL)
            if role == "system":
                system.append(block)
            elif role in ("user", "assistant"):
                push(role, [block])
        marked = [b for b in system if "cache_control" in b]
        marked += [
            b for t in turns for b in t["content"] if isinstance(b, dict) and "cache_control" in b
        ]
        for extra in marked[:-MAX_CACHE_BREAKPOINTS]:
            del extra["cache_control"]
        request = self._request(model, max_tokens, system, turns)
        if tools:
            request["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in tools
            ]
        return request

    # --------------------------------------------------------------------- chat
    def backup_active(self) -> bool:
        """True while a remembered Anthropic outage is inside the cooldown (calls go to
        the backup without probing Anthropic)."""
        since = _OUTAGE["since"]
        return (
            self._backup is not None
            and since is not None
            and self._clock() - since < self._backup_cooldown_s
        )

    def _record_outage(self, exc: BaseException, kind: str, reason: str) -> None:
        first_time = _OUTAGE["since"] is None
        _OUTAGE.update(since=self._clock(), reason=reason, kind=kind)
        backup = self._backup.name if self._backup is not None else None
        _write_state(
            self._state_path,
            {
                "provider": self.name,
                "status": "down",
                "kind": kind,
                "reason": reason,
                "error": type(exc).__name__,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "backup": backup,
            },
        )
        if kind in PERSISTENT_KINDS:
            # Not self-healing, and the backup bills at Bedrock rates: say so every time.
            log.error(
                "anthropic REJECTED the request (%s: %s); %s. `sova doctor` FAILs until an "
                "Anthropic call succeeds - fix the key / billing, then `sova check-llm`",
                type(exc).__name__,
                reason,
                f"chat is being answered by the {backup} backup at its (higher) rates"
                if backup
                else "no backup is configured, chat calls fail",
            )
        elif backup:
            log.log(
                logging.WARNING if first_time else logging.INFO,
                "anthropic unavailable (%s: %s); this call and the next %ds of calls in this "
                "process use the %s backup, then anthropic is probed again",
                type(exc).__name__,
                reason,
                self._backup_cooldown_s,
                backup,
            )

    def _record_success(self) -> None:
        was_down = _OUTAGE["since"] is not None
        if was_down:
            log.warning("anthropic is answering again; the backup is no longer used")
            _OUTAGE.update(since=None, reason=None, kind=None)
        elif _RECOVERY_CHECKED["done"]:
            return
        _RECOVERY_CHECKED["done"] = True
        # Clear a `down` left behind by this or another process (worker vs CLI).
        if was_down or read_state(self._state_path).get("status") == "down":
            _write_state(
                self._state_path,
                {
                    "provider": self.name,
                    "status": "ok",
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                },
            )

    def _chat_backup(
        self,
        messages: list[dict[str, Any]],
        model: str,
        max_tokens: int | None,
        reason: str,
        kind: str = "transient",
        timeout_s: float | None = None,
    ) -> LLMResponse:
        assert self._backup is not None
        kwargs: dict[str, Any] = {"model": to_bedrock_model_id(model, like=self._backup_model)}
        if max_tokens is not None:
            kwargs["max_tokens"] = int(max_tokens)
        if timeout_s is not None and getattr(self._backup, "call_timeout", False):
            kwargs["timeout_s"] = timeout_s
        resp = self._backup.chat(messages, **kwargs)
        resp.raw.update(
            provider=self._backup.name,
            backup_for=self.name,
            backup_requested=model,
            backup_reason=reason,
            backup_kind=kind,
        )
        return resp

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> LLMResponse:
        # `temperature` is deliberately dropped: sampling parameters are a 400 on the
        # current models (and on every model with the API version this SDK sends).
        # `timeout_s`: a caller's deadline for this call (one attempt, see
        # `ToolChatProvider.stream_chat`); no caller but the chat reader sets it.
        target = to_anthropic_model_id(model) if model else self._chat_model
        opened = self._clock()

        def left() -> float | None:
            if timeout_s is None:
                return None
            return max(0.05, float(timeout_s) - (self._clock() - opened))

        if self.backup_active():
            return self._chat_backup(
                messages,
                target,
                max_tokens,
                _OUTAGE["reason"] or "outage",
                _OUTAGE["kind"] or "transient",
                timeout_s,
            )
        request = self.build_request(messages, target, max_tokens)
        for attempt in (1, 2):
            try:
                resp = self._client_for(left()).messages.create(**request)
                break
            except Exception as exc:
                found = None if self._callers_deadline(exc, timeout_s) else classify_outage(exc)
                if found is None:
                    raise
                kind, reason = found
                wait = self._retry_wait(exc, kind, left()) if attempt == 1 else None
                if wait is not None:  # once more on Anthropic before calling it an outage
                    log.info("anthropic %s; one retry in %.1fs", reason, wait)
                    self._sleep(wait)
                    continue
                self._record_outage(exc, kind, reason)
                if self._backup is None:
                    raise
                return self._chat_backup(messages, target, max_tokens, reason, kind, left())
        self._record_success()

        billed = getattr(resp, "model", None) or target
        stop_reason = getattr(resp, "stop_reason", None)
        usage = getattr(resp, "usage", None)
        if stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise AnthropicRefusal(
                billed,
                getattr(details, "category", None),
                getattr(details, "explanation", None),
                usage={
                    "input": getattr(usage, "input_tokens", None) or 0,
                    "output": getattr(usage, "output_tokens", None) or 0,
                    "cache_read": getattr(usage, "cache_read_input_tokens", None) or 0,
                    "cache_write": getattr(usage, "cache_creation_input_tokens", None) or 0,
                },
            )
        text = "".join(
            getattr(block, "text", "") or ""
            for block in (getattr(resp, "content", None) or [])
            if getattr(block, "type", None) == "text"
        )
        return LLMResponse(
            text=text,
            model=billed,
            tokens_in=getattr(usage, "input_tokens", None),
            tokens_out=getattr(usage, "output_tokens", None),
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", None),
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None),
            raw={"stopReason": stop_reason, "provider": self.name},
        )

    # ------------------------------------------------------------ tools, streamed
    def _stream_backup(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        max_tokens: int | None,
        reason: str,
        kind: str = "transient",
        timeout_s: float | None = None,
    ) -> Iterator[ChatEvent]:
        if not isinstance(self._backup, ToolChatProvider):
            raise ToolChatUnsupported(
                f"anthropic is unavailable ({reason}) and the backup provider cannot run chat tools"
            )
        deadline = (  # only to a backup that takes one (`ToolChatProvider.call_timeout`)
            {"timeout_s": timeout_s}
            if timeout_s is not None and getattr(self._backup, "call_timeout", False)
            else {}
        )
        for event in self._backup.stream_chat(
            messages,
            tools,
            model=to_bedrock_model_id(model, like=self._backup_model),
            max_tokens=max_tokens,
            **deadline,
        ):
            if isinstance(event, UsageEvent):
                event.raw.update(
                    provider=self._backup.name,
                    backup_for=self.name,
                    backup_requested=model,
                    backup_reason=reason,
                    backup_kind=kind,
                )
            yield event

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> Iterator[ChatEvent]:
        """One streamed model call with tools (`ToolChatProvider`).

        The raw event stream is read here, not the SDK's accumulated snapshot: the
        snapshot parses a tool input permissively (`{"limit": 3, "query": "abc` becomes
        `{"limit": 3}`), and a tool must never run on input the model did not finish.
        Each tool input is the concatenated `input_json_delta` text, parsed strictly; and
        tool calls are handed on ONLY when the reply stopped with `tool_use`.

        Outages follow `chat()`: a failure a retry will not fix soon is remembered and
        answered by the Bedrock backup, here including a stream that breaks part-way (an
        `overloaded_error` event, a dropped connection) - but only while no text of this
        call has reached the reader. After that the error is raised and the caller ends
        the turn.

        Thinking and tool-input deltas, and the start of every content block, are handed
        on as `Heartbeat`s: a reply that is all thinking and tool use would otherwise be
        one event at its start and silence until its end. With `timeout_s` the request
        is one attempt under that timeout; the backup, when it answers, is given what is
        left of it; a timeout is raised as it is (the caller's limit, not an outage)."""
        target = to_anthropic_model_id(model) if model else self._chat_model
        opened = self._clock()

        def left() -> float | None:
            if timeout_s is None:
                return None
            return max(0.05, float(timeout_s) - (self._clock() - opened))

        if self.backup_active():
            yield from self._stream_backup(
                messages,
                tools,
                target,
                max_tokens,
                _OUTAGE["reason"] or "outage",
                _OUTAGE["kind"] or "transient",
                timeout_s,
            )
            return
        request = self.build_tool_request(messages, tools, target, max_tokens)
        sent = False  # text has reached the reader: too late to start over elsewhere
        finished = False
        kind = reason = ""
        blocks: dict[int, dict[str, Any]] = {}
        billed, stop, stop_details = target, None, None
        usage: dict[str, int] = {}
        for attempt in (1, 2):
            # Nothing of a failed first attempt is kept: no text of it was handed on.
            blocks, usage = {}, {}
            billed, stop, stop_details = target, None, None
            try:
                with self._client_for(left()).messages.create(stream=True, **request) as stream:
                    for event in stream:
                        etype = getattr(event, "type", None)
                        if etype == "message_start":
                            message = getattr(event, "message", None)
                            billed = getattr(message, "model", None) or billed
                            early = getattr(message, "usage", None)
                            if early is not None:
                                self._merge_usage(usage, early)
                                yield self._usage_event(usage, billed, partial=True)
                        elif etype == "content_block_start":
                            block = event.content_block
                            entry: dict[str, Any] = {"type": getattr(block, "type", None)}
                            if entry["type"] == "tool_use":
                                entry |= {"id": block.id, "name": block.name, "json": ""}
                            elif entry["type"] == "text":
                                entry["text"] = getattr(block, "text", "") or ""
                            elif entry["type"] == "thinking":
                                entry |= {
                                    "thinking": getattr(block, "thinking", "") or "",
                                    "signature": getattr(block, "signature", "") or "",
                                }
                            else:  # redacted thinking and anything newer: kept as received
                                entry["raw"] = (
                                    block.to_dict() if hasattr(block, "to_dict") else block
                                )
                            blocks[event.index] = entry
                            yield Heartbeat()
                        elif etype == "content_block_delta":
                            entry = blocks.setdefault(event.index, {"type": "text", "text": ""})
                            delta = event.delta
                            dtype = getattr(delta, "type", None)
                            if dtype == "text_delta":
                                entry["text"] = entry.get("text", "") + delta.text
                                if delta.text:
                                    sent = True
                                    yield TextDelta(delta.text)
                            elif dtype == "input_json_delta":
                                entry["json"] = entry.get("json", "") + (delta.partial_json or "")
                            elif dtype == "thinking_delta":
                                entry["thinking"] = entry.get("thinking", "") + (
                                    delta.thinking or ""
                                )
                            elif dtype == "signature_delta":
                                entry["signature"] = delta.signature
                            if dtype != "text_delta":
                                yield Heartbeat()
                        elif etype == "message_delta":
                            stop = getattr(event.delta, "stop_reason", None) or stop
                            stop_details = (
                                getattr(event.delta, "stop_details", None) or stop_details
                            )
                            self._merge_usage(usage, getattr(event, "usage", None))
                    finished = True
            except Exception as exc:
                found = (
                    None if self._callers_deadline(exc, timeout_s) else classify_stream_outage(exc)
                )
                if found is None:
                    raise
                kind, reason = found
                wait = self._retry_wait(exc, kind, left()) if attempt == 1 and not sent else None
                if wait is not None:  # once more on Anthropic before calling it an outage
                    log.info("anthropic %s; one retry in %.1fs", reason, wait)
                    self._sleep(wait)
                    continue
                self._record_outage(exc, kind, reason)
                if self._backup is None or sent:
                    raise
            break
        if not finished:  # an outage before any text was sent: the backup answers
            yield from self._stream_backup(
                messages, tools, target, max_tokens, reason, kind, left()
            )
            return
        self._record_success()
        if stop is None:
            raise ChatStreamError("the model's reply ended without a stop reason")

        runnable = stop == RUNNABLE_STOP
        text = ""
        native: list[dict[str, Any]] = []
        calls: list[ToolCall] = []
        for _, entry in sorted(blocks.items()):
            if entry["type"] == "text":
                text += entry["text"]
                if entry["text"].strip():  # the API refuses an empty text block
                    native.append({"type": "text", "text": entry["text"]})
            elif entry["type"] == "thinking":
                native.append(
                    {
                        "type": "thinking",
                        "thinking": entry["thinking"],
                        "signature": entry["signature"],
                    }
                )
            elif entry["type"] == "tool_use":
                call = parse_tool_call(entry["id"], entry["name"], entry.get("json") or "")
                calls.append(call)
                native.append(
                    {
                        "type": "tool_use",
                        "id": call.id,
                        "name": call.name,
                        "input": call.arguments or {},
                    }
                )
            elif entry.get("raw") is not None:
                native.append(entry["raw"])
        if runnable:
            for call in calls:
                yield ToolCallEvent(call)
        yield self._usage_event(usage, billed)
        detail = None
        if stop == STOP_REFUSAL:
            detail = getattr(stop_details, "explanation", None) or getattr(
                stop_details, "category", None
            )
        message: dict[str, Any] = {"role": "assistant", "content": text, "provider": self.name}
        if runnable:
            message["tool_calls"] = [
                {"id": c.id, "name": c.name, "arguments": c.arguments or {}} for c in calls
            ]
            message["native"] = native
        yield StopEvent(reason=stop, message=message, detail=detail)

    @staticmethod
    def _merge_usage(into: dict[str, int], usage: Any) -> None:
        """`message_start` carries the input side, `message_delta` the output count (and
        on some replies the input side again): a later non-null value replaces."""
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ):
            value = getattr(usage, key, None)
            if value is not None:
                into[key] = int(value)

    def _usage_event(self, usage: dict[str, int], model: str, partial: bool = False) -> UsageEvent:
        return UsageEvent(
            model=model,
            tokens_in=usage.get("input_tokens") or 0,
            tokens_out=usage.get("output_tokens") or 0,
            cache_read_tokens=usage.get("cache_read_input_tokens") or 0,
            cache_write_tokens=usage.get("cache_creation_input_tokens") or 0,
            provider=self.name,
            partial=partial,
        )

    # ---------------------------------------------------------------- embeddings
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Always Bedrock Titan: the Anthropic API has no embedding endpoint."""
        if self._embedder is None:
            raise RuntimeError(
                "the Anthropic API has no embedding endpoint and no Bedrock embedder is "
                "configured (SOVA_BEDROCK_EMBED_MODEL_ID / SOVA_AWS_REGION)"
            )
        return self._embedder.embed(texts)
