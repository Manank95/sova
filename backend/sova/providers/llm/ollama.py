import httpx

from sova.providers.base import LLMProvider, LLMResponse


class OllamaLLM(LLMProvider):
    """Local models via the Ollama HTTP API (run Ollama in Docker on hosts with
    old glibc — see lessons/0001)."""

    name = "ollama"

    def __init__(
        self,
        host: str,
        chat_model: str,
        embed_model: str,
        timeout_s: float = 300.0,
    ):
        self._host = host.rstrip("/")
        self._chat_model = chat_model
        self._embed_model = embed_model
        self._client = httpx.Client(base_url=self._host, timeout=timeout_s)

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        model = model or self._chat_model
        payload: dict = {"model": model, "messages": messages, "stream": False}
        options: dict = {}
        if temperature is not None:
            options["temperature"] = temperature
        if max_tokens is not None:
            options["num_predict"] = int(max_tokens)
        if options:
            payload["options"] = options
        resp = self._client.post("/api/chat", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return LLMResponse(
            text=data.get("message", {}).get("content", ""),
            model=model,
            tokens_in=data.get("prompt_eval_count"),
            tokens_out=data.get("eval_count"),
            raw=data,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self._client.post("/api/embed", json={"model": self._embed_model, "input": texts})
        resp.raise_for_status()
        return resp.json()["embeddings"]
