from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FINCLAUDE_", env_file=".env", extra="ignore"
    )

    database_url: str = (
        "postgresql+psycopg://finclaude:finclaude@localhost:5433/finclaude"
    )

    llm_provider: str = "echo"
    ollama_host: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3:8b"
    ollama_embed_model: str = "nomic-embed-text"
    embedding_dim: int = 768

    # 'paper' is the only mode this codebase will execute. The live gate is
    # structural (see risk engine + BrokerAdapter), not just configuration.
    execution_mode: str = "paper"

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
