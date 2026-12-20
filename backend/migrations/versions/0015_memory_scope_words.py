"""memory_scope_words

Revision ID: 0015_memory_scope_words
Revises: 0014_memories
Create Date: 2026-12-20

One constraint changes, nothing else. `ck_memories_scope` (0014) refused a scope that
CONTAINED a word aimed at the fund's controls anywhere, so `olive_oil` was refused for
"live". It now matches whole words only, between the start, the end and `.`, `_`, `:` or
`-` (sova/models/memory.py, SCOPE_FORBIDDEN): `risk.limits` is still refused.

Safe to run again: the constraint is dropped if present and created again. Every scope
the API accepts (sova/intelligence/memories.py, READERS) passes both versions, so rows
written under 0014 satisfy the new one.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015_memory_scope_words"
down_revision: str | None = "0014_memories"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCOPE_PATTERN = r"^[a-z0-9][a-z0-9_.:-]{0,99}$"
WORDS = (
    r"(^|[._:-])(risk|limits?|allocations?|allocator|bounds?|promotions?|promote|paper_mode"
    r"|papermode|live|real_money|brokers?|users?|access|admins?|permissions?|grants?"
    r"|entitlements?|plans?|reserve|orders?)([._:-]|$)"
)
SUBSTRINGS = (
    r"(risk|limit|allocat|bound|promot|paper_?mode|live|real_?money|broker|user|access|admin"
    r"|permission|grant|entitle|plan|reserve|order)"
)


def _replace(forbidden: str) -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE memories DROP CONSTRAINT IF EXISTS ck_memories_scope")
    op.execute(
        "ALTER TABLE memories ADD CONSTRAINT ck_memories_scope CHECK "
        f"(scope ~ '{SCOPE_PATTERN}' AND scope !~ '{forbidden}')"
    )


def upgrade() -> None:
    _replace(WORDS)


def downgrade() -> None:
    _replace(SUBSTRINGS)
