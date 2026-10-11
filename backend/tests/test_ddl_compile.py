"""Schema sanity that needs no database: every table's DDL must compile for
PostgreSQL, and the tables the spec depends on must exist in metadata."""

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

import sova.models  # noqa: F401
from sova.db import Base

SPEC_CRITICAL_TABLES = {
    # multi-tenancy from day one
    "users",
    "portfolios",
    "portfolio_grants",
    # knowledge graph brain
    "sources",
    "documents",
    "events",
    "claims",
    "entities",
    "event_entities",
    "edges",
    # pre-registered predictions ledger
    "predictions",
    "prediction_evidence",
    # agents, versioned skills, message bus
    "agents",
    "skills",
    "skill_versions",
    "agent_runs",
    "agent_messages",
    # strategies + execution audit chain
    "strategies",
    "signals",
    "decisions",
    "orders",
    "fills",
    # tax hooks + portfolio state + allocation controls
    "lots",
    "positions",
    "allocations",
    "portfolio_snapshots",
    # risk + evidence + audit
    "risk_limits",
    "backtests",
    "audit_log",
    # market data
    "instruments",
    "bars",
}


def test_all_tables_compile_for_postgres():
    dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert f'"{table.name}"' in ddl or table.name in ddl


def test_every_migrated_table_is_registered_on_metadata():
    """`import sova.models` must register EVERY table alembic knows about, or
    `alembic check` (part of `make lint`) proposes dropping it. The fundamentals cache
    lives under sova.models for that reason (M2, 2026-10-11)."""
    assert "fundamentals_snapshots" in Base.metadata.tables
    from sova.ingestion.fundamentals.models import FundamentalsSnapshot
    from sova.models import FundamentalsSnapshot as Exported

    assert FundamentalsSnapshot is Exported
    assert FundamentalsSnapshot.__table__ is Base.metadata.tables["fundamentals_snapshots"]


def test_spec_critical_tables_present():
    names = set(Base.metadata.tables.keys())
    missing = SPEC_CRITICAL_TABLES - names
    assert not missing, f"spec-critical tables missing from metadata: {missing}"
    assert len(names) >= 31
