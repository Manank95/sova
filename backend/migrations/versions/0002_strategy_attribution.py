"""strategy attribution on orders/lots/positions; paused strategy status

Revision ID: 0002_attribution
Revises: 8e5837c526ec
Create Date: 2026-09-05

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_attribution"
down_revision: str | None = "8e5837c526ec"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("orders", "lots", "positions"):
        op.add_column(table, sa.Column("strategy_id", sa.UUID(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_strategy_id_strategies"), table, "strategies", ["strategy_id"], ["id"]
        )
        op.create_index(op.f(f"ix_{table}_strategy_id"), table, ["strategy_id"], unique=False)

    op.drop_constraint("uq_positions_portfolio_id_instrument_id", "positions", type_="unique")
    op.execute(
        "ALTER TABLE positions ADD CONSTRAINT uq_positions_portfolio_id_strategy_id_instrument_id "
        "UNIQUE NULLS NOT DISTINCT (portfolio_id, strategy_id, instrument_id)"
    )

    # Raw SQL: the naming convention would otherwise double-prefix 'ck_strategies_'.
    op.execute("ALTER TABLE strategies DROP CONSTRAINT ck_strategies_status")
    op.execute(
        "ALTER TABLE strategies ADD CONSTRAINT ck_strategies_status CHECK "
        "(status IN ('draft','staged','backtest','paper','paused','live','retired'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE strategies DROP CONSTRAINT ck_strategies_status")
    op.execute(
        "ALTER TABLE strategies ADD CONSTRAINT ck_strategies_status CHECK "
        "(status IN ('draft','staged','backtest','paper','live','retired'))"
    )
    op.drop_constraint("uq_positions_portfolio_id_strategy_id_instrument_id", "positions", type_="unique")
    op.create_unique_constraint(
        "uq_positions_portfolio_id_instrument_id", "positions", ["portfolio_id", "instrument_id"]
    )
    for table in ("orders", "lots", "positions"):
        op.drop_index(op.f(f"ix_{table}_strategy_id"), table_name=table)
        op.drop_constraint(op.f(f"fk_{table}_strategy_id_strategies"), table, type_="foreignkey")
        op.drop_column(table, "strategy_id")
