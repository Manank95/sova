"""access_plans

Revision ID: 0010_access_plans
Revises: 0009_corporate_actions
Create Date: 2026-12-20

Additive only. P5 access model (docs/design/p5-dashboard-plan.md §4): `plans` (metered
capabilities: chat, agents, intelligence), `user_access` (sections a user may see, the
hide-amounts flag, the plan). Seeds the `owner` and `family` plans. Time indexes for the
activity feed (`/api/v1/activity`), which reads each table "newer than a cursor".
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_access_plans"
down_revision: str | None = "0009_corporate_actions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GRANTABLE = ("performance", "portfolio", "positions", "calls", "themes", "news", "reports")

ACTIVITY_INDEXES = (
    ("ix_agent_runs_started_at", "agent_runs", "started_at"),
    ("ix_agent_runs_finished_at", "agent_runs", "finished_at"),
    ("ix_decisions_created_at", "decisions", "created_at"),
    ("ix_orders_placed_at", "orders", "placed_at"),
    ("ix_fills_filled_at", "fills", "filled_at"),
    ("ix_predictions_registered_at", "predictions", "registered_at"),
    ("ix_predictions_scored_at", "predictions", "scored_at"),
    ("ix_audit_log_ts", "audit_log", "ts"),
)

OWNER_PLAN = {
    "chat": {"enabled": True},
    "agents": {"enabled": True},
    "intelligence": {"enabled": True, "delay_hours": 0, "semantic_search": True},
}
FAMILY_PLAN = {
    "chat": {"enabled": False},
    "agents": {"enabled": False},
    "intelligence": {"enabled": True, "delay_hours": 0, "semantic_search": False},
}


def upgrade() -> None:
    plans = op.create_table(
        "plans",
        sa.Column("key", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column(
            "entitlements",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("key", name="pk_plans"),
    )
    op.bulk_insert(
        plans,
        [
            {"key": "owner", "name": "Owner", "entitlements": OWNER_PLAN},
            {"key": "family", "name": "Family", "entitlements": FAMILY_PLAN},
        ],
    )
    op.create_table(
        "user_access",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "sections",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "report_kinds",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("hide_amounts", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("plan_key", sa.String(40), nullable=False, server_default="family"),
        sa.Column(
            "overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_user_access"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_access_user_id_users"),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name="fk_user_access_updated_by_users"
        ),
        sa.ForeignKeyConstraint(["plan_key"], ["plans.key"], name="fk_user_access_plan_key_plans"),
        sa.CheckConstraint(
            "sections <@ ARRAY[" + ",".join(f"'{s}'" for s in GRANTABLE) + "]::text[]",
            name=op.f("ck_user_access_grantable_sections"),
        ),
    )
    for name, table, column in ACTIVITY_INDEXES:
        op.create_index(name, table, [column])


def downgrade() -> None:
    for name, table, _ in reversed(ACTIVITY_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_table("user_access")
    op.drop_table("plans")
