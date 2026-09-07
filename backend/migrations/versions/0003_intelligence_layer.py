"""intelligence layer: prediction mode/as_of/attrs (immutable), events.triaged_at

Revision ID: 0003_intelligence
Revises: 0002_attribution
Create Date: 2026-09-07

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_intelligence"
down_revision: str | None = "0002_attribution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("predictions", sa.Column("mode", sa.String(12), nullable=False, server_default="live"))
    op.add_column("predictions", sa.Column("as_of", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "predictions",
        sa.Column("attrs", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
    )
    op.execute(
        "ALTER TABLE predictions ADD CONSTRAINT ck_predictions_mode "
        "CHECK (mode IN ('live','retrodiction'))"
    )
    op.add_column("events", sa.Column("triaged_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_events_triaged_at"), "events", ["triaged_at"], unique=False)

    # Extend the pre-registration immutability trigger to the new fields.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION sova_prediction_immutable() RETURNS trigger AS $$
        BEGIN
            IF NEW.claim IS DISTINCT FROM OLD.claim
                OR NEW.direction IS DISTINCT FROM OLD.direction
                OR NEW.magnitude_min_pct IS DISTINCT FROM OLD.magnitude_min_pct
                OR NEW.magnitude_max_pct IS DISTINCT FROM OLD.magnitude_max_pct
                OR NEW.horizon_start IS DISTINCT FROM OLD.horizon_start
                OR NEW.horizon_end IS DISTINCT FROM OLD.horizon_end
                OR NEW.confidence IS DISTINCT FROM OLD.confidence
                OR NEW.registered_at IS DISTINCT FROM OLD.registered_at
                OR NEW.instrument_id IS DISTINCT FROM OLD.instrument_id
                OR NEW.entity_id IS DISTINCT FROM OLD.entity_id
                OR NEW.market IS DISTINCT FROM OLD.market
                OR NEW.rationale IS DISTINCT FROM OLD.rationale
                OR NEW.agent_id IS DISTINCT FROM OLD.agent_id
                OR NEW.strategy_id IS DISTINCT FROM OLD.strategy_id
                OR NEW.skill_version_id IS DISTINCT FROM OLD.skill_version_id
                OR NEW.mode IS DISTINCT FROM OLD.mode
                OR NEW.as_of IS DISTINCT FROM OLD.as_of
                OR NEW.attrs IS DISTINCT FROM OLD.attrs
            THEN
                RAISE EXCEPTION 'prediction pre-registration fields are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_events_triaged_at"), table_name="events")
    op.drop_column("events", "triaged_at")
    op.execute("ALTER TABLE predictions DROP CONSTRAINT ck_predictions_mode")
    op.drop_column("predictions", "attrs")
    op.drop_column("predictions", "as_of")
    op.drop_column("predictions", "mode")
