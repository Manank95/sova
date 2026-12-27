"""retire_no_change_rule

Revision ID: 0020_retire_no_change_rule
Revises: 0019_retire_timesfm
Create Date: 2026-12-27

Marks `forecast.persistence` (the "no change" forecast) as retired. It existed to be compared
with TimesFM, which is gone, and its daily job is removed. Its open calls are still scored on
their date; no prediction is deleted (ADR-0003). `sova forecast run` can still register one by
hand. A database without the agent is unchanged.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020_retire_no_change_rule"
down_revision: str | None = "0019_retire_timesfm"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE agents SET is_active = false WHERE key = 'forecast.persistence'")


def downgrade() -> None:
    op.execute("UPDATE agents SET is_active = true WHERE key = 'forecast.persistence'")
