"""AWS Bedrock adapter using the model-agnostic Converse API, so Claude, Nova,
DeepSeek, Llama, etc. sit behind the same interface and can be compared before
committing to a direct provider API (Anthropic/OpenAI/...).

Credentials come from the standard AWS chain (AWS_PROFILE / access keys in the
gitignored .env) and must belong to the owner's PERSONAL AWS account.
Embeddings use Titan Text Embeddings v2 at 1024 dims (matches the DB schema).
"""

import json
from typing import Any

from sova.providers.base import LLMProvider, LLMResponse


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

            client = boto3.client("bedrock-runtime", region_name=region)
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
        system = [
            {"text": m["content"]} for m in messages if m.get("role") == "system"
        ]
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

        resp = self._client.converse(**kwargs)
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

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:  # Titan v2 embeds one input per call
            resp = self._client.invoke_model(
                modelId=self._embed_model,
                body=json.dumps(
                    {"inputText": text, "dimensions": self._dim, "normalize": True}
                ),
            )
            body = json.loads(resp["body"].read())
            vectors.append(body["embedding"])
        return vectors
