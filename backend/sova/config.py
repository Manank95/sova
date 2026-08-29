from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SOVA_", env_file=".env", extra="ignore"
    )

    database_url: str = "postgresql+psycopg://sova:sova@localhost:5433/sova"

    # LLM provider: bedrock (default) | ollama | echo. Pluggable per ADR-0001;
    # individual agents can override the model via agents.default_model.
    llm_provider: str = "bedrock"

    # Bedrock runs on the owner's PERSONAL AWS account (standard AWS credential
    # chain: AWS_PROFILE / AWS_ACCESS_KEY_ID in .env) — never work credentials.
    aws_region: str = "us-east-1"
    # Must be a model enabled under Bedrock "Model access" in that account.
    bedrock_model_id: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"

    ollama_host: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3:8b"
    ollama_embed_model: str = "mxbai-embed-large"

    # Must match models/_common.EMBEDDING_DIM and the DB vector columns.
    embedding_dim: int = 1024

    # 'paper' is the only mode this codebase will execute. The live gate is
    # structural (see risk engine + BrokerAdapter), not just configuration.
    execution_mode: str = "paper"

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
