from finclaude.config import Settings
from finclaude.providers.base import LLMProvider
from finclaude.providers.llm.echo import EchoLLM
from finclaude.providers.llm.ollama import OllamaLLM


def get_llm_provider(settings: Settings) -> LLMProvider:
    match settings.llm_provider:
        case "ollama":
            return OllamaLLM(
                host=settings.ollama_host,
                chat_model=settings.ollama_chat_model,
                embed_model=settings.ollama_embed_model,
            )
        case "echo":
            return EchoLLM(embedding_dim=settings.embedding_dim)
        case other:  # 'bedrock' and 'anthropic' are planned adapters (ADR-0001)
            raise ValueError(f"Unknown LLM provider: {other!r}")
