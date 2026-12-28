"""index_day_trade

Revision ID: 0021_index_day_trade
Revises: 0020_retire_no_change_rule
Create Date: 2026-12-28

It changed stored settings of a private strategy, which only its owner's database has. Those
changes are applied there and kept with the strategy; the step stays so that the chain of
revisions is the same everywhere.
"""

from collections.abc import Sequence

revision: str = "0021_index_day_trade"
down_revision: str | None = "0020_retire_no_change_rule"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
