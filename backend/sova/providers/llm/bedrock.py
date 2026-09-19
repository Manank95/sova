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
        self._chat_model = chat_model
        self._embed_model = embed_model
        self._dim = embedding_dim

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        model = model or self._chat_model
        system = [{"text": m["content"]} for m in messages if m.get("role") == "system"]
        converse_messages = [
            {"role": m["role"], "content": [{"text": m["content"]}]}
            for m in messages
            if m.get("role") in ("user", "assistant")
        ]
        kwargs: dict[str, Any] = {"modelId": model, "messages": converse_messages}
        if system:
            kwargs["system"] = system
        if temperature is not None:
            kwargs["inferenceConfig"] = {"temperature": temperature}

        resp = with_retry(lambda: self._client.converse(**kwargs))
        blocks = resp.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks if "text" in b)
        usage = resp.get("usage", {})
        return LLMResponse(
            text=text,
            model=model,
            tokens_in=usage.get("inputTokens"),
            tokens_out=usage.get("outputTokens"),
            raw={"stopReason": resp.get("stopReason")},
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
