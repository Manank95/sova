from sova.config import Settings
from sova.providers.base import LLMProvider
from sova.providers.llm.bedrock import BedrockLLM
from sova.providers.llm.echo import EchoLLM
from sova.providers.llm.ollama import OllamaLLM


def get_llm_provider(settings: Settings) -> LLMProvider:
    match settings.llm_provider:
        case "bedrock":
            return BedrockLLM(
                region=settings.aws_region,
                chat_model=settings.bedrock_model_id,
                embed_model=settings.bedrock_embed_model_id,
                embedding_dim=settings.embedding_dim,
                prompt_cache=settings.bedrock_prompt_cache,
                fallback_model=settings.bedrock_fallback_model_id or None,
                fallback_cooldown_s=settings.bedrock_fallback_cooldown_s,
            )
        case "ollama":
            return OllamaLLM(
                host=settings.ollama_host,
                chat_model=settings.ollama_chat_model,
                embed_model=settings.ollama_embed_model,
            )
        case "echo":
            return EchoLLM(embedding_dim=settings.embedding_dim)
        case other:  # direct Anthropic/OpenAI/... adapters are planned (ADR-0001)
            raise ValueError(f"Unknown LLM provider: {other!r}")
