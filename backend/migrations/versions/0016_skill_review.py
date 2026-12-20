"""skill_review

Revision ID: 0016_skill_review
Revises: 0015_memory_scope_words
Create Date: 2026-12-20

Additive only. P5 M5, the self-improvement loop (docs/design/agents-strategies-allocation.md
§6, docs/design/p5-dashboard-plan.md §5 "Review"):

- `skill_versions.promoted_by`: who activated a version (a user id from the dashboard,
  `owner` from `sova skills promote`). NULL for every version the seed pack activated, so
  "the owner chose this one" is a fact the doctor's drift check can read.
- `skill_versions.decided_by`, `decided_at`, `decision_reason`: the owner's last decision
  on a version (activated, or rejected while staged), with the reason they gave.
- `ck_skill_versions_status` gains `rejected`: a staged version the owner turned down
  stays, readable, instead of being deleted or passed off as `retired`.

The weekly review's runs are `agent_runs` rows of the `review.weekly` agent and its
parameter and allocation proposals are `proposals` rows (kinds `param` and `allocation`
exist since 0013), so neither needs a table.

Safe to run again: columns are added IF NOT EXISTS, the constraint is dropped if present
and created again, and the backfill of `promoted_by` from `evaluation.promoted_by` (what
`sova skills promote` recorded before this migration) only fills NULLs. Rows written before
it satisfy both versions of the check.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0016_skill_review"
down_revision: str | None = "0015_memory_scope_words"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _status(values: str) -> None:
    op.execute("ALTER TABLE skill_versions DROP CONSTRAINT IF EXISTS ck_skill_versions_status")
    op.execute(
        f"ALTER TABLE skill_versions ADD CONSTRAINT ck_skill_versions_status "
        f"CHECK (status IN ({values}))"
    )


def upgrade() -> None:
    # The live worker reads skill_versions on every model call; give up rather than queue
    # behind a long transaction and stall it.
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS promoted_by varchar(100)")
    op.execute("ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS decided_by varchar(100)")
    op.execute("ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS decided_at timestamptz")
    op.execute("ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS decision_reason text")
    _status("'staged','active','retired','rejected'")
    # Versions `sova skills promote` activated before this migration recorded the owner in
    # `evaluation.promoted_by`; carry it into the column so a seed run keeps those choices.
    op.execute(
        "UPDATE skill_versions SET promoted_by = evaluation->>'promoted_by' "
        "WHERE promoted_by IS NULL AND evaluation ? 'promoted_by'"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    # A rejected version has no place in the older check; it reads as retired there.
    op.execute("UPDATE skill_versions SET status = 'retired' WHERE status = 'rejected'")
    _status("'staged','active','retired'")
    for column in ("decision_reason", "decided_at", "decided_by", "promoted_by"):
        op.execute(f"ALTER TABLE skill_versions DROP COLUMN IF EXISTS {column}")
