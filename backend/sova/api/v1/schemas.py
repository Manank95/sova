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

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StringConstraints,
)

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


# The Display sets the dashboard ships (dashboard/src/theme/sets.ts). A value outside them
# is a 422 on write and reads back as "nothing saved".
DisplayMode = Literal["night", "day"]
DisplayPalette = Literal["sova", "geist", "once", "carbon", "stone"]
DisplayFont = Literal["plex", "geist", "system"]
DisplayRadius = Literal["sharp", "soft"]
DisplayDensity = Literal["compact", "tight"]
# The ticker is gone from the dashboard, which always sends "off"; "on" stays valid for rows
# saved before that.
DisplayTicker = Literal["on", "off"]


class DisplayPrefs(BaseModel):
    """One person's Display choices (plan §7.4). Looks only: nothing here grants or hides
    anything. All six are sent together; the body of `PUT /me/display` and `Me.display`."""

    model_config = ConfigDict(extra="forbid")
    mode: DisplayMode
    palette: DisplayPalette
    font: DisplayFont
    radius: DisplayRadius
    density: DisplayDensity
    ticker: DisplayTicker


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
    # Owner memory (P5 M4): the plan's `agents.memory`, or an admin. While previewing, the
    # previewed person's: their notes are shown read-only.
    memory: bool = False
    # The saved Display choices of the person AT THE SCREEN (P5 M7), None until they save
    # any (the browser then keeps its own). While previewing it stays the admin's own:
    # "view as" changes what is shown, not how the admin's screen looks.
    display: DisplayPrefs | None = None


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


class GrantableSection(BaseModel):
    key: str
    label: str
    contains: str  # what the section shows, in words


class AdminOnlySection(BaseModel):
    key: str
    label: str
    reason: str  # why it cannot be granted


class AccessLimits(BaseModel):
    """The bounds `PATCH /users/{id}/access` validates against, so a form can say them
    before the request is refused."""

    capabilities: list[str]  # chat, agents, intelligence
    plans: list[str]  # plan keys that can be assigned (never `owner`)
    delay_hours_max: int  # intelligence.delay_hours: 0 .. this
    number_max: int  # any other numeric limit: 0 .. this
    reason_min: int
    reason_max: int


class AccessOptions(BaseModel):
    """What an access row can hold (`GET /access/options`, admin)."""

    grantable: list[GrantableSection]
    admin_only: list[AdminOnlySection]
    report_kinds: list[str]  # the kinds that exist; `*` is the owner's and is not listed
    limits: AccessLimits


class MutationResult(BaseModel):
    ok: bool = True
    audit_id: int
    detail: str = ""
    # Old and new values, for the admin-guarded changes (allocation bounds, risk limits)
    # and anything else where the screen should show exactly what was replaced.
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    # True when this is the stored answer to an `Idempotency-Key` already used: nothing
    # was changed by this request.
    replayed: bool = False


# ------------------------------------------------------------------------------- desk
class MarketSession(BaseModel):
    market: str
    label: str
    open: bool | None
    next_open: datetime | None = None
    next_close: datetime | None = None
    note: str | None = None
    error: str | None = None


class MarketIndex(BaseModel):
    symbol: str
    name: str
    market: str  # the MARKETS key of its session: "US", "NSE", "BSE"
    close: float
    change_pct: float | None  # against the session before
    session: date  # the exchange's own day the close belongs to


class WatchRow(BaseModel):
    symbol: str
    exchange: str
    name: str | None
    currency: str
    close: float | None  # last stored daily close; None before the first one
    session: date | None  # the exchange's own day it belongs to
    change_pct: float | None  # against the session before
    month_pct: float | None  # against 21 sessions before
    closes: list[float]  # up to 22 daily closes, oldest first
    held_by: list[str] | None  # titles of the strategies holding it; None: not this caller's
    open_calls: int | None  # None: not this caller's


class WatchGroup(BaseModel):
    name: str
    rows: list[WatchRow]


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
    target_pct: float | None  # the owner's base target (as on the allocation view)
    # Base plus the allocator's live tilt, inside the bounds, scaled to the budget: the
    # figure the bucket is sized from (`StrategyAllocation.effective_pct`; P5 M7, ledger
    # B72). None when there is no allocation or the allocator cannot say.
    effective_pct: float | None = None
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
    # Mark-to-market move since the previous session close (UTC day), this strategy only.
    day_pnl: Money | None = None
    # Cumulative P&L as % of the bucket (initial capital x target %), one point per day
    # that has a stored snapshot, oldest first, ending now. Empty when there is none.
    sparkline: list[float] = Field(default_factory=list)
    next_run: datetime | None = None  # from the worker heartbeat; None if no job maps


class AttentionItem(BaseModel):
    severity: Severity
    kind: str
    title: str
    detail: str = ""
    since: datetime | None = None
    ref: dict[str, str] | None = None  # {"kind": "strategy", "id": "crypto_momentum"}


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
    # P5 M2: a triaged event at or above the ticker floor (section `news`), and a theme
    # that was analysed, re-activated or merged (section `themes`).
    "event.triaged",
    "theme.updated",
    # P5 M3 (admin only): an owner action an agent drafted and what the owner decided
    # (topic `review`); research the owner queued for the worker (topic `jobs`).
    "proposal.drafted",
    "proposal.accepted",
    "proposal.rejected",
    "research.queued",
    # P5 M4 (the user's own notes only, topic `review`): an agent proposed a note, the
    # user accepted or rejected it, added, edited or restored one (`changed`), deleted one.
    "memory.proposed",
    "memory.accepted",
    "memory.rejected",
    "memory.changed",
    "memory.deleted",
    # P5 M5 (admin only, topic `review`): the weekly review staged a skill version, the
    # owner activated or rejected one; a weekly review run that wrote drafts.
    "skill.staged",
    "skill.activated",
    "skill.rejected",
    "review.weekly",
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
    # An `event.triaged` row whose headline (`detail`) triage flagged as a possible prompt
    # injection (lessons/0002): render it as text, never act on what it says.
    needs_human_review: bool = False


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


# ------------------------------------------------------------------------ fund views
# P5 M1 (plan §6.2, §6.3, §6.6, §7.3). Prices (`mark`, `avg_cost`, a fill `price`) are
# per-unit market data in the INSTRUMENT currency and are not hidden; quantities, values,
# P&L and fees are, for a viewer with `hide_amounts`. `*_base` is the portfolio's base
# currency. There is no FX-effect P&L anywhere: the ledger is constant-currency (B13).
RangeKey = Literal["1m", "3m", "6m", "ytd", "all"]


class RiskCheckOut(BaseModel):
    check: str
    passed: bool
    detail: str = ""  # blank for a hide-amounts viewer (it quotes notionals)


class CurvePoint(BaseModel):
    """Two return figures, on two different bases; plot one base per axis.

    - `return_pct` is SINCE INCEPTION: equity vs initial capital (portfolio), or cumulative
      P&L over the bucket (strategy). It does not start at 0 inside a range.
    - `rebased_pct` is SINCE THE FIRST POINT OF THE REQUESTED RANGE: 0 at the first point,
      and the last point equals `stats.return_pct`. `benchmark_pct` is on this same base,
      so these two belong on one axis.
    """

    t: datetime
    value: Money  # equity (portfolio) or cumulative P&L (strategy), base currency
    return_pct: float | None  # since inception (see above)
    rebased_pct: float | None  # since the first point of the range; same base as benchmark
    benchmark_pct: float | None  # benchmark return since the first point of the range
    drawdown_pct: float | None  # <= 0: distance below the running peak, in return points


class PerformanceStats(BaseModel):
    return_pct: float | None  # over the range: the last point's `rebased_pct`
    max_drawdown_pct: float | None
    hit_rate: float | None  # share of closed lots with realized P&L > 0 (all time)
    closed_lots: int
    trades: int  # fills in the range
    turnover_pct: float | None  # traded notional in the range / denominator
    traded: Money
    fees: Money  # buy and sell fees in the range
    sharpe: float | None  # None unless at least 20 daily returns exist; see `notes`
    sharpe_n: int  # daily returns the Sharpe was (or would be) computed from


class BaselinePoint(BaseModel):
    t: datetime
    rebased_pct: float | None  # since the first point of the range, like the curve's own


class BaselineSeries(BaseModel):
    key: str  # e.g. "null_buy_hold"
    label: str
    points: list[BaselinePoint]


class Performance(BaseModel):
    """An equity or P&L curve built from stored history only. `basis` says exactly what
    the series is; `notes` say what is missing."""

    scope: Literal["portfolio", "strategy"]
    key: str | None = None
    range: RangeKey
    value_kind: Literal["equity", "pnl"]
    basis: str
    base_currency: str
    benchmark: str | None
    denominator: Money  # what return_pct is measured against
    points: list[CurvePoint]
    stats: PerformanceStats
    # Null / baseline twins with a STORED series (P5 M2). Empty when none is stored; a
    # line in `notes` then says what exists instead (backtest summary figures).
    baselines: list[BaselineSeries] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class StrategyAllocation(BaseModel):
    target_pct: float
    min_pct: float | None
    max_pct: float | None
    tilt_pts: float
    effective_pct: float
    deployable_pct: float  # 0 while the strategy is not trading (virtual allocation)
    used_pct: float | None  # exposure as % of equity
    used_of_bucket_pct: float | None
    loss_limit_pct: float | None
    profit_limit_pct: float | None
    bucket: Money
    used: Money
    virtual: bool
    locked: bool
    rationale: str = ""


class StrategyPnlOut(BaseModel):
    realized: Money  # closed lots, net of sell fees
    unrealized: Money
    fees: Money  # buy fees (not in lot cost); total = realized + unrealized - fees
    total: Money
    return_on_bucket_pct: float | None


class StrategyEvidence(BaseModel):
    """Inputs for the plain "evidence so far" line."""

    scored_calls: int | None  # None without the `calls` section
    open_calls: int | None
    hit_rate: float | None
    brier: float | None
    paper_trades: int | None  # fills; None without the `positions` section
    closed_lots: int | None
    first_trade_at: datetime | None
    backtests: int


class StrategyControls(BaseModel):
    """What the owner may do right now (admin only; None for everyone else)."""

    can_pause: bool
    can_resume: bool
    can_flatten: bool  # open positions without a close queued, or queued buys to cancel
    # Orders that have not reached a broker. Pause and flatten cancel the buys; queued
    # sells (closes) are left to fill. None without the `positions` section.
    pending_buys: int | None = None
    pending_sells: int | None = None
    paused_from: str | None = None  # the status a resume would return to
    resume_blocked: str | None = None  # why resume is not offered


class StrategyDetail(BaseModel):
    key: str
    name: str
    family: str
    markets: list[str]
    status: str
    is_custom: bool
    allocation: StrategyAllocation | None
    pnl: StrategyPnlOut
    day_pnl: Money | None
    positions_open: int | None
    pending_orders: int | None
    last_decision: LastDecision | None = None
    next_run: datetime | None = None
    evidence: StrategyEvidence
    controls: StrategyControls | None = None
    flags: list[str] = Field(default_factory=list)
    spec_available: bool = False


class PositionRow(BaseModel):
    """One holding (portfolio x strategy x instrument), native side first (§7.3)."""

    id: str
    symbol: str
    name: str | None
    exchange: str
    market: str
    exchange_tz: str | None  # IANA zone of the market's session; None for FX / crypto
    asset_class: str
    currency: str
    strategy: str | None  # None = the owner's manual bucket
    quantity: str | None
    avg_cost: Money  # instrument currency, per unit
    mark: Money  # instrument currency, per unit
    mark_at: datetime | None
    mark_source: str  # bar | cost (no bar: carried at cost)
    value: Money  # instrument currency
    value_base: Money
    unrealized: Money  # instrument currency, vs FIFO lot cost
    unrealized_base: Money
    return_pct: float | None  # price return in the instrument currency
    weight_pct: float | None  # of portfolio equity
    fx_rate: str | None  # base per unit of the instrument currency; None when missing
    fx_note: str
    opened_at: datetime | None  # first fill of the lots still open
    # The calls the open lots were bought on: how many, when the next one ends and the last.
    calls: int = 0
    call_ends_at: datetime | None = None
    last_call_ends_at: datetime | None = None
    fees: Money  # buy fees on the units still held, instrument currency


class PositionGroup(BaseModel):
    key: str
    label: str
    count: int
    value_base: Money
    unrealized_base: Money
    weight_pct: float | None
    # Native subtotals, only when every row of the group is in one currency.
    currency: str | None = None
    value: Money | None = None
    unrealized: Money | None = None
    rows: list[PositionRow]


class PositionsOut(BaseModel):
    as_of: datetime
    base_currency: str
    group: Literal["strategy", "market", "currency", "none"]
    groups: list[PositionGroup]
    count: int
    value_base: Money
    unrealized_base: Money
    equity: Money
    notes: list[str] = Field(default_factory=list)


class CurrencyExposure(BaseModel):
    currency: str
    exposure: Money  # in that currency
    exposure_base: Money
    pct: float | None  # of equity
    fx_rate: str | None
    fx_note: str


class PortfolioSummary(BaseModel):
    as_of: datetime
    portfolio: str
    base_currency: str
    equity: Money
    cash: Money  # ledger cash, INCLUDING the owner reserve
    cash_free: Money  # free cash, after the reserve: max(cash - reserve, 0)
    reserve: Money
    initial_capital: Money
    deployable: Money  # equity - reserve
    deployed: Money  # gross exposure
    deployed_pct: float | None
    reserve_pct: float | None
    budget_pct: float | None  # what the allocator may deploy: 100 - reserve %
    day_pnl: Money
    day_pnl_pct: float | None
    total_pnl: Money
    total_return_pct: float | None
    realized: Money
    unrealized: Money
    fees: Money
    positions_open: int | None  # None without the `positions` section
    strategies_trading: int
    by_currency: list[CurrencyExposure]
    benchmark: Benchmark | None = None
    notes: list[str] = Field(default_factory=list)


class ExposureBar(BaseModel):
    key: str
    label: str
    exposure: Money
    pct: float | None  # of current equity
    pct_of_capital: float | None  # of initial capital: the base the risk caps use
    cap_pct: float | None  # None where no cap applies
    cap_key: str | None  # the risk_limits key (or "allocation") the cap comes from
    cap_basis: Literal["capital", "equity"] | None = None
    over: bool = False
    detail: str = ""
    ref: dict[str, str] | None = None


class ExposureOut(BaseModel):
    as_of: datetime
    by: Literal["strategy", "market", "currency", "theme", "instrument"]
    base_currency: str
    bars: list[ExposureBar]
    notes: list[str] = Field(default_factory=list)


class OrderRow(BaseModel):
    id: str
    placed_at: datetime
    updated_at: datetime | None
    strategy: str | None
    symbol: str
    exchange: str
    market: str  # calendar market (US, NSE, CME_ENERGY, CRYPTO ...)
    exchange_tz: str | None  # IANA zone of that market's session; None for FX / crypto
    currency: str
    side: str
    order_type: str
    status: str
    mode: str
    broker: str
    quantity: str | None
    filled_quantity: str | None
    limit_price: Money | None
    avg_fill_price: Money | None
    decision_id: str


class OrderPage(BaseModel):
    items: list[OrderRow]
    next_cursor: str | None = None  # None on the last page


class FillRow(BaseModel):
    id: str
    filled_at: datetime
    order_id: str
    strategy: str | None
    symbol: str
    exchange: str
    market: str
    exchange_tz: str | None
    currency: str
    side: str
    quantity: str | None
    price: Money
    notional: Money
    fee: Money


class FillPage(BaseModel):
    items: list[FillRow]
    next_cursor: str | None = None


class LotRow(BaseModel):
    id: str
    strategy: str | None
    symbol: str
    exchange: str
    market: str
    exchange_tz: str | None
    currency: str
    status: Literal["open", "partial", "closed"]
    opened_at: datetime
    closed_at: datetime | None
    quantity: str | None
    quantity_remaining: str | None
    cost_basis: Money  # per unit, instrument currency
    realized_pnl: Money | None  # instrument currency; None until something is closed
    open_fill_id: str
    close_fill_ids: list[str] = Field(default_factory=list)
    wash_sale_flag: bool = False


class LotPage(BaseModel):
    items: list[LotRow]
    next_cursor: str | None = None


class DecisionRow(BaseModel):
    id: str
    created_at: datetime
    strategy: str | None
    symbol: str
    exchange: str
    market: str
    exchange_tz: str | None
    currency: str
    action: str
    status: str
    quantity: str | None
    notional: Money
    reason: str  # in plain words (wording.py); blank for a hide-amounts viewer
    recorded_reason: str = ""  # as the strategy wrote it; blank likewise
    risk_checks: list[RiskCheckOut]
    failed_checks: list[str] = Field(default_factory=list)
    decided_by: str
    signal_id: str | None
    order_ids: list[str] = Field(default_factory=list)


class DecisionPage(BaseModel):
    items: list[DecisionRow]
    next_cursor: str | None = None


class PredictionRow(BaseModel):
    id: str
    registered_at: datetime
    agent: str | None
    strategy: str | None
    symbol: str | None
    market: str | None
    direction: str
    confidence: float
    horizon_end: datetime
    status: str
    mode: str
    claim: str  # model-written: render as text
    hit: bool | None = None
    brier: float | None = None
    skill_version_id: str | None = None
    # The model call that made it was shown owner notes (P5 M4, `attrs.memory_ids`).
    steered: bool = False


class CalibrationBin(BaseModel):
    bucket: str  # "0.6-0.8"
    n: int
    predicted: float
    observed: float


class CallsAndTrades(BaseModel):
    """What became of a strategy's scored calls: a call can come true and its trade lose."""

    traded: int
    traded_came_true: int
    made_money: int  # traded calls whose closed positions made money together
    not_traded: int
    not_traded_came_true: int


class StrategyCalls(BaseModel):
    key: str
    stats: CallStats | None
    # Every scored call of the agent of the same name, when it makes more than the strategy
    # takes as its own.
    agent_stats: CallStats | None = None
    # Scored calls that answered an earlier question: in `items`, not in the figures above
    # (`scorer.record_clause`).
    earlier: int = 0
    trades: CallsAndTrades | None = None  # None: no call of its own was traded, or no access
    mean_confidence: float | None
    calibration: list[CalibrationBin]
    items: list[PredictionRow]
    next_cursor: str | None = None


class ConfigChange(BaseModel):
    audit_id: int
    at: datetime
    actor: str | None
    action: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    reason: str = ""


class StrategyConfig(BaseModel):
    key: str
    config: dict[str, Any]
    history: list[ConfigChange]


class BacktestRow(BaseModel):
    id: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    period_start: datetime
    period_end: datetime
    metrics: dict[str, Any]  # ratios and counts only for a hide-amounts viewer
    params: dict[str, Any]
    skill_version_id: str | None = None


class StrategySpec(BaseModel):
    key: str
    path: str  # relative to the repository, e.g. backend/sova/strategies/call_follower/spec.md
    markdown: str  # our own document; still rendered through the sanitising viewer


class AllocationRow(BaseModel):
    strategy: str
    name: str
    status: str
    allocation: StrategyAllocation
    set_by: str | None
    set_at: datetime | None


# The ranges `PUT /portfolio/allocations/{key}/bounds` accepts (percent, stored to 3 places).
PCT_STEP = 0.001
LOSS_LIMIT_MAX = 100.0
PROFIT_LIMIT_MAX = 999.0  # the column is Numeric(6, 3)


class NumberRange(BaseModel):
    min: float
    max: float


class BoundsLimits(BaseModel):
    step: float = PCT_STEP
    min_pct: NumberRange = NumberRange(min=0, max=100)
    max_pct: NumberRange = NumberRange(min=0, max=100)
    loss_limit_pct: NumberRange = NumberRange(min=PCT_STEP, max=LOSS_LIMIT_MAX)
    profit_limit_pct: NumberRange = NumberRange(min=PCT_STEP, max=PROFIT_LIMIT_MAX)


class AllocationsOut(BaseModel):
    as_of: datetime
    base_currency: str
    equity: Money
    reserve: Money
    reserve_pct: float | None
    budget_pct: float | None
    targets_sum_pct: float  # owner targets of the trading strategies
    # What the bounds endpoint accepts, so a form mirrors the server instead of guessing.
    bounds_limits: BoundsLimits = Field(default_factory=lambda: BoundsLimits())
    rows: list[AllocationRow]
    notes: list[str] = Field(default_factory=list)


class AllocationChange(BaseModel):
    id: str
    strategy: str | None
    target_pct: float
    min_pct: float | None
    max_pct: float | None
    loss_limit_pct: float | None
    profit_limit_pct: float | None
    set_by_kind: str
    set_by: str | None
    rationale: str  # blank for a hide-amounts viewer
    effective_from: datetime
    effective_to: datetime | None
    in_force: bool


class TreemapNode(BaseModel):
    id: str
    label: str
    kind: Literal["capital", "strategy", "market", "position", "cash", "reserve"]
    weight_pct: float | None  # of equity
    value: Money
    return_pct: float | None = None  # positions: price return in the instrument currency
    children: list[TreemapNode] = Field(default_factory=list)


class InstrumentRef(BaseModel):
    id: str
    symbol: str
    exchange: str
    name: str | None
    asset_class: str
    currency: str
    is_active: bool


class InstrumentHolding(BaseModel):
    strategy: str | None
    quantity: str | None
    value_base: Money
    unrealized_base: Money


class InstrumentDetail(InstrumentRef):
    market: str
    exchange_tz: str | None
    constraints: dict[str, Any]
    last_close: Money | None
    last_bar_at: datetime | None
    holdings: list[InstrumentHolding]
    open_calls: int | None  # None without the `calls` section
    # Other rows that carry the same symbol on another exchange: pass `?exchange=`.
    alternatives: list[InstrumentRef] = Field(default_factory=list)


class BarOut(BaseModel):
    t: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None


class FillMarker(BaseModel):
    t: datetime
    side: str
    price: float
    quantity: str | None
    strategy: str | None
    fill_id: str
    order_id: str


class BarsOut(BaseModel):
    symbol: str
    exchange: str
    market: str  # the markers' fills are stamped in UTC; show them in `exchange_tz`
    exchange_tz: str | None
    currency: str
    interval: Literal["1d", "5m"]
    range: str
    bars: list[BarOut]
    markers: list[FillMarker]
    notes: list[str] = Field(default_factory=list)


# ------------------------------------------------------------------------ audit chain
class ChainRef(BaseModel):
    kind: str
    id: str


class ChainDocument(BaseModel):
    id: str
    title: str | None  # fetched text: untrusted, render as text
    url: str | None
    source: str | None
    published_at: datetime | None


class ChainClaim(BaseModel):
    id: str
    event_id: str
    document_id: str | None
    text: str  # extracted from a fetched document: untrusted, render as text
    confidence: float | None


class ChainEvent(BaseModel):
    id: str
    title: str  # untrusted, render as text
    event_type: str
    occurred_at: datetime | None
    importance: float | None
    needs_human_review: bool = False  # triage flagged a possible prompt injection (M2)


class ChainSignal(BaseModel):
    id: str
    created_at: datetime
    strategy: str | None
    symbol: str
    action: str
    strength: float | None
    horizon: str | None
    rationale: str  # blank for a hide-amounts viewer
    prediction_id: str | None
    skill_version_id: str | None


class ChainSkill(BaseModel):
    id: str
    skill: str
    version: int
    status: str


class ChainPosition(BaseModel):
    id: str
    strategy: str | None
    symbol: str
    exchange: str
    currency: str
    quantity: str | None
    avg_cost: Money


class ChainTheme(BaseModel):
    id: str
    title: str  # model-written: render as text
    status: str
    stage: str | None
    via: list[str]  # "event" and / or "prediction": how the chain reaches the theme


class ChainOwnerNote(BaseModel):
    """An owner note a model call in the chain was shown. `text` is the note's text
    (the owner's, or a model's the owner accepted): render it as text only."""

    id: str
    kind: str
    scope: str
    scope_label: str = ""
    text: str
    status: str  # as it is now: a note can have been edited or deleted since
    # When it left force, if it has: deleted_at for a deleted note, the successor's
    # creation for a replaced one.
    status_since: datetime | None = None
    run_id: str  # the agent run that saw it
    prediction_id: str | None = None


class AuditChain(BaseModel):
    """document -> claim -> event -> prediction -> signal -> decision -> order -> fill ->
    lot (-> position), through the row asked for. A hop that does not exist is an empty
    list; a hop the caller's sections do not cover is empty too and named in `withheld`."""

    start: ChainRef
    documents: list[ChainDocument] = Field(default_factory=list)
    claims: list[ChainClaim] = Field(default_factory=list)
    events: list[ChainEvent] = Field(default_factory=list)
    predictions: list[PredictionRow] = Field(default_factory=list)
    signals: list[ChainSignal] = Field(default_factory=list)
    decisions: list[DecisionRow] = Field(default_factory=list)
    orders: list[OrderRow] = Field(default_factory=list)
    fills: list[FillRow] = Field(default_factory=list)
    lots: list[LotRow] = Field(default_factory=list)
    positions: list[ChainPosition] = Field(default_factory=list)
    skill_versions: list[ChainSkill] = Field(default_factory=list)
    # Themes the chain's events belong to or its predictions were made for (P5 M2).
    themes: list[ChainTheme] = Field(default_factory=list)
    # The caller's own owner notes that the model calls behind this chain's predictions
    # were shown (P5 M4). Only the notes' owner sees them; nobody else sees that any exist.
    owner_notes: list[ChainOwnerNote] = Field(default_factory=list)
    withheld: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# ----------------------------------------------------------------------------- search
SearchKind = Literal[
    "instrument",
    "strategy",
    "agent",
    "job",
    "theme",
    "entity",
    "prediction",
    "event",
    "source",
    "report",
    # Admin only (plan §6.8), never for an invited user or while previewing one:
    "memory",
    "skill",
    "proposal",
    "audit",
]


class SearchHit(BaseModel):
    label: str
    sublabel: str = ""
    # What the palette opens: {"kind": "instrument", "id": "<uuid>"}; a theme, prediction
    # or event by its id; a source by its name; a report as "<kind>/<date>" (with
    # "?market=US" and / or "&variant=full" appended when the report has one): the path
    # after `/reports/`.
    ref: ChainRef
    # An event whose text triage flagged as a possible prompt injection (the hit's label
    # is that event's headline): mark it. Also set on an audit hit whose object is such
    # an event. False for every other kind.
    needs_human_review: bool = False
    # The label is text a model wrote (a proposal's summary, a note an agent proposed):
    # show it as such. False for a note the user wrote and for every other kind.
    model_written: bool = False
    # The row's own kind and status, as fields (the same words are in `sublabel`): for a
    # proposal `subkind` is action | param | allocation and `status` is proposed |
    # accepted | rejected | expired; for a memory `subkind` is preference | decision |
    # correction | fact and `status` is proposed | active. None for every other kind
    # (`ref.kind` stays the search kind, as for every hit).
    subkind: str | None = None
    status: str | None = None
    # When the row was written, for the kinds that are a moment: an audit row's time, a
    # proposal's creation. The screen formats it for the viewer; `sublabel` carries no
    # time for those kinds. None for every other kind.
    at: datetime | None = None


class SearchGroup(BaseModel):
    kind: SearchKind
    hits: list[SearchHit]


class SearchOut(BaseModel):
    q: str
    mode: Literal["text"] = "text"
    groups: list[SearchGroup]  # only kinds with at least one hit, in a fixed order
    searched: list[SearchKind]  # the kinds this caller's sections allowed
    notes: list[str] = Field(default_factory=list)


# ------------------------------------------------------------------- fund controls
# Stripped first, then at least three characters: "  a " is not a reason.
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ReasonBody(BaseModel):
    reason: Reason


class TargetBody(BaseModel):
    target_pct: float = Field(ge=0, le=100)
    reason: Reason


class BoundsValues(BaseModel):
    """The four owner limits of one strategy's allocation, as stored (None = not set)."""

    min_pct: float | None
    max_pct: float | None
    loss_limit_pct: float | None
    profit_limit_pct: float | None


class BoundsBody(BaseModel):
    """Admin-guarded. `expected` is what the screen showed; a mismatch is a 409. Leave
    `loss_limit_pct` / `profit_limit_pct` out to keep them, send null to clear them."""

    min_pct: float = Field(ge=0, le=100)
    max_pct: float = Field(ge=0, le=100)
    # Stored to three places; a value that rounds below 0.001 is refused (controls.py).
    loss_limit_pct: float | None = Field(default=None, gt=0, le=LOSS_LIMIT_MAX)
    profit_limit_pct: float | None = Field(default=None, gt=0, le=PROFIT_LIMIT_MAX)
    expected: BoundsValues
    confirm: str  # the strategy key, typed
    reason: Reason


class RiskLimitBody(BaseModel):
    """Admin-guarded. `value` is the number (or `{field: number}` exactly as the risk
    engine reads the key). `expected` is the number in force IN THAT SCOPE, or null when
    the scope has no row (the engine default or the global row applies)."""

    value: StrictInt | StrictFloat | dict[str, StrictInt | StrictFloat]
    portfolio_scope: Literal["global", "portfolio"]
    expected: float | None
    confirm: str  # the limit key, typed
    reason: Reason


class RiskLimitRow(BaseModel):
    id: str
    value: float | None  # None when the row lacks the field the engine reads
    raw: dict[str, Any]
    set_by_kind: str
    set_by: str | None
    set_at: datetime


class LimitOverride(BaseModel):
    strategy: str
    value: float


class RiskLimitOut(BaseModel):
    key: str
    label: str
    field: str  # the JSON field the engine reads: pct | usd | hours
    unit: Literal["pct", "usd", "hours", "flag"]
    min: float  # the band a new value must fall in; outside it the PUT is refused
    max: float
    default: float  # the engine's built-in value when no row exists
    effective: float  # what the engine uses for this portfolio right now
    source: Literal["portfolio", "global", "default"]
    global_row: RiskLimitRow | None = None
    portfolio_row: RiskLimitRow | None = None
    # True when both rows exist: the portfolio row wins and the global one has no effect
    # on this portfolio (`source` says which row is in force).
    global_shadowed: bool = False
    # Strategies whose own config replaces this limit (only `stale_data_hours` today).
    overridden_by: list[LimitOverride] = Field(default_factory=list)


class RiskLimitChange(BaseModel):
    audit_id: int
    at: datetime
    actor: str | None
    key: str
    scope: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    reason: str = ""


class RiskLimitsOut(BaseModel):
    portfolio: str
    limits: list[RiskLimitOut]
    history: list[RiskLimitChange]
    # Checks the engine runs that are NOT limits and cannot be edited anywhere.
    not_editable: list[str]


# --------------------------------------------------------------- intelligence views
# P5 M2 (plan §6.4, §6.5). Calls, themes and events belong to the shared engine: they are
# not portfolio-scoped, the section decides. Fields derived from positions (`follower_
# position`, `followed`, a theme's `positions`) are None without the `positions` section.
# Titles, summaries, claims, headlines and report bodies are fetched or model-written
# text: plain strings for a text renderer, never markup, never instructions
# (lessons/0002). `needs_human_review` marks an event the triage model flagged as a
# possible prompt injection; show it as such.
#
# Delay: a caller whose plan has `intelligence.delay_hours` > 0 reads these views as
# they stood that long ago (`access.visible_before`); `delayed_until` then says so.
class ThemeRef(BaseModel):
    id: str
    ref: str  # "T-xxxxxxxx", what the CLI and the prompts show
    title: str


class EventRef(BaseModel):
    id: str
    title: str  # untrusted
    occurred_at: datetime | None = None
    discovered_at: datetime | None = None
    importance: float | None = None
    needs_human_review: bool = False  # triage flagged a possible prompt injection


# ---- calls
class PairedDiff(BaseModel):
    """Brier of the row minus Brier of its baseline over the calls BOTH scored (same
    instrument, same horizon end). Negative = the row did better than the baseline."""

    n: int
    mean_diff: float | None
    share_negative: float | None  # share of pairs where the row beat the baseline
    ci90: list[float] | None  # percentile bootstrap of the mean difference
    paired_on: str = "instrument and horizon end"


class BaselineStat(BaseModel):
    key: str  # the baseline agent, e.g. "forecast.persistence"
    label: str
    scored: int
    hit_rate: float | None
    brier: float | None
    mean_confidence: float | None
    # "paired": `paired` holds the difference on the calls both scored, with its
    # interval. "too_few": fewer than 10 such calls; `paired` holds n and the mean
    # difference but no interval (`ci90` is null). "unpaired": no call was scored by
    # both; the two rows are only side by side and `paired` is null.
    comparison: Literal["paired", "too_few", "unpaired"]
    paired: PairedDiff | None = None


class CallEvidence(BaseModel):
    """How much evidence there is against how much the ledger says is needed."""

    ledger: str | None  # "B50"; None when no threshold is documented for this row
    scored: int  # in the unit below
    needed: int | None
    unit: Literal["scored calls", "scored sessions"]
    since: datetime | None = None  # the threshold counts calls registered from here
    ready: bool | None  # None when no threshold is documented
    text: str  # "12 of 40 scored sessions needed (ledger B52)"


class FollowedPnl(BaseModel):
    """Paper P&L of the calls `call_follower` traded for this agent (`sova calls report`)."""

    calls: int  # calls the follower evaluated
    followed: int
    open: int
    closed: int
    wins: int
    invested: Money
    net: Money  # at the simulator's fills, net of fees
    net_ref: Money  # the same trades with each entry at the first open after the call
    return_pct: float | None
    return_pct_ref: float | None


class SkillVersionRef(BaseModel):
    """One version of a skill, without its text (P5 M5)."""

    id: str
    skill: str
    version: int
    status: Literal["staged", "active", "retired", "rejected"]
    origin: str  # "seed pack (owner-curated)", "review.weekly", ...
    created_at: datetime
    promoted_at: datetime | None = None
    promoted_by: str | None = None


class ScoreboardRow(BaseModel):
    key: str  # agent key, strategy key with by=strategy, "<skill> v<n>" with by=skill_version
    is_baseline: bool = False
    baseline_of: str | None = None
    scored: int
    hit_rate: float | None
    brier: float | None
    mean_confidence: float | None
    open: int
    unscorable: int  # horizon passed and no bars to score with (status `matured`)
    other: int  # invalidated or withdrawn
    baselines: list[BaselineStat] = Field(default_factory=list)
    # None: not followed by `call_follower`, by=strategy, or no `positions` section.
    followed: FollowedPnl | None = None
    evidence: CallEvidence
    # Scored calls made with owner notes in the prompt (P5 M4, `attrs.memory_ids`), whatever
    # the `steered` filter; they are part of `scored` unless the filter leaves them out.
    steered_n: int = 0
    # by=skill_version (P5 M5, admin only): the version the calls record, and their agent.
    skill_version: SkillVersionRef | None = None
    agent: str | None = None


SteeredFilter = Literal["all", "only", "none"]


class ScoreboardOut(BaseModel):
    by: Literal["agent", "strategy", "skill_version"]
    as_of: datetime
    since: datetime | None  # calls registered from here; None = all
    market: str | None
    reference_brier: float  # 0.25: what always answering 0.5 scores
    reference_note: str
    rows: list[ScoreboardRow]  # best Brier first; rows with nothing scored last
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)
    # all: every call; only: calls made with owner notes in the prompt; none: without.
    steered: SteeredFilter = "all"


class CalibrationOut(BaseModel):
    by: Literal["agent", "strategy"]
    key: str
    since: datetime | None
    market: str | None
    scored: int
    hit_rate: float | None
    brier: float | None
    mean_confidence: float | None
    bins: list[CalibrationBin]  # reliability: mean predicted vs observed hit rate per bucket
    reference_brier: float
    delayed_until: datetime | None = None
    steered: SteeredFilter = "all"


class LedgerRow(PredictionRow):
    """One prediction of the ledger. `status` and the outcome fields are what this caller
    may see: under a plan delay a call scored inside the delay still reads `open`."""

    magnitude_min_pct: float | None = None
    magnitude_max_pct: float | None = None
    seconds_to_horizon: float | None = None  # open calls only; negative = past horizon
    scored_at: datetime | None = None
    realized_move_pct: float | None = None  # close to close over the horizon
    realized_direction: str | None = None
    # A lot opened for this call still holds units in the caller's portfolios.
    follower_position: bool | None = None
    theme: ThemeRef | None = None  # set when the theme analyst made the call
    # The owner notes the call's model was shown (`steered`), named for an admin only;
    # anyone else sees just that it was steered.
    memory_ids: list[str] = Field(default_factory=list)


class LedgerPage(BaseModel):
    items: list[LedgerRow]
    next_cursor: str | None = None  # None on the last page
    delayed_until: datetime | None = None


class Facet(BaseModel):
    """One value a filter can take: what to send, what to show, how many rows carry it."""

    key: str
    label: str
    n: int


class CallFacets(BaseModel):
    """`GET /calls/facets`: the values present in the ledger this caller may read."""

    markets: list[Facet]  # `?market=`
    agents: list[Facet]  # `?agent=`; label is the agent's name
    strategies: list[Facet]  # `?strategy=`
    statuses: list[Facet]  # `?status=`, as this caller reads them
    directions: list[Facet]  # `?direction=`
    delayed_until: datetime | None = None


class PredictionDetail(LedgerRow):
    horizon_start: datetime | None = None
    rationale: str = ""  # model-written
    falsifier: str = ""  # model-written: what would prove the call wrong
    base_rate_note: str = ""
    evidence: list[EventRef] = Field(default_factory=list)  # empty without `news`
    # p_start, p_end, return_pct, range_pct, realized_direction, hit, magnitude_in_band,
    # scored_with; or `error` for a call that could not be scored.
    outcome: dict[str, Any] = Field(default_factory=dict)
    withheld: list[str] = Field(default_factory=list)


# ---- themes
class WatchRate(BaseModel):
    """`themes.watch_hit_rates`, exactly as `sova themes show` prints it."""

    issued: int
    hit: int
    missed: int
    open: int
    rate: float | None  # hit / issued: understates while items are open
    rate_resolved: float | None  # hit / (hit + missed)


class AttentionOut(BaseModel):
    """One GDELT coverage reading. `status` is the stored one (lessons/0026): `ok`;
    `empty` (GDELT answered with no points); `throttled`; `error`; or `none` when the
    theme has never been read. Numbers are None unless `status` is `ok`."""

    status: str
    fetched_at: datetime | None = None
    fresh: bool = False  # read within the last 36 hours
    timespan: str | None = None
    coverage_pct: float | None = None  # % of the news GDELT monitored that matched
    coverage_ratio: float | None = None  # now against its trailing average
    tone: float | None = None  # about -10 .. +10
    tone_delta: float | None = None
    text: str = ""  # `format_attention`: "coverage 2.3x its 7-day average, tone 1.4 lower"
    query: str | None = None  # our own keywords


class ThemeRow(BaseModel):
    id: str
    ref: str
    title: str  # model-written
    summary: str | None  # the main cause; model-written
    stage: str | None
    status: str  # active | dormant
    first_seen_at: datetime
    last_event_at: datetime
    last_analysed_at: datetime | None
    events: int  # its own events (role `current`)
    events_72h: int
    watch: WatchRate | None  # None: no watch item yet, or withheld under a plan delay
    # Of the items `watch` counts, those written by an analysis that was shown owner notes
    # (P5 M4, `theme_watch_items.attrs.memory_ids`): a hit rate that rests on notes is not
    # the analyst's own record (lessons/0031). 0 whenever `watch` is None.
    watch_steered: int = 0
    attention: AttentionOut
    # The `news_theme_exposure` risk check's figure for this theme (the same bar as
    # `/portfolio/exposure?by=theme`). None without the `portfolio` section, for a
    # dormant theme, or when nothing is tied to it.
    exposure: ExposureBar | None = None
    open_calls: int | None = None  # None without the `calls` section
    merged_into: ThemeRef | None = None
    # True when a plan delay hides the latest analysis: summary, stage and the detail
    # lists are then empty.
    analysis_withheld: bool = False


class ThemesOut(BaseModel):
    status: Literal["active", "dormant", "all"]
    as_of: datetime
    items: list[ThemeRow]
    # How many themes matched before `limit` cut the list (P5 M7); equals `len(items)`
    # when no limit was given.
    total: int = 0
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)


class AffectedOut(BaseModel):
    symbol: str
    direction: str  # up | down | mixed
    why: str = ""  # model-written


class WatchNextOut(BaseModel):
    what: str  # model-written
    by_when: str | None = None


class HistoryLink(BaseModel):
    """An older event the analysis named as a cause or precedent, with its lesson."""

    event: EventRef
    lesson: str = ""  # model-written


class ThemeReading(BaseModel):
    """An earlier analysis of the theme, from the analyst's run record."""

    at: datetime
    title: str
    stage: str | None
    summary: str | None


class ThemePosition(BaseModel):
    symbol: str
    strategy: str | None  # None: the owner's manual bucket, or a buy not yet filled
    exposure: Money  # base currency
    link: str  # "affected" | "call" | "affected+call"
    pending: bool  # a buy order not yet filled


class ThemeDetail(ThemeRow):
    causal_chain: list[str] = Field(default_factory=list)
    affected: list[AffectedOut] = Field(default_factory=list)
    outliers: list[AffectedOut] = Field(default_factory=list)
    watch_next: list[WatchNextOut] = Field(default_factory=list)  # the latest analysis' list
    search_terms: list[str] = Field(default_factory=list)
    history: list[HistoryLink] = Field(default_factory=list)  # empty without `news`
    previous_reading: ThemeReading | None = None
    calls: list[LedgerRow] | None = None  # None without the `calls` section
    positions: list[ThemePosition] | None = None  # None without the `positions` section
    attention_series: list[AttentionOut] = Field(default_factory=list)  # oldest first
    merged_from: list[ThemeRef] = Field(default_factory=list)
    merged_at: datetime | None = None
    reactivated_at: datetime | None = None
    withheld: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ThemeEventRow(BaseModel):
    event: EventRef
    role: str  # current | antecedent
    note: str = ""  # why an antecedent matters; model-written
    event_type: str
    source_count: int  # documents behind the event
    outlets: int  # distinct outlets (`triage.outlet_counts`)
    needs_human_review: bool = False


class ThemeEventPage(BaseModel):
    items: list[ThemeEventRow]
    next_cursor: str | None = None
    delayed_until: datetime | None = None


class WatchHitOut(BaseModel):
    event: EventRef  # the matched headline: untrusted
    similarity: float  # 1 - cosine distance of the item and the event
    matched_at: datetime


class WatchItemOut(BaseModel):
    id: str
    what: str  # model-written
    by_when: str | None
    issued_at: datetime
    expires_at: datetime
    retired_at: datetime | None
    # `counts_as` is the scoring status (`themes.watch_item_status`: hit | open | miss),
    # what the hit rate counts. `status` is the same except that an open item a later
    # analysis no longer lists reads `retired` (it still scores until it expires).
    status: Literal["hit", "open", "miss", "retired"]
    counts_as: Literal["hit", "open", "miss"]
    hits: list[WatchHitOut] = Field(default_factory=list)  # best similarity first
    # The analysis that wrote the item was shown owner notes; which ones, for an admin only.
    steered: bool = False
    memory_ids: list[str] = Field(default_factory=list)


class ThemeWatchOut(BaseModel):
    theme: ThemeRef
    as_of: datetime
    rate: WatchRate | None
    # Of the items `rate` counts, those written by an analysis that was shown owner notes
    # (see `ThemeRow.watch_steered`). 0 whenever `rate` is None.
    steered: int = 0
    items: list[WatchItemOut]  # newest first
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)


class DuplicateSide(BaseModel):
    theme: ThemeRef
    stage: str | None
    events: int
    first_seen_at: datetime
    last_event_at: datetime
    open_calls: int


class MergeCheck(BaseModel):
    """Whether one direction of a merge would be accepted by `POST /themes/merge`."""

    allowed: bool
    blocked_by: str | None = None  # why not, in the words the 409 uses
    drop_open_calls: int  # stay under the dropped theme's id and keep scoring
    drop_linked_positions: int  # open lots bought for the dropped theme's calls
    drop_pending_buys: int  # buy orders not yet filled for them


class ThemeDuplicate(BaseModel):
    similarity: float  # cosine of the two centroids
    a: DuplicateSide
    b: DuplicateSide
    merge_keep_a: MergeCheck  # keep `a`, retire `b` into it
    merge_keep_b: MergeCheck  # keep `b`, retire `a` into it


class ThemeDuplicatesOut(BaseModel):
    min_similarity: float
    pairs: list[ThemeDuplicate]  # closest first


class ThemeMergeBody(BaseModel):
    keep: str  # theme id that stays
    drop: str  # theme id retired into it
    reason: Reason


# ---- news
class SwarmNote(BaseModel):
    """What the research queue did with a triaged event.

    - `opened`: a swarm claimed it.
    - `queued`: waiting for a swarm slot.
    - `skipped`: queued, then dropped (`reason`: it expired, or it repeats a storyline
      researched in the last day).
    - `not_queued`: triage did not queue it (`reason`: importance or market relevance
      below the bar).
    - `none`: not triaged, so the question has not come up.
    """

    state: Literal["opened", "queued", "skipped", "not_queued", "none"]
    reason: str = ""
    priority: float | None = None  # importance x market relevance, with the boosts
    at: datetime | None = None  # when it was claimed, skipped or queued
    watch_boosted: bool = False  # its queue priority was raised by a theme watch hit
    same_story_as: str | None = None  # event id


class WatchHitRef(BaseModel):
    theme: ThemeRef | None
    watch_item_id: str
    similarity: float


class EventRow(BaseModel):
    id: str
    title: str  # untrusted
    summary: str | None  # untrusted
    occurred_at: datetime | None
    discovered_at: datetime
    triaged: bool
    triaged_at: datetime | None
    importance: float | None
    market_relevance: float | None
    prescore: float | None  # the cheap pre-score that ranked it for triage
    event_type: str
    horizon: str | None
    tags: list[str]
    country: str | None  # ISO code from `geo.country`
    symbols: list[str]  # triage's affected symbols
    affected_entities: list[str]  # triage's affected entities, as the model wrote them
    why: str = ""  # triage's one-line reason; model-written
    source: str | None  # the feed that first carried it
    source_count: int  # documents behind it, collapsed duplicates included
    outlets: int  # distinct outlets (`triage.outlet_counts`)
    sources: list[str]  # names of the feeds behind its documents
    theme: ThemeRef | None
    swarm: SwarmNote
    watch_hit: WatchHitRef | None = None  # it matched a theme's watch item
    needs_human_review: bool = False  # triage flagged a possible prompt injection
    duplicates: int = 0  # near-identical events folded into this one


class EventPage(BaseModel):
    items: list[EventRow]
    next_cursor: str | None = None
    delayed_until: datetime | None = None


class EventFacets(BaseModel):
    """`GET /events/facets`: what the stream's filters can take, counted over the last
    `window_days` of the stream (ingested events, folded copies left out)."""

    window_days: int
    sources: list[Facet]  # `?source=`: the feed that first carried the event
    types: list[Facet]  # `?type=`: top-level families ("macro" matches macro.*)
    countries: list[Facet]  # `?country=`
    delayed_until: datetime | None = None


class EventDocument(BaseModel):
    id: str
    source: str | None
    url: str | None  # plain text: never fetched, never rendered as a live link by us
    title: str | None  # untrusted
    published_at: datetime | None
    fetched_at: datetime


class EventEntityOut(BaseModel):
    id: str
    name: str
    kind: str
    role: str


class EventDetail(EventRow):
    duplicate_of: str | None = None  # this event was folded into that one
    documents: list[EventDocument] = Field(default_factory=list)
    claims: list[ChainClaim] = Field(default_factory=list)
    entities: list[EventEntityOut] = Field(default_factory=list)  # linked in the graph
    predictions: list[PredictionRow] | None = None  # None without the `calls` section
    themes: list[ThemeRef] | None = None  # None without the `themes` section
    edges: int = 0  # graph edges that start or end on this event
    notes: list[str] = Field(default_factory=list)


class TickerItem(BaseModel):
    id: str
    title: str  # untrusted
    importance: float
    triaged_at: datetime
    theme: ThemeRef | None
    symbols: list[str]
    needs_human_review: bool = False


class TickerOut(BaseModel):
    floor: float  # SOVA_NEWS_TICKER_MIN_IMPORTANCE
    items: list[TickerItem]  # newest first
    delayed_until: datetime | None = None


class SourceStats(BaseModel):
    fetched: int | None = None
    new_events: int | None = None
    new_documents: int | None = None
    duplicates: int | None = None
    linked_instruments: int | None = None
    errors: int | None = None


class SourceRow(BaseModel):
    name: str
    kind: str
    active: bool
    reliability: float
    tags: list[str] = Field(default_factory=list)
    last_fetch_at: datetime | None
    last_stats: SourceStats | None
    last_skip: str | None  # why the last poll was skipped (not entitled, quota)
    last_skip_at: datetime | None
    last_error: str | None  # first line, addresses and keys removed
    last_error_at: datetime | None
    events_24h: int
    events_7d: int
    events_30d: int
    triaged_30d: int
    high_30d: int  # triaged at or above `high_importance`
    high_share_30d: float | None  # high_30d / triaged_30d
    # Request budgets live in the worker's memory and are not stored: always None today.
    rate_budget: dict[str, Any] | None = None


class SourcesOut(BaseModel):
    as_of: datetime
    high_importance: float  # 0.6: the importance at which triage queues a swarm
    items: list[SourceRow]
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)


# ---- reports
class ReportEntry(BaseModel):
    # "<kind>/<date>" plus "?market=" / "&variant=" when set: the path after `/reports/`.
    id: str
    kind: str  # macro_event | weekly_review | a `kind` of a strategy.yaml
    date: str  # YYYY-MM-DD
    market: str | None = None
    # A second file for the same kind and date (a re-run with other settings, a longer
    # version); None for the report the schedule writes.
    variant: str | None = None
    title: str  # the report's first heading
    strategy: str | None
    size_bytes: int
    modified_at: datetime
    # Over the size the API will send: listed so it is not a mystery, but not openable
    # (`GET /reports/...` answers 413) and skipped by previous / next.
    too_large: bool = False


class ReportKind(BaseModel):
    kind: str
    count: int
    latest_date: str
    strategy: str | None


class ReportIndex(BaseModel):
    kinds: list[ReportKind]  # every kind this caller may read, before the `kind` filter
    items: list[ReportEntry]  # newest first


class ReportOut(ReportEntry):
    markdown: str  # quotes untrusted headlines: render through the sanitising viewer
    previous_date: str | None  # the same kind (and market) before this one
    next_date: str | None
    # The writer's own "what changed since the last report" lines, when it writes them
    # (`changes_heading` in strategy.yaml). Plain text lines.
    changes: list[str] = Field(default_factory=list)
    changes_from: str | None = None  # the heading the lines were taken from


# ------------------------------------------------------------- chat (P5 M3, plan §8)
class ChatRef(BaseModel):
    """A row an answer or a tool result points at. `n` is its number in the session: the
    answer text cites it as `[n]`. `label` can be a headline: render it as untrusted
    text. `flagged` marks an event triage flagged as a possible prompt injection."""

    n: int | None = None
    kind: str
    id: str
    label: str = ""
    untrusted: bool = False
    flagged: bool = False


class ChatToolCall(BaseModel):
    """What a tool call did, in short. Never the tool's raw output."""

    id: str
    name: str
    tier: Literal["read", "propose", "launch"]
    args: str = ""  # a one-line summary of the arguments
    ok: bool = True
    summary: str = ""
    refs: list[ChatRef] = Field(default_factory=list)
    truncated: bool = False
    ms: int = 0


class ChatMessageOut(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    status: Literal["running", "complete", "cancelled", "error"]
    created_at: datetime
    refs: list[ChatRef] = Field(default_factory=list)  # the rows the answer cites
    tool_calls: list[ChatToolCall] = Field(default_factory=list)
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    agent_run_id: str | None = None
    # The owner notes (memory ids) the turn's model calls were shown (P5 M4).
    memory_ids: list[str] = Field(default_factory=list)
    # P5 M7. `heartbeat_at`: the last proof of life the process running this reply wrote
    # (None before the first one and for a reply that never ran long enough). `alive`:
    # for a `running` reply, True while the server would still refuse a new message
    # because of it and False once the next message would close it as abandoned (the
    # same rule, `sova.chat.sessions.alive`); always False for any other status. The
    # screen shows "still writing" from this and never works out a cut-off itself.
    heartbeat_at: datetime | None = None
    alive: bool = False


class ChatSessionRename(BaseModel):
    """`PATCH /chat/sessions/{id}`. Plain text: whitespace is collapsed and control and
    direction characters are removed before the length is checked (1..120)."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=2000)


class ChatPendingLaunch(BaseModel):
    """A launch the agent asked for. It runs only if the user's next message carries
    `confirm_launch` with this token."""

    token: str
    tool: str
    summary: str
    event_id: str | None = None
    created_at: datetime
    # True when the event it refers to carries the injection flag (its title, shown in
    # `summary`, may be a planted instruction). None on a request stored before this field.
    flagged: bool | None = None


class ChatSessionOut(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
    actions_enabled: bool
    messages: int = 0
    pending_launch: ChatPendingLaunch | None = None


class ChatSessionDetail(ChatSessionOut):
    items: list[ChatMessageOut] = Field(default_factory=list)  # oldest first
    truncated: bool = False  # older messages exist than the ones returned


class ChatSessionCreate(BaseModel):
    title: str = Field(default="", max_length=200)
    # False: this conversation can read but never draft a proposal or ask for a launch.
    actions_enabled: bool = True


class ChatContextRef(BaseModel):
    kind: str = Field(max_length=40)
    id: str = Field(max_length=100)


class ChatContext(BaseModel):
    """What the user is looking at: the dashboard route and the rows on screen."""

    route: str = Field(default="", max_length=300)
    refs: list[ChatContextRef] = Field(default_factory=list, max_length=20)


class ChatMessageBody(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    context: ChatContext | None = None
    # The token of the session's pending launch: the user's explicit "yes, run it".
    confirm_launch: str | None = Field(default=None, max_length=100)


class ChatUsage(BaseModel):
    """Chat spend for this user. Amounts are model costs in USD (list prices), not
    portfolio amounts. `month_allowance_usd` None = no monthly limit."""

    month_since: datetime
    month_spent_usd: float
    month_allowance_usd: float | None
    month_remaining_usd: float | None
    month_turns: int
    # All of Sova's model spend today and the daily budget that caps it (0 = none). The
    # system's figures: an admin gets them, everyone else gets null.
    today_spent_usd: float | None
    daily_budget_usd: float | None
    daily_hard_stop: bool | None
    available: bool  # False when the next message would be refused
    reason: str = ""  # why not, in plain words
    reason_code: Literal[
        "", "no_chat", "preview", "daily_budget", "monthly_allowance", "no_allowance"
    ] = ""
    model: str | None = None
    key_source: Literal["sova", "user"] = "sova"
    byo_key_allowed: bool = False


# The server-sent events of POST /chat/sessions/{id}/messages, in the order they can
# arrive. Each is one SSE message: `event: <name>` and `data: <the model below as JSON>`.
class ChatTextEvent(BaseModel):
    delta: str


class ChatToolCallEvent(BaseModel):
    id: str
    name: str
    tier: Literal["read", "propose", "launch"]
    args: str = ""


class ChatToolResultEvent(BaseModel):
    id: str
    name: str
    ok: bool
    summary: str = ""
    refs: list[ChatRef] = Field(default_factory=list)
    truncated: bool = False
    ms: int = 0


class ChatCitationEvent(BaseModel):
    refs: list[ChatRef]  # the rows the finished answer cites, by [n]


class ChatProposalEvent(BaseModel):
    """`kind=action`: a drafted owner action (`proposal_id`, `GET /proposals`).
    `kind=memory`: a proposed note (`proposal_id` is the memory id, `GET /memories`;
    `action` is the note's kind). `summary` is our own words, never the note's text."""

    proposal_id: str
    action: str
    summary: str
    status: str
    kind: Literal["action", "memory"] = "action"


class ChatLaunchEvent(BaseModel):
    """`needs_confirmation`: send the next message with `confirm_launch = token`.
    `queued`: `run_id` is the research run (`GET /research/runs/{id}`).
    `refused`: the confirmed launch was not queued (`summary` says why), or the message
    carried a `confirm_launch` that matches no pending request. `expired`: the request
    was confirmed after its 30 minutes. Nothing is queued in either case."""

    status: Literal["needs_confirmation", "queued", "refused", "expired"]
    summary: str = ""
    token: str | None = None
    run_id: str | None = None
    event_id: str | None = None
    # True when the event carries the injection flag; None when not known.
    flagged: bool | None = None


class ChatUsageEvent(BaseModel):
    tokens_in: int
    tokens_out: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float
    model: str | None = None
    estimated: bool = False  # a call stopped mid-stream is metered from what was seen
    month_spent_usd: float
    month_allowance_usd: float | None = None
    month_remaining_usd: float | None = None
    # The owner notes (memory ids) this turn's model calls were shown (P5 M4).
    memory_ids: list[str] = Field(default_factory=list)


class ChatErrorEvent(BaseModel):
    code: str
    message: str


class ChatDoneEvent(BaseModel):
    session_id: str
    user_message_id: str
    message_id: str  # the assistant message
    status: Literal["complete", "cancelled", "error"]
    stop_reason: str = ""
    agent_run_id: str | None = None


class ChatStreamEvents(BaseModel):
    """Not a payload: the event names of the chat stream and the model each carries."""

    text: ChatTextEvent | None = None
    tool_call: ChatToolCallEvent | None = None
    tool_result: ChatToolResultEvent | None = None
    citation: ChatCitationEvent | None = None
    proposal: ChatProposalEvent | None = None
    launch: ChatLaunchEvent | None = None
    usage: ChatUsageEvent | None = None
    error: ChatErrorEvent | None = None
    done: ChatDoneEvent | None = None


# ---- proposals and research
ProposalAction = Literal["pause", "resume", "flatten", "set_target", "theme_merge"]


class ProposalOut(BaseModel):
    id: str
    kind: Literal["action", "param", "allocation"]
    action: str  # payload.action: pause | resume | flatten | set_target | theme_merge
    # Computed from the payload that would run, on every read; a theme merge names both
    # themes by title (model-written: render as untrusted text).
    summary: str
    # What it acts on: a strategy (id = key), or the two themes of a merge with their
    # current titles ("keep: ...", "drop: ...").
    targets: list[ChatRef] = Field(default_factory=list)
    reason: str  # the agent's reason; model-written
    evidence: list[ChatRef] = Field(default_factory=list)
    status: Literal["proposed", "accepted", "rejected", "expired"]
    request: dict[str, Any]  # {method, path, body}: what accepting will send, less the reason
    expected: dict[str, Any]  # the state it was drafted against
    # Open proposals only: has that state moved? Accepting a stale one is refused (409).
    stale: bool | None = None
    stale_detail: str = ""
    created_at: datetime
    created_by_kind: str
    created_by_id: str | None = None
    chat_session_id: str | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    decision_reason: str | None = None
    audit_id: int | None = None  # the audit row of the action it became
    # Kinds `param` and `allocation` (P5 M5): what the weekly review measured and wrote.
    review: ReviewProposalDetail | None = None


class ProposalsOut(BaseModel):
    items: list[ProposalOut]
    open: int  # proposals awaiting a decision, whatever the filter


class ResearchRunBody(BaseModel):
    """Queue research for the worker. `swarm`: a research swarm on one stored event."""

    kind: Literal["swarm"] = "swarm"
    event_id: str = Field(max_length=60)
    reason: Reason


class ResearchRunOut(BaseModel):
    id: str
    kind: Literal["swarm"]
    state: Literal["queued", "opened", "skipped"]
    detail: str = ""
    event_id: str
    event_title: str  # untrusted
    needs_human_review: bool = False
    priority: float | None = None
    requested_by: str | None = None
    requested_via: str | None = None
    queued_at: datetime
    claimed_at: datetime | None = None
    swarm_run_id: str | None = None  # the orchestrator's agent run, once it started
    swarm_status: str | None = None
    predictions: list[str] = Field(default_factory=list)


class ChatCancelOut(BaseModel):
    ok: bool = True
    running: bool  # False: no reply was being written, so there was nothing to stop


class ChatToolInfo(BaseModel):
    """A tool this caller's chat can use (what the dock lists under "what can I ask")."""

    name: str
    tier: Literal["read", "propose", "launch"]
    description: str
    untrusted_output: bool = False


# ------------------------------------------------------- owner memory (P5 M4, plan §10)
MemoryKind = Literal["preference", "decision", "correction", "fact"]
MemoryStatus = Literal["proposed", "active", "superseded", "deleted", "rejected"]
MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
OptionalReason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class MemoryOut(BaseModel):
    """One note. `text` may be model-written (`created_by_kind = agent`): render it, the
    reason and the evidence labels as text only."""

    id: str
    kind: MemoryKind
    scope: str
    scope_label: str
    text: str
    status: MemoryStatus
    created_at: datetime
    created_by_kind: Literal["user", "agent"]
    created_by_id: str | None = None
    created_via: str
    chat_session_id: str | None = None  # the conversation that proposed it
    reason: str = ""
    evidence: list[ChatRef] = Field(default_factory=list)
    decided_at: datetime | None = None
    decided_by: str | None = None
    decision_reason: str | None = None
    deleted_at: datetime | None = None
    supersedes_id: str | None = None
    superseded_by_id: str | None = None
    # Non-empty: the content rule refuses this text as it stands now, and no agent is
    # shown it (the rule can be stricter than when the note was written).
    refused: str = ""
    audit_ids: list[int] = Field(default_factory=list)


class MemoriesOut(BaseModel):
    items: list[MemoryOut]
    counts: dict[str, int]  # the caller's notes by status, whatever the filter
    open: int  # proposed notes waiting for a decision
    block_max_chars: int  # the most of the newest notes an agent is shown at once
    read_only: bool = False  # an admin previewing someone: nothing here can be changed


class MemoryCounts(BaseModel):
    counts: dict[str, int]  # the caller's notes by status
    open: int  # proposed notes waiting for a decision


class MemoryScope(BaseModel):
    """Who a note can be for: `all`, `chat`, or one agent that reads notes."""

    key: str
    label: str
    kind: Literal["all", "chat", "agent", "strategy"]
    description: str


class MemoryCreate(BaseModel):
    """`scope` defaults to `chat`: a note for `all` or a named agent reaches calls that
    are scored, so that is an explicit choice."""

    kind: MemoryKind
    scope: str = Field(default="chat", min_length=1, max_length=100)
    text: MemoryText
    reason: OptionalReason = ""


class MemoryEdit(BaseModel):
    """An edit is a new note that supersedes this one; omitted fields keep their value."""

    text: MemoryText
    kind: MemoryKind | None = None
    scope: str | None = Field(default=None, min_length=1, max_length=100)
    reason: OptionalReason = ""


class MemoryAccept(BaseModel):
    """Accept a proposed note as it is, or with an edited text, kind or scope: an edit
    makes a new active note written by the user, superseding the proposal."""

    reason: Reason
    text: MemoryText | None = None
    kind: MemoryKind | None = None
    scope: str | None = Field(default=None, min_length=1, max_length=100)


class MemoryReason(BaseModel):
    reason: OptionalReason = ""


# ------------------------------------------------------------- self-improvement (P5 M5)
class FactBlock(BaseModel):
    """A figure set Sova's code computed for the weekly review, cited by its key."""

    key: str
    label: str
    figures: dict[str, Any] = Field(default_factory=dict)


class ReviewModelText(BaseModel):
    """What the reviewer model wrote. UNTRUSTED: render as plain text."""

    problem: str = ""
    change: str = ""
    expected_effect: str = ""
    rationale: str = ""


class BacktestFigures(BaseModel):
    total_return_pct: float | None = None
    sharpe: float | None = None
    max_drawdown_pct: float | None = None
    trades: int | None = None
    sessions: int | None = None
    sharpe_vs_buy_hold: float | None = None
    status: str | None = None
    gate_reasons: list[str] = Field(default_factory=list)
    error: str | None = None


class EvalWindow(BaseModel):
    label: Literal["full", "earlier", "later"]  # the whole window and its two halves
    start: str
    end: str
    current: BacktestFigures | None = None
    proposed: BacktestFigures | None = None
    # better | worse | noise (within one standard error) | stops (the proposed value makes
    # no trade) | idle (the value in force makes none) | idle_both | degraded | error
    comparison: str | None = None
    sharpe_margin: float | None = None  # one standard error of the annualised Sharpe


class ParamEvaluation(BaseModel):
    """The backtest of the value in force against the proposed one, on one window and on
    its earlier and later halves (review_eval.py; a split, not a walk-forward). `evaluated`
    false: nothing was measured, `reason`."""

    evaluated: bool
    reason: str = ""
    windows: list[EvalWindow] = Field(default_factory=list)
    verdict: str = ""
    method: str = ""
    evidence: bool = False  # better on the whole window and both halves, beyond the noise


class ParamBounds(BaseModel):
    lo: float
    hi: float
    kind: Literal["int", "float"]
    source: str = ""


class ReviewProposalDetail(BaseModel):
    """`payload.review` of a `param` or `allocation` proposal."""

    run_id: str | None = None
    strategy: str
    key: str | None = None  # param
    current: float | None = None  # param: the value in force when drafted
    proposed: float | None = None  # param
    bounds: ParamBounds | None = None  # param
    direction: Literal["increase", "decrease"] | None = None  # allocation
    figures: dict[str, Any] = Field(default_factory=dict)  # allocation: the allocator's inputs
    bar: dict[str, float] = Field(default_factory=dict)  # allocation: the evidence bar
    model: ReviewModelText = Field(default_factory=ReviewModelText)
    facts: list[FactBlock] = Field(default_factory=list)
    evaluation: ParamEvaluation | None = None  # param
    judge: str = ""


class ParamExpected(BaseModel):
    value: float | None  # the value in force the screen showed (None = not set)


class ProposalAccept(BaseModel):
    """Accept a proposal. `expected` is required for a `param` proposal: the value in
    force the screen showed when the dialog opened (a mismatch is 409, lessons/0028)."""

    reason: Reason
    expected: ParamExpected | None = None


class TrialFigures(BaseModel):
    """A skill version's calls since it was activated against the previous version's last
    `previous_last` scored calls. `ready` once `judge_after` are scored."""

    agent: str | None
    started_at: datetime | None
    scored: int
    open: int
    brier: float | None
    hit_rate: float | None
    steered: int = 0  # of `scored`, calls made with owner notes in the prompt
    # New Brier minus the previous version's, and its 90 % interval: paired on the same
    # instrument and horizon end when 10+ calls pair, else two means from different periods.
    diff: float | None = None
    ci90: list[float] | None = None
    paired: bool = False
    previous_version: int | None
    previous_scored: int
    previous_brier: float | None
    previous_hit_rate: float | None
    judge_after: int
    previous_last: int
    ready: bool
    line: str


class SkillRow(BaseModel):
    key: str
    name: str
    agent: str | None  # the agent whose scored calls record this skill's version
    reviewable: bool  # the weekly review may draft versions of it
    why_not: str = ""  # why not, when it may not
    active: SkillVersionRef | None
    staged: int
    versions: int
    trial: TrialFigures | None = None  # the active version, when the owner chose it


class SkillsOut(BaseModel):
    items: list[SkillRow]
    staged: int  # versions waiting for the owner, all skills


class SkillVersionRow(SkillVersionRef):
    chars: int
    model_written: bool  # drafted by the reviewer: its text is untrusted
    evaluated: bool | None = None
    scored: int = 0  # scored calls that record this version
    brier: float | None = None
    hit_rate: float | None = None
    open: int = 0


class SkillVersionsOut(BaseModel):
    key: str
    agent: str | None
    reviewable: bool
    items: list[SkillVersionRow]


class DiffSegment(BaseModel):
    """Part of a changed line: `changed` against its paired line. `text` makes the hidden
    visible: whitespace at the end of the line as ·, any character outside printable ASCII
    as ⟨U+XXXX⟩."""

    text: str
    changed: bool


class DiffLine(BaseModel):
    kind: Literal["hunk", "context", "add", "del"]
    text: str  # the line as stored
    segments: list[DiffSegment] = Field(default_factory=list)  # add / del lines only


class SkillEvaluation(BaseModel):
    """`skill_versions.evaluation`. `model` is the reviewer's text (untrusted)."""

    origin: str = ""
    review_run_id: str | None = None
    agent: str | None = None
    parent_version: int | None = None
    model: ReviewModelText = Field(default_factory=ReviewModelText)
    facts: list[FactBlock] = Field(default_factory=list)
    refs: list[ChatRef] = Field(default_factory=list)
    judge: str = ""
    evaluated: bool | None = None
    evaluation_note: str = ""
    held_back: str = ""  # a seed version staged because the owner chose the active one


class SkillVersionDetail(BaseModel):
    id: str
    skill: str
    agent: str | None
    version: int
    status: Literal["staged", "active", "retired", "rejected"]
    origin: str
    model_written: bool  # the text is the reviewer's: render it as untrusted text
    content: str
    chars: int
    parent_version: int | None
    active: SkillVersionRef | None  # the version in force now: the diff is against it
    diff: list[DiffLine]
    diff_added: int
    diff_removed: int
    evaluation: SkillEvaluation
    # Why the policy would refuse this text against the active one now (staged only).
    problems: list[str] = Field(default_factory=list)
    trial: TrialFigures | None = None
    created_at: datetime
    promoted_at: datetime | None = None
    promoted_by: str | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    decision_reason: str | None = None
    can_activate: bool
    needs_unevaluated_ack: bool  # activating it requires the "no measured comparison" tick
    why_not: str = ""


class SkillActivateBody(BaseModel):
    """Activate a staged version, or roll back to a retired one. `expected_active_id` is
    the version in force the screen showed (null = none); a mismatch is 409."""

    reason: Reason
    expected_active_id: str | None
    unevaluated_ack: bool = False


class ReviewInbox(BaseModel):
    """Everything waiting for the owner's yes or no, per queue."""

    action_proposals: int
    notes: int
    skill_versions: int
    param_proposals: int
    allocation_proposals: int
    total: int


class ReviewRefusal(BaseModel):
    """A draft the policy refused. `target` is the skill, strategy or key AS THE MODEL NAMED
    IT and `why` may quote it: render both as untrusted text."""

    area: str  # skill | param | allocation
    target: str
    why: str


class ReviewRunOut(BaseModel):
    run_id: str
    trigger: str
    status: str
    dry_run: bool
    started_at: datetime
    finished_at: datetime | None = None
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    estimate_usd: float | None = None
    summary: str = ""  # the reviewer's words: untrusted
    skill_versions: list[str] = Field(default_factory=list)  # ids written
    proposals: list[str] = Field(default_factory=list)  # ids written
    would: dict[str, int] = Field(default_factory=dict)  # a dry run: what it would write
    refused: list[ReviewRefusal] = Field(default_factory=list)
    left_out: list[str] = Field(default_factory=list)
    skipped: str | None = None
    error: str | None = None


class ReviewRunsOut(BaseModel):
    items: list[ReviewRunOut]
    schedule: str  # the cron string
    next_run: datetime | None = None  # in a worker built from this code


# ProposalOut names ReviewProposalDetail, which is defined after it.
ProposalOut.model_rebuild()


# ------------------------------------------------------------- graph and map (P5 M6)
GraphNodeType = Literal["event", "entity", "theme", "prediction"]


class GraphNode(BaseModel):
    """One node of an ego network. `label` is fetched text for an event (its headline) and
    model-written for a theme (its title): plain text, never markup. A prediction's label
    is built here from its symbol, direction and confidence, not its claim."""

    key: str  # "<type>:<id>", unique in the response; edges name nodes by it
    type: GraphNodeType
    id: str
    label: str
    label_truncated: bool = False
    hop: int  # 0 is the start node
    importance: float | None = None  # triage's, for an event the caller may see triaged
    time: datetime | None = (
        None  # event: occurred (else found); theme: first seen; call: registered
    )
    country: str | None = None  # ISO alpha-2: where an event happened; a country entity's code
    kind: str | None = None  # event type, entity kind, theme status, call direction
    status: str | None = None  # a call's status as the caller may read it; a theme's stage
    symbols: list[str] = Field(default_factory=list)  # an entity's tickers; a call's instrument
    detail: str = ""  # one line of facts, ours
    degree: int = 0  # edges of this node in this response
    duplicates: int = 0  # near-identical events folded into this one (hidden unless asked)
    duplicate_of: str | None = None  # this event is a folded copy of that one
    needs_human_review: bool = False  # triage flagged the event's text (lessons/0029)


class GraphEdge(BaseModel):
    """A stored `edges` row, or a link derived from another table (`origin`). `system`
    edges were computed by code; any other `created_by_kind` was inferred by a model."""

    id: str
    source: str  # node key
    target: str  # node key
    relation: str
    origin: str  # "edges", or the table a derived link comes from
    weight: float | None = None  # stored edges only; a derived link has none
    created_by_kind: str
    created_by_id: str | None = None
    inferred: bool  # created_by_kind != "system"
    rationale: str = ""  # model-written: untrusted, capped
    rationale_truncated: bool = False
    # Triage flagged the text of an event at either end (lessons/0029): the rationale is
    # model text about that event, so it is marked like the headline.
    flagged: bool = False
    provenance: str | None = None  # the edge's own label: INFERRED, EXTRACTED, AMBIGUOUS
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    created_at: datetime | None = None


class GraphRelationOut(BaseModel):
    key: str
    label: str  # how the relation reads between two nodes
    origin: str  # "edges" or the table it is derived from
    computed: bool | None = None  # derived links have one maker; stored relations have both
    count: int = 0  # edges of this relation in this response


class GraphTruncation(BaseModel):
    nodes: int = 0  # nodes that matched and were read but did not fit the node cap
    edges: int = 0  # edges that matched and were read but did not fit
    unread: int = 0  # more links of the busiest nodes that were not read at all (upper bound)


class GraphWithheld(BaseModel):
    """Links to nodes of a kind the caller's sections do not cover: dropped, counted."""

    nodes: dict[str, int] = Field(default_factory=dict)  # by node type
    edges: int = 0
    sections: list[str] = Field(default_factory=list)  # what would show them


class GraphNeighborhood(BaseModel):
    start: str  # node key of the start node
    start_resolved_from: str | None = None  # a folded copy was asked for: its canonical event
    hops: int
    relations: list[str]  # the relations that were followed
    since: datetime | None = None
    until: datetime | None = None
    include_duplicates: bool = False
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    relation_catalog: list[GraphRelationOut]
    node_cap: int
    edge_cap: int
    truncated: GraphTruncation
    withheld: GraphWithheld
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)


class GraphSearchGroup(BaseModel):
    kind: GraphNodeType
    hits: list[SearchHit]


class GraphSearchOut(BaseModel):
    q: str
    groups: list[GraphSearchGroup]
    searched: list[GraphNodeType]  # the node types this caller's sections allowed
    notes: list[str] = Field(default_factory=list)


class CountryRef(BaseModel):
    """A country as the map joins it: ISO alpha-2 (what events store), alpha-3 and the
    numeric code (the bundled TopoJSON's feature id)."""

    code: str
    iso3: str
    numeric: str
    name: str


class MapCountryEvents(CountryRef):
    events: int  # events located there in the window
    triaged: int  # of them, triaged (with an importance the caller may see)
    score: float  # sum of those importances: the heat
    share: float  # events / every event with a country in the window
    top: list[EventRef]  # up to three, most important first; titles untrusted


class MapUnmapped(BaseModel):
    code: str
    events: int
    why: str


class MapCoverage(BaseModel):
    events: int  # every event in the window and filters
    with_country: int
    without_country: int
    share_with_country: float
    unmapped: list[MapUnmapped] = Field(default_factory=list)  # codes no map country has
    note: str


class MapEventsOut(BaseModel):
    since: datetime
    until: datetime
    countries: list[MapCountryEvents]
    coverage: MapCoverage
    max_score: float
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)


class MarketReference(BaseModel):
    symbol: str
    name: str | None = None
    basis: str  # what the return is measured in
    source: str  # why this instrument stands for the country


class MapCountryMarket(CountryRef):
    reference: MarketReference
    return_pct: float | None = None  # None: not enough stored bars
    as_of: datetime | None = None  # the last bar used
    from_bar: datetime | None = None  # the bar `window` sessions earlier
    sessions: int = 0
    stale: bool = False  # the last bar is older than the staleness bound
    missing: str | None = None  # why there is no value


class MapCurrencyMove(BaseModel):
    currency: str
    name: str
    symbol: str  # the stored pair
    countries: list[str]  # ISO alpha-2 that use it (euro: the euro area)
    return_pct: float | None = None  # the currency's change against USD (USD: its index)
    as_of: datetime | None = None
    from_bar: datetime | None = None
    stale: bool = False
    missing: str | None = None
    note: str = ""


class MapMarketsOut(BaseModel):
    window: Literal["1d", "5d", "20d"]
    sessions: int
    countries: list[MapCountryMarket]  # every country in the reference table, measured or not
    currencies: list[MapCurrencyMove]
    without_reference: list[CountryRef]  # countries with events but no reference instrument
    notes: list[str] = Field(default_factory=list)


class MapCountryTouch(CountryRef):
    located: int  # the theme's events that happened there
    mentioned: int  # the theme's events that name the country (links or inferred edges)


class MapLink(BaseModel):
    """A stored link between two countries that the theme's events or their research
    carry. Influence, as a model or code read it; never a measured flow of money."""

    id: str  # the edges row
    source: str  # ISO alpha-2
    target: str
    relation: str
    kind: Literal["inferred", "computed"]
    created_by_kind: str
    created_by_id: str | None = None
    via: Literal["event", "entity"]  # an event located in `source`, or a country entity
    event_id: str | None = None  # the theme's event behind it
    weight: float | None = None
    rationale: str = ""  # model-written: untrusted, capped
    rationale_truncated: bool = False
    # Triage flagged the text of the event behind this link (lessons/0029).
    flagged: bool = False
    created_at: datetime | None = None


class MapLinksOut(BaseModel):
    theme: ThemeRef
    countries: list[MapCountryTouch]
    links: list[MapLink]
    unmapped: list[MapUnmapped] = Field(default_factory=list)
    delayed_until: datetime | None = None
    notes: list[str] = Field(default_factory=list)


# ------------------------------------------------------------------ operations (P5 M7)
# Admin only, read only (plan §5 "Operations", §6.5). Error texts, audit values and doctor
# details can quote fetched text (a feed's error page, a headline inside an exception):
# they are plain strings for a text renderer, never markup and never instructions.
class OpsJobRun(BaseModel):
    run_id: str
    agent: str  # the `agents.key` the run is recorded under
    trigger: str
    status: str  # running | succeeded | failed
    started_at: datetime
    finished_at: datetime | None = None
    seconds: float | None = None
    error: str = ""  # first 500 characters; may quote fetched text
    # Why the job did nothing, when its output says so in words (`output.skipped` as a
    # string). A job that ran and passed over some items stores a NUMBER there instead:
    # that is `skipped_count`, and is not a skip of the job.
    skipped: str = ""
    skipped_count: int | None = None
    cost_usd: float | None = None


class OpsJob(BaseModel):
    key: str  # the scheduler's job key
    title: str = ""  # what a strategy's own job does, in its folder's words
    schedule: str  # crontab, UTC, standard weekday numbering (0/7 = Sunday)
    # The agent keys its runs are recorded under: usually the job key itself; several
    # for `intelligence.pass` (one run per step).
    agents: list[str]
    # In the running worker's heartbeat. False: this code registers the job but the
    # worker that is running does not have it (an older image, or no worker).
    registered: bool
    next_fire: datetime | None = None
    # The newest scheduled run of each of `agents` that has one, in the order of `agents`
    # (the steps of a pass). Runs are recorded per agent, not per job.
    last_runs: list[OpsJobRun] = Field(default_factory=list)
    # The one of `last_runs` that says how the job stands: a failed one before a running
    # one before a succeeded one, the newest among equals. None when it never ran.
    last_run: OpsJobRun | None = None
    # The latest pass as a whole: when its earliest step started, and the sum of its
    # steps' durations (None when it never ran, or while a step is still running).
    # `last_run.started_at` / `.seconds` are one step's, not the job's.
    pass_started_at: datetime | None = None
    pass_seconds: float | None = None
    # Other job keys that record under the same agent(s): they show the same runs, and a
    # run cannot be told apart by which of them fired it.
    shared_with: list[str] = Field(default_factory=list)


class OpsJobsOut(BaseModel):
    as_of: datetime
    worker: WorkerHealth
    jobs: list[OpsJob]
    # Job keys the running worker reports that this code does not register.
    unknown: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class OpsJobRunsPage(BaseModel):
    key: str
    agents: list[str]
    items: list[OpsJobRun]  # newest first
    next_cursor: str | None = None


DoctorStatus = Literal["OK", "WARN", "FAIL", "SKIP"]


class DoctorCheck(BaseModel):
    name: str
    status: DoctorStatus
    detail: str = ""
    hint: str = ""


class OpsDoctorOut(BaseModel):
    """`sova doctor` as data: the same probes, without the model call (`--llm`) and
    without the data-directory write test. Kept for `ttl_seconds`."""

    checked_at: datetime
    cached: bool  # True: this is the stored answer of an earlier request
    ttl_seconds: int
    counts: dict[str, int]  # OK / WARN / FAIL / SKIP
    checks: list[DoctorCheck]
    notes: list[str] = Field(default_factory=list)


CostRange = Literal["today", "7d", "30d", "month"]
CostBy = Literal["agent", "model", "day", "user"]


class OpsCostRow(BaseModel):
    key: str  # agent key, model id, UTC date, or user id ("shared" = no user)
    label: str  # the same, or the user's display name
    runs: int
    input: int
    output: int
    cache_read: int
    cache_write: int
    cost_usd: float


class OpsCostOut(BaseModel):
    """Priced model usage from `agent_runs` at list prices (`sova cost`)."""

    range: CostRange
    by: CostBy
    since: datetime
    until: datetime
    total_usd: float
    runs: int
    rows: list[OpsCostRow]
    unknown_models: list[str] = Field(default_factory=list)  # priced at the default rate
    note: str = "Priced at list prices; verify against your provider's bill."


class OpsBudgetOut(BaseModel):
    as_of: datetime
    today_usd: float
    budget_usd: float  # 0 = the daily guard is off
    hard_stop: bool
    used_pct: float | None = None  # None when the guard is off
    state: Literal["off", "ok", "warn", "over"]  # warn from 80 %
    resets_at: datetime  # next midnight UTC
    month_usd: float
    month_since: datetime
    # Research launches the owner asked for today (UTC) against their daily cap.
    research_today: int
    research_daily_cap: int
    # The owner's own monthly chat allowance; None = no monthly limit.
    chat_month_usd: float
    chat_month_allowance_usd: float | None = None
    # One sentence: what happens, as the code stands, once today's spend reaches the
    # budget under the current settings (hard stop, audit only, or guard off).
    hard_stop_effect: str = ""


class OpsAgentRow(BaseModel):
    key: str
    kind: str
    default_model: str | None = None  # the DB override, if any
    effective_model: str | None = None  # what it would call right now
    source: str  # db | provider_default | ...
    runs: int
    spend_usd: float
    llm: bool  # a model-calling agent
    exists: bool  # has an `agents` row


class OpsAgentsOut(BaseModel):
    """What `sova agents list` prints."""

    days: int
    provider: str
    provider_default_model: str | None = None
    rows: list[OpsAgentRow]


class BarGap(BaseModel):
    symbol: str
    ts: datetime  # the bar's stored instant: midnight in the exchange's zone
    # The session the bar belongs to, in the exchange's zone (UTC for crypto and forex).
    # Print this, not a local date of `ts`: an NSE bar's `ts` is the evening before in UTC.
    session_date: date
    prev_close: float
    close: float
    change_pct: float


class SplitApplied(BaseModel):
    symbol: str
    ex_date: str
    ratio: str
    applied_at: datetime | None = None


class CallCoverageRow(BaseModel):
    agent: str
    symbol: str
    direction: str
    n: int
    target: str | None = None
    via: str | None = None
    reason: str = ""


class OpsDataQualityOut(BaseModel):
    """The data-quality reads the CLI already has, as data: `sova bars-audit`, `sova
    splits list`, the doctor's calendar coverage, `sova calls coverage`."""

    as_of: datetime
    bars_days: int
    bars_threshold_pct: float
    bar_gaps: list[BarGap]  # close-to-close jumps beyond the threshold in stored 1d bars
    splits: list[SplitApplied]
    calendars: list[DoctorCheck]
    call_coverage_days: int
    call_coverage: list[CallCoverageRow]
    notes: list[str] = Field(default_factory=list)


class AuditLogRow(BaseModel):
    id: int
    ts: datetime
    actor_kind: str
    actor_id: str | None = None
    action: str
    object_type: str | None = None
    object_id: str | None = None
    # Stored JSON: an object as a rule, but any JSON value is passed through. In a list a
    # value over 4,000 characters is left out (null) and its field is named in
    # `truncated`; ask for the row by `id=` to read it whole. Nothing inside a value marks
    # a cut: only `truncated` does.
    before: Any | None = None
    after: Any | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    truncated: list[Literal["before", "after", "context"]] = Field(default_factory=list)
    # True when the row's object is an event triage flagged as a possible prompt
    # injection, or a prediction, proposal or memory that rests on such an event: what
    # `before` / `after` / `context` quote may be, or derive from, that text.
    needs_human_review: bool = False


class AuditLogPage(BaseModel):
    items: list[AuditLogRow]  # newest first
    next_cursor: str | None = None


# ------------------------------------------------------------- manual account (owner only)
# Amounts are in the account's currency (USD); `price`, `avg_cost`, `change` and a trade's
# own figures are in the instrument's. Nothing here is stored but the trades and one total
# value a day (`sova.execution.manual`).
ManualSide = Literal["buy", "sell"]
ManualOrderType = Literal["market", "limit", "stop"]
_PRICE_MAX = Decimal("1000000000")
ManualNumber = Annotated[Decimal, Field(gt=0, lt=_PRICE_MAX, allow_inf_nan=False)]
# As many units as the ledger's column holds: a very cheap coin is held by the billion.
ManualQuantity = Annotated[Decimal, Field(gt=0, lt=Decimal(10) ** 12, allow_inf_nan=False)]


class ManualHolding(BaseModel):
    symbol: str
    name: str | None
    exchange: str
    market: str
    currency: str
    quantity: str
    sellable: str  # not already in a waiting sell
    avg_cost: Money
    price: Money
    # 'live'; 'last_close' or 'cost' when no live price came back (`price_note` says why).
    price_source: Literal["live", "last_close", "cost"]
    price_at: datetime | None
    price_note: str = ""
    market_open: bool
    change_pct: float | None  # the price against the previous close
    value: Money
    gain: Money  # with the currency's own move since the purchase
    gain_pct: float | None
    day: Money | None  # the last session's part of the gain; from the buy price if bought in it


class ManualWaiting(BaseModel):
    """An order that waits for the market to open or for its price."""

    id: str
    placed_at: datetime
    symbol: str
    name: str | None
    currency: str
    side: ManualSide
    order_type: ManualOrderType
    quantity: str
    at: Money | None  # the limit or stop price
    price: Money | None  # the live price, when there is one
    reserved: Money | None  # cash kept for a buy
    market_open: bool
    opens_at: datetime | None  # the next open, while the market is closed
    note: str = ""


class ManualAccountOut(BaseModel):
    open: bool
    as_of: datetime
    default_amount: Money
    opened_at: datetime | None = None
    started_with: Money | None = None
    value: Money | None = None
    cash: Money | None = None
    free_cash: Money | None = None  # cash less what waiting buys need
    invested: Money | None = None
    gain: Money | None = None
    gain_pct: float | None = None
    day: Money | None = None  # open holdings only
    realized: Money | None = None  # from sells, after every fee paid
    holdings: list[ManualHolding] = Field(default_factory=list)
    waiting: list[ManualWaiting] = Field(default_factory=list)
    any_market_open: bool = False  # of the holdings and waiting orders: refresh often or not
    notes: list[str] = Field(default_factory=list)


class ManualQuoteOut(BaseModel):
    """One symbol for the order ticket: its live price and what the account can do with it."""

    symbol: str
    name: str | None
    exchange: str | None
    currency: str
    asset_class: str | None
    price: Money
    price_at: datetime
    source: str
    change_pct: float | None
    market_open: bool
    opens_at: datetime | None
    tradable: bool
    reason: str = ""  # why not
    stale: str = ""  # why there is no live price now: only an order at its own price can go in
    step: str  # the smallest quantity
    rate: float | None  # account currency per unit of `currency`
    fee_bps: float
    fee_fixed: float  # per order, in `currency`
    held: str
    sellable: str
    free_cash: Money


class ManualTrade(BaseModel):
    """One fill: what was traded, at which live price, for how much."""

    id: str
    at: datetime
    symbol: str
    name: str | None
    market: str
    currency: str
    side: ManualSide
    order_type: ManualOrderType
    quantity: str
    price: Money
    amount: Money
    fee: Money
    gain: Money | None  # of a sell, against what those shares cost
    note: str = ""


class ManualTradePage(BaseModel):
    items: list[ManualTrade]
    next_cursor: str | None = None


class ManualValuePoint(BaseModel):
    at: datetime
    value: Money


class ManualOpenBody(BaseModel):
    amount: Annotated[Decimal, Field(ge=100, le=10_000_000, allow_inf_nan=False)]


class ManualOrderBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    side: ManualSide
    order_type: ManualOrderType = "market"
    # Exactly one: shares, or money in the account's currency (a buy's fee included).
    quantity: ManualQuantity | None = None
    amount: ManualNumber | None = None
    limit_price: ManualNumber | None = None
    stop_price: ManualNumber | None = None
    # The price on the screen: a market order is refused when it has moved over 1 % since.
    shown_price: ManualNumber | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""


class ManualCancelBody(BaseModel):
    """No fields: a waiting order is simply taken back."""
