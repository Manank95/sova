"""AWS Bedrock adapter using the model-agnostic Converse API, so Claude, Nova,
DeepSeek, Llama, etc. sit behind the same interface and can be compared before
committing to a direct provider API (Anthropic/OpenAI/...).

Credentials come from the standard AWS chain (AWS_PROFILE / access keys in the
gitignored .env) and must belong to the owner's PERSONAL AWS account.
Embeddings use Titan Text Embeddings v2 at 1024 dims (matches the DB schema).
"""

import functools
import json
import logging
import time
from collections.abc import Iterator
from typing import Any

from sova.providers.base import (
    RUNNABLE_STOP,
    STOP_REFUSAL,
    ChatEvent,
    ChatStreamError,
    Heartbeat,
    LLMProvider,
    LLMResponse,
    StopEvent,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolChatProvider,
    ToolSpec,
    UsageEvent,
)
from sova.providers.llm.model_ids import to_bedrock_model_id
from sova.providers.llm.tool_calls import parse_tool_call

log = logging.getLogger(__name__)

# Bedrock error codes worth retrying. ModelErrorException (HTTP 424, "unexpected error
# during processing... try again") is transient but NOT in botocore's retry list, so a
# single occurrence used to abort a whole embedding batch.
TRANSIENT_ERRORS = frozenset(
    {
        "ModelErrorException",
        "ModelNotReadyException",
        "ModelTimeoutException",
        "ThrottlingException",
        "ServiceUnavailableException",
        "InternalServerException",
    }
)


def _error_code(exc: BaseException) -> str:
    resp = getattr(exc, "response", None) or {}
    return str(resp.get("Error", {}).get("Code") or type(exc).__name__)


_sleep = time.sleep  # patched in tests

# Bedrock refuses a model the ACCOUNT is not entitled to with an AccessDeniedException
# whose message says "<model> is not available for this account" (and points at AWS
# Sales). IAM denials say "is not authorized to perform" instead and are NOT retried
# on another model — they are a configuration bug the operator must see.
ENTITLEMENT_MARKERS = ("not available for this account", "contact aws sales")


def is_entitlement_denial(exc: BaseException) -> bool:
    if _error_code(exc) != "AccessDeniedException":
        return False
    msg = str(getattr(exc, "response", {}).get("Error", {}).get("Message") or exc).lower()
    return any(marker in msg for marker in ENTITLEMENT_MARKERS)


# Converse `cachePoint` blocks are accepted only by models with prompt caching
# (Anthropic Claude, Amazon Nova). Titan/others reject them with a validation error.
CACHE_MODEL_MARKERS = ("anthropic.", "amazon.nova")


def supports_prompt_cache(model_id: str) -> bool:
    mid = (model_id or "").lower()
    return any(marker in mid for marker in CACHE_MODEL_MARKERS)


def with_retry(fn, *, attempts: int = 4, base_delay: float = 1.0, sleep=None):
    """Call fn(); on a transient Bedrock error wait base_delay * 2**n and retry."""
    for n in range(attempts):
        try:
            return fn()
        except Exception as exc:
            code = _error_code(exc)
            if code not in TRANSIENT_ERRORS or n == attempts - 1:
                raise
            delay = base_delay * (2**n)
            log.warning(
                "bedrock %s (attempt %d/%d); retrying in %.1fs", code, n + 1, attempts, delay
            )
            (sleep or _sleep)(delay)
    raise RuntimeError("unreachable")


class BedrockLLM(LLMProvider, ToolChatProvider):
    name = "bedrock"
    call_timeout = True

    def __init__(
        self,
        region: str,
        chat_model: str,
        embed_model: str = "amazon.titan-embed-text-v2:0",
        embedding_dim: int = 1024,
        client: Any = None,
        prompt_cache: bool = True,
        fallback_model: str | None = None,
        fallback_cooldown_s: int = 3600,
        clock=time.monotonic,
    ):
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                region_name=region,
                config=Config(
                    retries={"max_attempts": 5, "mode": "adaptive"},
                    read_timeout=120,
                    connect_timeout=10,
                ),
            )
        self._client = client
        self._region = region
        self._prompt_cache = prompt_cache
        self._chat_model = chat_model
        self._embed_model = embed_model
        self._dim = embedding_dim
        self._fallback_model = fallback_model
        self._fallback_cooldown_s = fallback_cooldown_s
        self._clock = clock
        # model id -> monotonic time of the last entitlement refusal
        self._unavailable_since: dict[str, float] = {}

    def _client_for(self, timeout_s: float | None) -> Any:
        """The client for one call. botocore fixes timeouts and retries when a client is
        built, so a call under a caller's deadline (`ToolChatProvider.stream_chat`) gets
        its own: one attempt, a read timeout of that deadline (about 2 ms to build once
        the first client of the process exists). An injected client (tests) is used as
        it is."""
        if timeout_s is None or not hasattr(self._client, "meta"):
            return self._client
        import boto3
        from botocore.config import Config

        limit = max(1.0, float(timeout_s))
        return boto3.client(
            "bedrock-runtime",
            region_name=self._region,
            config=Config(
                retries={"total_max_attempts": 1, "mode": "standard"},
                read_timeout=limit,
                connect_timeout=min(10.0, limit),
            ),
        )

    def effective_model(self, model: str | None = None) -> str:
        """The model a chat() call would use right now (primary, or the fallback while
        the primary's entitlement refusal is still within the cooldown)."""
        model = model or self._chat_model
        since = self._unavailable_since.get(model)
        if (
            since is not None
            and self._fallback_model
            and self._fallback_model != model
            and self._clock() - since < self._fallback_cooldown_s
        ):
            return self._fallback_model
        return model

    def _converse(
        self, model: str, kwargs: dict[str, Any], timeout_s: float | None = None
    ) -> tuple[str, Any]:
        """Converse with `model`; on an account-entitlement refusal fall back once. With
        a caller's deadline: one attempt on the deadline client, no retry loop."""
        client = self._client_for(timeout_s)
        attempts = 4 if timeout_s is None else 1
        try:
            resp = with_retry(lambda: client.converse(modelId=model, **kwargs), attempts=attempts)
        except Exception as exc:
            fallback = self._fallback_model
            if not (fallback and fallback != model and is_entitlement_denial(exc)):
                raise
            first_time = model not in self._unavailable_since
            self._unavailable_since[model] = self._clock()
            log.log(
                logging.WARNING if first_time else logging.INFO,
                "bedrock model %s is not available for this account; using fallback %s "
                "(re-probing the primary every %ds)",
                model,
                fallback,
                self._fallback_cooldown_s,
            )
            return fallback, with_retry(
                lambda: client.converse(modelId=fallback, **kwargs), attempts=attempts
            )
        if self._unavailable_since.pop(model, None) is not None:
            log.warning("bedrock model %s is available again; fallback no longer used", model)
        return model, resp

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> LLMResponse:
        # `timeout_s`: a caller's deadline for this call (`_client_for`); only the chat
        # reader sets it.
        # A bare first-party id ("claude-haiku-5-5", e.g. an agents.default_model override
        # set while on the Anthropic provider) is put into Bedrock's dialect; anything
        # else passes through unchanged (providers/llm/model_ids.py).
        requested = to_bedrock_model_id(model, like=self._chat_model) if model else self._chat_model
        model = self.effective_model(requested)
        cache_ok = self._prompt_cache and supports_prompt_cache(model)
        system: list[dict[str, Any]] = []
        converse_messages: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            blocks: list[dict[str, Any]] = [{"text": m["content"]}]
            if cache_ok and m.get("cache"):
                blocks.append({"cachePoint": {"type": "default"}})
            if role == "system":
                system.extend(blocks)
            elif role in ("user", "assistant"):
                if converse_messages and converse_messages[-1]["role"] == role:
                    converse_messages[-1]["content"].extend(blocks)  # same turn, more blocks
                else:
                    converse_messages.append({"role": role, "content": blocks})
        kwargs: dict[str, Any] = {"messages": converse_messages}
        if system:
            kwargs["system"] = system
        inference: dict[str, Any] = {}
        if temperature is not None:
            inference["temperature"] = temperature
        if max_tokens is not None:
            inference["maxTokens"] = int(max_tokens)
        if inference:
            kwargs["inferenceConfig"] = inference

        model, resp = self._converse(model, kwargs, timeout_s)
        raw: dict[str, Any] = {"stopReason": resp.get("stopReason")}
        if model != requested:
            raw["fallback_from"] = requested  # cost/audit rows carry the model actually billed
        blocks = resp.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks if "text" in b)
        usage = resp.get("usage", {})
        return LLMResponse(
            text=text,
            model=model,
            tokens_in=usage.get("inputTokens"),
            tokens_out=usage.get("outputTokens"),
            cache_read_tokens=usage.get("cacheReadInputTokens"),
            cache_write_tokens=usage.get("cacheWriteInputTokens"),
            raw=raw,
        )

    # ------------------------------------------------------------ tools, streamed
    def build_tool_request(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """`converse_stream` keyword arguments (without `modelId`) for one call of a tool
        loop; the message shapes are in providers/base.py."""
        cache_ok = self._prompt_cache and supports_prompt_cache(model)
        system: list[dict[str, Any]] = []
        turns: list[dict[str, Any]] = []

        def push(role: str, blocks: list[dict[str, Any]]) -> None:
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
                            "toolResult": {
                                "toolUseId": r["id"],
                                "content": [{"text": r.get("content") or "(no output)"}],
                                "status": "error" if r.get("is_error") else "success",
                            }
                        }
                        for r in m.get("results") or []
                    ],
                )
                continue
            if role == "assistant" and (m.get("native") is not None or m.get("tool_calls")):
                if m.get("provider") == self.name and m.get("native") is not None:
                    push("assistant", list(m["native"]))  # reasoning blocks come back as sent
                    continue
                blocks: list[dict[str, Any]] = [{"text": text}] if text.strip() else []
                blocks += [
                    {
                        "toolUse": {
                            "toolUseId": c["id"],
                            "name": c["name"],
                            "input": c.get("arguments") or {},
                        }
                    }
                    for c in m.get("tool_calls") or []
                ]
                push("assistant", blocks)
                continue
            if not isinstance(text, str) or not text.strip():
                continue
            blocks = [{"text": text}]
            if cache_ok and m.get("cache"):
                blocks.append({"cachePoint": {"type": "default"}})
            if role == "system":
                system.extend(blocks)
            elif role in ("user", "assistant"):
                push(role, blocks)
        kwargs: dict[str, Any] = {"messages": turns}
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["toolConfig"] = {
                "tools": [
                    {
                        "toolSpec": {
                            "name": t.name,
                            "description": t.description,
                            "inputSchema": {"json": t.input_schema},
                        }
                    }
                    for t in tools
                ]
            }
        if max_tokens is not None:
            kwargs["inferenceConfig"] = {"maxTokens": int(max_tokens)}
        return kwargs

    def _converse_stream(
        self, model: str, kwargs: dict[str, Any], timeout_s: float | None = None
    ) -> tuple[str, Any]:
        """Open a ConverseStream with `model`; on an account-entitlement refusal fall
        back once (the same rule and the same memory as `_converse`). With a caller's
        deadline: one attempt on the deadline client, no retry loop."""
        client = self._client_for(timeout_s)
        attempts = 4 if timeout_s is None else 1
        try:
            resp = with_retry(
                lambda: client.converse_stream(modelId=model, **kwargs), attempts=attempts
            )
        except Exception as exc:
            fallback = self._fallback_model
            if not (fallback and fallback != model and is_entitlement_denial(exc)):
                raise
            first_time = model not in self._unavailable_since
            self._unavailable_since[model] = self._clock()
            log.log(
                logging.WARNING if first_time else logging.INFO,
                "bedrock model %s is not available for this account; using fallback %s "
                "(re-probing the primary every %ds)",
                model,
                fallback,
                self._fallback_cooldown_s,
            )
            return fallback, with_retry(
                lambda: client.converse_stream(modelId=fallback, **kwargs), attempts=attempts
            )
        if self._unavailable_since.pop(model, None) is not None:
            log.warning("bedrock model %s is available again; fallback no longer used", model)
        return model, resp

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> Iterator[ChatEvent]:
        """One streamed Converse call with tools (`ToolChatProvider`). The entitlement
        fallback applies when the stream is opened, as in `chat()`; an error event inside
        the stream raises (botocore turns it into the matching exception). Tool-input and
        reasoning deltas and the start of a tool block are handed on as `Heartbeat`s."""
        requested = to_bedrock_model_id(model, like=self._chat_model) if model else self._chat_model
        model = self.effective_model(requested)
        kwargs = self.build_tool_request(messages, tools, model, max_tokens)
        model, resp = self._converse_stream(model, kwargs, timeout_s)

        blocks: dict[int, dict[str, Any]] = {}  # content block index -> what it holds
        stop: str | None = None
        usage: dict[str, Any] = {}
        events = resp.get("stream") or []
        try:
            for event in events:
                if "contentBlockStart" in event:
                    start = event["contentBlockStart"]
                    tool = (start.get("start") or {}).get("toolUse")
                    if tool:
                        blocks[start.get("contentBlockIndex", len(blocks))] = {
                            "kind": "tool",
                            "id": tool.get("toolUseId"),
                            "name": tool.get("name"),
                            "json": "",
                        }
                    yield Heartbeat()
                elif "contentBlockDelta" in event:
                    part = event["contentBlockDelta"]
                    index = part.get("contentBlockIndex", 0)
                    delta = part.get("delta") or {}
                    if "text" in delta:
                        block = blocks.setdefault(index, {"kind": "text", "text": ""})
                        block["text"] += delta["text"]
                        if delta["text"]:
                            yield TextDelta(delta["text"])
                    elif "toolUse" in delta:
                        block = blocks.setdefault(index, {"kind": "tool", "json": ""})
                        block["json"] += delta["toolUse"].get("input") or ""
                        yield Heartbeat()
                    elif "reasoningContent" in delta:
                        block = blocks.setdefault(index, {"kind": "reasoning", "text": ""})
                        reasoning = delta["reasoningContent"]
                        block["text"] += reasoning.get("text") or ""
                        if reasoning.get("signature"):
                            block["signature"] = reasoning["signature"]
                        if reasoning.get("redactedContent") is not None:
                            block["redacted"] = reasoning["redactedContent"]
                        yield Heartbeat()
                elif "messageStop" in event:
                    stop = event["messageStop"].get("stopReason") or stop
                elif "metadata" in event:
                    usage = event["metadata"].get("usage") or {}
        finally:
            # Also when the caller stops reading (a cancelled turn closes this generator):
            # the event stream holds the HTTP connection until it is closed.
            close = getattr(events, "close", None)
            if callable(close):
                close()
        if stop is None:
            raise ChatStreamError("the model's reply ended without a stop reason")

        # Bedrock has no `refusal` stop reason; a blocked reply is the nearest thing.
        reason = STOP_REFUSAL if stop in ("guardrail_intervened", "content_filtered") else stop
        runnable = reason == RUNNABLE_STOP  # never on max_tokens, malformed_*, anything else
        native: list[dict[str, Any]] = []
        calls: list[ToolCall] = []
        text = ""
        for _, block in sorted(blocks.items()):
            if block["kind"] == "text":
                text += block["text"]
                if block["text"].strip():  # a blank text block is refused when sent back
                    native.append({"text": block["text"]})
            elif block["kind"] == "reasoning":
                if "redacted" in block:
                    native.append({"reasoningContent": {"redactedContent": block["redacted"]}})
                elif block.get("signature"):
                    native.append(
                        {
                            "reasoningContent": {
                                "reasoningText": {
                                    "text": block["text"],
                                    "signature": block["signature"],
                                }
                            }
                        }
                    )
            else:
                call = parse_tool_call(block.get("id"), block.get("name"), block.get("json") or "")
                calls.append(call)
                native.append(
                    {
                        "toolUse": {
                            "toolUseId": call.id,
                            "name": call.name,
                            "input": call.arguments or {},
                        }
                    }
                )
        if runnable:
            for call in calls:
                yield ToolCallEvent(call)
        raw_usage: dict[str, Any] = {"stopReason": stop}
        if model != requested:
            raw_usage["fallback_from"] = requested  # the cost row carries the model billed
        yield UsageEvent(
            model=model,
            tokens_in=usage.get("inputTokens") or 0,
            tokens_out=usage.get("outputTokens") or 0,
            cache_read_tokens=usage.get("cacheReadInputTokens") or 0,
            cache_write_tokens=usage.get("cacheWriteInputTokens") or 0,
            provider=self.name,
            raw=raw_usage,
        )
        message: dict[str, Any] = {"role": "assistant", "content": text, "provider": self.name}
        if runnable:
            message["tool_calls"] = [
                {"id": c.id, "name": c.name, "arguments": c.arguments or {}} for c in calls
            ]
            message["native"] = native
        yield StopEvent(reason=reason, message=message, detail=stop if reason != stop else None)

    def _invoke_embed(self, body_json: str) -> Any:
        return self._client.invoke_model(modelId=self._embed_model, body=body_json)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:  # Titan v2 embeds one input per call
            body_json = json.dumps({"inputText": text, "dimensions": self._dim, "normalize": True})
            resp = with_retry(functools.partial(self._invoke_embed, body_json))
            body = json.loads(resp["body"].read())
            vectors.append(body["embedding"])
        return vectors
