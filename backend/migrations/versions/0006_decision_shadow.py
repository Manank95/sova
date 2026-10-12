"""decision_shadow: decision-model (Jev) answers recorded next to triage's verdict

Revision ID: 0006_decision_shadow
Revises: 0005_fundamentals
Create Date: 2026-10-12

Shadow A/B for the TypeSafe Jev trial (docs/research/jev-typesafe-2026-10.md): one row
per (event, provider) with the normalised importance score, event type, the two noul
probabilities, confidences / probabilities / usage as JSONB and the call latency. Triage's
own fields on `events` are untouched. See sova/models/decision.py.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_decision_shadow"
down_revision: str | None = "0005_fundamentals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "decision_shadow",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("importance_score", sa.Numeric(5, 4), nullable=True),
        sa.Column("event_type", sa.String(100), nullable=True),
        sa.Column("needs_human_review", sa.Numeric(5, 4), nullable=True),
        sa.Column("is_market_relevant", sa.Numeric(5, 4), nullable=True),
        sa.Column(
            "confidences",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "probabilities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "usage",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["event_id"], ["events.id"], name="fk_decision_shadow_event_id_events"
        ),
        sa.UniqueConstraint("event_id", "provider", name="uq_decision_shadow_event_id_provider"),
    )
    op.create_index("ix_decision_shadow_event_id", "decision_shadow", ["event_id"])
    op.create_index("ix_decision_shadow_created_at", "decision_shadow", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_decision_shadow_created_at", table_name="decision_shadow")
    op.drop_index("ix_decision_shadow_event_id", table_name="decision_shadow")
    op.drop_table("decision_shadow")
