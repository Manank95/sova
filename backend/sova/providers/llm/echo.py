import hashlib

from sova.providers.base import LLMProvider, LLMResponse


class EchoLLM(LLMProvider):
    """Deterministic fake for tests and model-free development. Echoes the last
    user message; embeds via seeded hashing so vectors are stable across runs."""

    name = "echo"

    def __init__(self, embedding_dim: int = 1024):
        self._dim = embedding_dim

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,  # no generation here: accepted and ignored
    ) -> LLMResponse:
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        return LLMResponse(text=f"ECHO: {last_user}", model="echo")

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec: list[float] = []
            counter = 0
            while len(vec) < self._dim:
                digest = hashlib.sha256(f"{text}:{counter}".encode()).digest()
                vec.extend(b / 255.0 for b in digest)
                counter += 1
            vectors.append(vec[: self._dim])
        return vectors
