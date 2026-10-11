"""fundamentals_snapshots: per-day company fundamentals cache for long-term screens

Revision ID: 0005_fundamentals
Revises: 0004_backtest_gate
Create Date: 2026-10-11

A dedicated table (not instruments.meta) so a 500-name screening universe does not
need 500 instrument rows, which would enrol every name in the news watchlist and the
daily bars jobs. See sova/ingestion/fundamentals/models.py.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_fundamentals"
down_revision: str | None = "0004_backtest_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fundamentals_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("symbol", sa.String(40), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("source", sa.String(40), nullable=False, server_default="yfinance"),
        sa.Column(
            "data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "missing",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "symbol", "as_of", "source", name="uq_fundamentals_snapshots_symbol_as_of_source"
        ),
    )
    op.create_index("ix_fundamentals_snapshots_as_of", "fundamentals_snapshots", ["as_of"])


def downgrade() -> None:
    op.drop_index("ix_fundamentals_snapshots_as_of", table_name="fundamentals_snapshots")
    op.drop_table("fundamentals_snapshots")
