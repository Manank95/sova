"""retire_timesfm

Revision ID: 0019_retire_timesfm
Revises: 0018_m7_access_ops
Create Date: 2026-12-27

Marks the agent `forecast.timesfm` as retired (`is_active = false`). Its sidecar was switched
off on 2026-11-22 and removed on 2026-12-05 (ledger R63, R71); the dashboard's forecaster
lists leave retired agents out (`api/v1/calls.py`, `listed`). No prediction is deleted: the
ledger is pre-registered and append-only (ADR-0003). A database without the agent is
unchanged.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019_retire_timesfm"
down_revision: str | None = "0018_m7_access_ops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE agents SET is_active = false WHERE key = 'forecast.timesfm'")


def downgrade() -> None:
    op.execute("UPDATE agents SET is_active = true WHERE key = 'forecast.timesfm'")
