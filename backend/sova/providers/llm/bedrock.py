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
from typing import Any

from sova.providers.base import LLMProvider, LLMResponse
from sova.providers.llm.model_ids import to_bedrock_model_id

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


class BedrockLLM(LLMProvider):
    name = "bedrock"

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
        self._prompt_cache = prompt_cache
        self._chat_model = chat_model
        self._embed_model = embed_model
        self._dim = embedding_dim
        self._fallback_model = fallback_model
        self._fallback_cooldown_s = fallback_cooldown_s
        self._clock = clock
        # model id -> monotonic time of the last entitlement refusal
        self._unavailable_since: dict[str, float] = {}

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

    def _converse(self, model: str, kwargs: dict[str, Any]) -> tuple[str, Any]:
        """Converse with `model`; on an account-entitlement refusal fall back once."""
        try:
            resp = with_retry(lambda: self._client.converse(modelId=model, **kwargs))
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
            return fallback, with_retry(lambda: self._client.converse(modelId=fallback, **kwargs))
        if self._unavailable_since.pop(model, None) is not None:
            log.warning("bedrock model %s is available again; fallback no longer used", model)
        return model, resp

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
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

        model, resp = self._converse(model, kwargs)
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
