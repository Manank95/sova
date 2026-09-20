"""backtests.status gains 'degraded' (a completed run that is not promotion evidence)

Revision ID: 0004_backtest_gate
Revises: 0003_intelligence
Create Date: 2026-09-20

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_backtest_gate"
down_revision: str | None = "0003_intelligence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE backtests DROP CONSTRAINT ck_backtests_status")
    op.execute(
        "ALTER TABLE backtests ADD CONSTRAINT ck_backtests_status CHECK "
        "(status IN ('running','succeeded','degraded','failed'))"
    )


def downgrade() -> None:
    # A degraded run is not evidence; on the old vocabulary that is 'failed', never 'succeeded'.
    op.execute("UPDATE backtests SET status = 'failed' WHERE status = 'degraded'")
    op.execute("ALTER TABLE backtests DROP CONSTRAINT ck_backtests_status")
    op.execute(
        "ALTER TABLE backtests ADD CONSTRAINT ck_backtests_status CHECK "
        "(status IN ('running','succeeded','failed'))"
    )
