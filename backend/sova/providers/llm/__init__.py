import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sova.config import REPO_ROOT, Settings
from sova.providers.base import LLMProvider
from sova.providers.llm.anthropic_api import (
    API_KEY_ENV,
    PERSISTENT_KINDS,
    STATE_FILENAME,
    AnthropicLLM,
    read_state,
)
from sova.providers.llm.bedrock import BedrockLLM
from sova.providers.llm.echo import EchoLLM
from sova.providers.llm.ollama import OllamaLLM


def _bedrock(settings: Settings) -> BedrockLLM:
    return BedrockLLM(
        region=settings.aws_region,
        chat_model=settings.bedrock_model_id,
        embed_model=settings.bedrock_embed_model_id,
        embedding_dim=settings.embedding_dim,
        prompt_cache=settings.bedrock_prompt_cache,
        fallback_model=settings.bedrock_fallback_model_id or None,
        fallback_cooldown_s=settings.bedrock_fallback_cooldown_s,
    )


def provider_state_path(settings: Settings) -> Path:
    """Where the Anthropic provider records its last outcome: SOVA_DATA_DIR, else
    <repo>/data (the same directory as the worker heartbeat; /app/data in the compose
    worker is ./data on the host, so the host `sova doctor` reads what the worker wrote)."""
    return (Path(settings.data_dir) if settings.data_dir else REPO_ROOT / "data") / STATE_FILENAME


def anthropic_state(settings: Settings) -> dict[str, Any]:
    """The last recorded Anthropic outcome plus `persistent` (True when it is a rejected
    key / permission / billing failure, which does not heal by itself). {} when nothing
    was ever recorded. No network."""
    state = read_state(provider_state_path(settings))
    if state:
        state["persistent"] = (
            state.get("status") == "down" and state.get("kind") in PERSISTENT_KINDS
        )
    return state


def bedrock_backup_enabled(settings: Settings) -> bool:
    """The Bedrock chat path backs up the Anthropic provider: the switch is on and Bedrock
    is configured (a chat model id and a region)."""
    return bool(
        settings.anthropic_backup_bedrock and settings.bedrock_model_id and settings.aws_region
    )


def get_llm_provider(settings: Settings) -> LLMProvider:
    match settings.llm_provider:
        case "bedrock":
            return _bedrock(settings)
        case "anthropic":
            # Chat on the Anthropic API; embeddings ALWAYS on Bedrock Titan (the Anthropic
            # API has none and the vector columns are Titan's 1024 dims); the same Bedrock
            # provider is the chat backup when enabled.
            bedrock = _bedrock(settings)
            return AnthropicLLM(
                chat_model=settings.anthropic_model_id,
                api_key=os.environ.get(API_KEY_ENV) or None,
                effort=settings.anthropic_effort,
                default_max_tokens=settings.anthropic_max_tokens,
                max_tokens_headroom=settings.anthropic_max_tokens_headroom,
                max_tokens_scale=settings.anthropic_max_tokens_scale,
                state_path=provider_state_path(settings),
                timeout_s=settings.anthropic_timeout_s,
                prompt_cache=settings.anthropic_prompt_cache,
                embedder=bedrock,
                backup=bedrock if bedrock_backup_enabled(settings) else None,
                backup_model=settings.bedrock_model_id,
                backup_cooldown_s=settings.anthropic_backup_cooldown_s,
            )
        case "ollama":
            return OllamaLLM(
                host=settings.ollama_host,
                chat_model=settings.ollama_chat_model,
                embed_model=settings.ollama_embed_model,
            )
        case "echo":
            return EchoLLM(embedding_dim=settings.embedding_dim)
        case other:  # further direct adapters (OpenAI, ...) are planned (ADR-0001)
            raise ValueError(f"Unknown LLM provider: {other!r}")


def describe_llm(settings: Settings, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """What `sova check-llm` and `sova doctor` print before any call is made: who serves
    chat, who serves embeddings, whether the API key is present (the NAME only, never the
    value) and the backup state. No network, no provider construction."""
    env = os.environ if environ is None else environ
    provider = settings.llm_provider
    info: dict[str, Any] = {
        "provider": provider,
        "chat": provider,
        "embed": provider,
        "key_env": None,
        "key_present": None,
        "backup": None,
        "state": None,
    }
    if provider == "bedrock":
        info["chat"] = f"bedrock {settings.bedrock_model_id} ({settings.aws_region})"
        info["embed"] = f"bedrock {settings.bedrock_embed_model_id} ({settings.aws_region})"
        fallback = settings.bedrock_fallback_model_id
        if fallback and fallback != settings.bedrock_model_id:
            info["backup"] = f"model fallback {fallback} on an account-entitlement refusal"
    elif provider == "anthropic":
        effort = settings.anthropic_effort or "model default"
        info["chat"] = f"anthropic {settings.anthropic_model_id} (effort {effort})"
        info["embed"] = (
            f"bedrock {settings.bedrock_embed_model_id} ({settings.aws_region}) - the "
            "Anthropic API has no embedding endpoint"
        )
        info["key_env"] = API_KEY_ENV
        info["key_present"] = bool((env.get(API_KEY_ENV) or "").strip())
        state = anthropic_state(settings)
        if state.get("status") == "down":
            info["state"] = (
                f"last Anthropic attempt FAILED at {state.get('at')}: {state.get('reason')}"
                + (f"; chat is on the {state['backup']} backup" if state.get("backup") else "")
            )
        if bedrock_backup_enabled(settings):
            info["backup"] = (
                f"on: bedrock answers with the requested model in Bedrock form (default "
                f"{settings.bedrock_model_id}, {settings.aws_region}) when anthropic is down, "
                f"re-probe every {settings.anthropic_backup_cooldown_s}s"
            )
        elif settings.anthropic_backup_bedrock:
            info["backup"] = "off: SOVA_BEDROCK_MODEL_ID / SOVA_AWS_REGION blank"
        else:
            info["backup"] = "off (SOVA_ANTHROPIC_BACKUP_BEDROCK=0)"
    elif provider == "ollama":
        info["chat"] = f"ollama {settings.ollama_chat_model}"
        info["embed"] = f"ollama {settings.ollama_embed_model}"
    return info
