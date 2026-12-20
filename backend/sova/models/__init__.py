"""All ORM models. Importing this module registers every table on Base.metadata."""

from sova.models.audit import AuditLog, IdempotencyKey
from sova.models.chat import ChatMessage, ChatSession, Proposal
from sova.models.decision import DecisionShadow
from sova.models.fundamentals import FundamentalsSnapshot
from sova.models.intelligence import (
    Agent,
    AgentMessage,
    AgentRun,
    Prediction,
    PredictionEvidence,
    Skill,
    SkillVersion,
)
from sova.models.knowledge import (
    Claim,
    Document,
    Edge,
    Entity,
    Event,
    EventEntity,
    Source,
)
from sova.models.markets import Bar, CorporateAction, Instrument
from sova.models.memory import Memory
from sova.models.tenancy import Plan, Portfolio, PortfolioGrant, User, UserAccess
from sova.models.themes import Theme, ThemeEvent
from sova.models.trading import (
    Allocation,
    Backtest,
    Decision,
    Fill,
    Lot,
    Order,
    PortfolioSnapshot,
    Position,
    RiskLimit,
    Signal,
    Strategy,
)

__all__ = [
    "Agent",
    "AgentMessage",
    "AgentRun",
    "Allocation",
    "AuditLog",
    "IdempotencyKey",
    "Backtest",
    "Bar",
    "ChatMessage",
    "ChatSession",
    "CorporateAction",
    "Claim",
    "Decision",
    "DecisionShadow",
    "Theme",
    "ThemeEvent",
    "Document",
    "Edge",
    "Entity",
    "Event",
    "EventEntity",
    "Fill",
    "FundamentalsSnapshot",
    "Instrument",
    "Lot",
    "Memory",
    "Order",
    "Plan",
    "Portfolio",
    "PortfolioGrant",
    "PortfolioSnapshot",
    "Position",
    "Prediction",
    "Proposal",
    "PredictionEvidence",
    "RiskLimit",
    "Signal",
    "Skill",
    "SkillVersion",
    "Source",
    "Strategy",
    "User",
    "UserAccess",
]

# Time indexes for the activity feed (/api/v1/activity reads each table "newer than a
# cursor"). Declared here, beside the models they index, so the tables' own modules stay
# untouched; migration 0010 creates them.
from sqlalchemy import Index as _Index  # noqa: E402

for _name, _column in (
    ("ix_agent_runs_started_at", AgentRun.started_at),
    ("ix_agent_runs_finished_at", AgentRun.finished_at),
    ("ix_decisions_created_at", Decision.created_at),
    ("ix_orders_placed_at", Order.placed_at),
    ("ix_fills_filled_at", Fill.filled_at),
    ("ix_predictions_registered_at", Prediction.registered_at),
    ("ix_predictions_scored_at", Prediction.scored_at),
    ("ix_audit_log_ts", AuditLog.ts),
):
    _Index(_name, _column)
