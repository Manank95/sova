import uuid
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

# 1024 fits both Bedrock Titan v2 embeddings and Ollama mxbai-embed-large, so
# the same schema serves cloud and local embedding providers. Changing it is a
# migration + re-embed job, so it is a constant here, not runtime config (ADR-0002).
EMBEDDING_DIM = 1024


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def created_at_col() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# Who performed an action. 'risk_engine' is deliberately distinct from 'agent':
# risk decisions must be attributable to deterministic code, not an LLM.
ACTOR_KINDS = ("user", "agent", "system", "risk_engine")
