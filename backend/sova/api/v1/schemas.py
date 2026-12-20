"""Response and request models of `/api/v1` (P5, docs/design/p5-dashboard-plan.md §5).

The dashboard's TypeScript types are generated from these through FastAPI's OpenAPI schema
(`make api-types`), so a renamed field fails `tsc`. Conventions:

- Timestamps are timezone-aware ISO 8601 strings in UTC; the browser shows local time.
- `Money` is the only way an amount, a quantity or capital leaves the API. For a principal
  with `hide_amounts`, `sova.api.v1.access.money()` sets `amount` to None on the server.
  Percentages and weights are not hidden, so a viewer who knows one absolute figure (the
  starting capital, say) can estimate the rest: the flag keeps amounts off the screen, it is
  not secrecy.
- Fields that come from positions or calls are None for a viewer without that section.
- Decimals travel as strings so nothing is rounded by JSON.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

Severity = Literal["info", "warn", "fault"]


class Money(BaseModel):
    """An amount in a currency. `amount` is None when the caller may not see amounts."""

    amount: str | None
    currency: str


# ------------------------------------------------------------------ identity and access
class UserOut(BaseModel):
    id: str
    email: str
    display_name: str
    role: str
    is_active: bool = True


class Capability(BaseModel):
    """One metered capability of a plan (chat, agents, intelligence)."""

    enabled: bool
    limits: dict[str, Any] = Field(default_factory=dict)


class Me(BaseModel):
    user: UserOut
    is_admin: bool
    plan: str
    sections: list[str]
    report_kinds: list[str]
    capabilities: dict[str, Capability]
    hide_amounts: bool
    viewing_as: UserOut | None = None  # set while an admin previews another user
    base_currency: str
    execution_mode: Literal["paper"] = "paper"


class PlanOut(BaseModel):
    key: str
    name: str
    capabilities: dict[str, Capability]


class AccessOut(BaseModel):
    sections: list[str]
    report_kinds: list[str]
    hide_amounts: bool
    plan_key: str
    overrides: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime | None = None


class UserWithAccess(UserOut):
    access: AccessOut


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    display_name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    plan_key: str = "family"
    reason: str = Field(min_length=3, max_length=500)


class CapabilityOverride(BaseModel):
    """A per-user change to one capability: `enabled` and any limit the plan defines."""

    model_config = ConfigDict(extra="allow")
    enabled: StrictBool | None = None


class AccessPatch(BaseModel):
    sections: list[str] | None = None
    report_kinds: list[str] | None = None
    hide_amounts: bool | None = None
    plan_key: str | None = None
    overrides: dict[str, CapabilityOverride] | None = None
    reason: str = Field(min_length=3, max_length=500)


class MutationResult(BaseModel):
    ok: bool = True
    audit_id: int
    detail: str = ""


# ------------------------------------------------------------------------------- desk
class MarketSession(BaseModel):
    market: str
    label: str
    open: bool | None
    next_open: datetime | None = None
    next_close: datetime | None = None
    note: str | None = None
    error: str | None = None


class Benchmark(BaseModel):
    symbol: str
    return_pct: float | None
    since: datetime | None


class DeskSummary(BaseModel):
    as_of: datetime
    portfolio: str
    base_currency: str
    equity: Money
    cash: Money
    reserve: Money
    initial_capital: Money
    day_pnl: Money
    day_pnl_pct: float | None
    total_pnl: Money
    total_return_pct: float | None
    deployed_pct: float | None
    reserve_pct: float | None
    positions_open: int | None  # None without the `positions` section
    calls_open: int | None  # None without the `calls` section
    strategies_trading: int
    benchmark: Benchmark | None = None
    notes: list[str] = Field(default_factory=list)  # e.g. a name carried at cost, no FX bar


class LastDecision(BaseModel):
    id: str
    at: datetime
    action: str
    symbol: str
    status: str
    failed_checks: list[str] = Field(default_factory=list)


class CallStats(BaseModel):
    agent: str
    scored: int
    hit_rate: float | None
    brier: float | None


class StrategyRow(BaseModel):
    """One row of the strategy board."""

    key: str
    name: str
    family: str
    markets: list[str]
    status: str
    target_pct: float | None
    min_pct: float | None
    max_pct: float | None
    used_pct: float | None  # exposure as % of portfolio equity
    exposure: Money
    total_pnl: Money
    # Total P&L over initial capital x target %: a plain yardstick, not the allocator's
    # live bucket (which uses current equity and the tilt).
    return_on_bucket_pct: float | None
    positions_open: int | None  # None without the `positions` section
    pending_orders: int | None
    last_decision: LastDecision | None = None
    calls: CallStats | None = None
    flags: list[str] = Field(default_factory=list)


class AttentionItem(BaseModel):
    severity: Severity
    kind: str
    title: str
    detail: str = ""
    since: datetime | None = None
    ref: dict[str, str] | None = None


# --------------------------------------------------------------------------- activity
ActivityKind = Literal[
    "run.started",
    "run.finished",
    "run.failed",
    "prediction.registered",
    "prediction.scored",
    "decision.approved",
    "decision.rejected",
    "order.placed",
    "fill",
    "audit",
]


class ActivityItem(BaseModel):
    id: str  # stable and unique ("fill:<uuid>"); a reader drops ids it has already shown
    cursor: str  # opaque; pass the last one back as `after`
    at: datetime
    kind: ActivityKind
    title: str  # one line, plain text
    detail: str = ""
    status: str | None = None
    strategy: str | None = None
    symbol: str | None = None
    market: str | None = None
    refs: dict[str, str] = Field(default_factory=dict)  # ids that open the audit drawer
    topics: list[str] = Field(default_factory=list)  # query groups to refetch


class ActivityPage(BaseModel):
    items: list[ActivityItem]
    # Equals the request's `after` when nothing is newer. A page can repeat items the
    # reader has seen (rows committed late are re-read on purpose): drop them by `id`.
    next_cursor: str


class RunningJob(BaseModel):
    run_id: str
    agent: str
    trigger: str
    started_at: datetime
    seconds: float
    parent_run_id: str | None = None


# --------------------------------------------------------------------------------- ops
class WorkerHealth(BaseModel):
    healthy: bool
    heartbeat_at: datetime | None
    age_seconds: float | None
    problems: list[str] = Field(default_factory=list)


class LlmBudget(BaseModel):
    today_usd: float
    budget_usd: float
    hard_stop: bool


class OpsHealth(BaseModel):
    version: str
    database: str
    worker: WorkerHealth
    llm: LlmBudget
    running: list[RunningJob] = Field(default_factory=list)
