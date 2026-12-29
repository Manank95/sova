"""daily_picks_target

Revision ID: 0023_daily_picks_target
Revises: 0022_swing_looser
Create Date: 2026-12-29

It changed stored settings of a private strategy, which only its owner's database has. Those
changes are applied there and kept with the strategy; the step stays so that the chain of
revisions is the same everywhere.
"""

from collections.abc import Sequence

revision: str = "0023_daily_picks_target"
down_revision: str | None = "0022_swing_looser"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
