"""corporate_actions

Revision ID: 0009_corporate_actions
Revises: 0008_theme_watch_attention
Create Date: 2026-12-05

Additive only (one new table): a split seen for an instrument and applied once to the stored
bars and the paper ledger (sova/execution/corporate_actions.py, lessons/0025).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_corporate_actions"
down_revision: str | None = "0008_theme_watch_attention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "corporate_actions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("instrument_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("ratio", sa.Numeric(20, 8), nullable=False),
        sa.Column("source", sa.String(50)),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_corporate_actions")),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_corporate_actions_instrument_id_instruments"),
        ),
        sa.CheckConstraint("kind IN ('split')", name=op.f("ck_corporate_actions_kind")),
        sa.CheckConstraint("ratio > 0", name=op.f("ck_corporate_actions_ratio_positive")),
        sa.UniqueConstraint(
            "instrument_id",
            "kind",
            "ex_date",
            name=op.f("uq_corporate_actions_instrument_id_kind_ex_date"),
        ),
    )
    op.create_index("ix_corporate_actions_instrument_id", "corporate_actions", ["instrument_id"])


def downgrade() -> None:
    op.drop_index("ix_corporate_actions_instrument_id", table_name="corporate_actions")
    op.drop_table("corporate_actions")
