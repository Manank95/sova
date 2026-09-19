# P3 — Execution layer: module contract (2026-09-19)

Binding layout for the Phase 3 build so parallel workstreams do not collide.
Everything here is **paper only** (ADR-0005): `orders.mode` is CHECK-constrained
to `'paper'`, every broker calls `assert_paper_mode`, and the Alpaca adapter refuses
any base URL whose host is not `paper-api.alpaca.markets`.

## Ownership (one workstream per box; do not edit another box's files)

| Box | Files | Owner stream |
|---|---|---|
| Brokers | `backend/sova/providers/broker/{alpaca_paper.py,sim.py,__init__.py}` (keep `paper.py` re-exporting `SimulatedPaperBroker` for back-compat), `backend/tests/test_brokers.py`, CLI `sova broker …` (add `cmd_broker` + parser to `cli.py` only) | brokers |
| Risk + allocation | `backend/sova/risk/engine.py` (extend), `backend/sova/risk/allocation.py` (new), `backend/tests/test_risk_engine.py`, `backend/tests/test_allocation.py`, CLI `sova allocate …` | risk |
| Execution framework | `backend/sova/execution/{__init__,strategy,engine,portfolio,backtest,registry}.py`, `backend/sova/strategies/{__init__,baseline_momentum,null_baselines}.py`, `backend/tests/test_execution.py`, `backend/tests/test_backtest.py`, `backend/tests/test_strategies.py`, CLI `sova paper …`, `sova backtest …`, migration `0004_execution.py` **only if unavoidable** | execution |
| nautilus spike | `docs/research/nautilus-spike-2026-09.md`, optional `backend/pyproject.toml` dependency-group `backtest` (only if it installs and imports on this host) | spike |

Shared read-only inputs: `sova/models/trading.py` (Strategy, Signal, Decision, Order,
Fill, Lot, Position, Allocation, PortfolioSnapshot, RiskLimit, Backtest),
`sova/models/tenancy.py` (Portfolio: `initial_capital`, `reserved_capital`,
`base_currency`), `sova/providers/base.py` (BrokerAdapter, OrderRequest, OrderResult,
FillResult, assert_paper_mode), `sova/knowledge/calendar.py` (`market_for`, `is_open`,
`next_open/close`, `bar_close_time`), `sova/ingestion/marketdata/{service,chain}.py`
(`upsert_bars`, `latest_bar_ts`, `FallbackMarketData.get_bars`), `sova/services/audit.py`,
`sova/intelligence/scorer.py` (`calibration_table`), design doc §5 and §9 in
`docs/design/agents-strategies-allocation.md`.

## Contracts

### Strategy protocol (`sova/execution/strategy.py`)

```python
@dataclass
class SignalSpec:
    symbol: str
    action: str                 # 'buy' | 'sell' | 'close' | 'hold' | 'rebalance'  (Signal.action CHECK)
    strength: float             # 0..1
    horizon: str                # 'hours' | 'days' | 'weeks' | 'months'
    rationale: str
    prediction_id: uuid.UUID | None = None
    size_pct_of_bucket: float | None = None   # strategy's own sizing rule; engine caps it
    stop_price: Decimal | None = None
    target_price: Decimal | None = None
    expires_at: datetime | None = None

@dataclass
class StrategyContext:          # everything a strategy may read; no raw session for code-only strategies
    now: datetime
    portfolio: Portfolio
    strategy: Strategy          # the DB row (config in .config)
    bars: Callable[[str, int, str], list[Bar]]        # (symbol, n, timeframe) newest last, no lookahead past `now`
    positions: Callable[[], dict[str, Decimal]]      # this strategy's open quantities by symbol
    predictions: Callable[..., list[Prediction]]     # open predictions filtered by symbol/entity/min confidence
    is_open: Callable[[str], bool]                   # market key -> open now
    llm: LLMProvider | None                          # None for code-only strategies
    session: Session                                 # available, but prefer the callables

class StrategyProtocol(Protocol):
    key: str; family: str; markets: list[str]        # family in Strategy.family CHECK
    def universe(self, ctx) -> list[str]: ...
    def on_schedule(self, ctx) -> list[SignalSpec]: ...
    def on_event(self, ctx, event: Event) -> list[SignalSpec]: ...
    def on_bar(self, ctx, symbol: str, bar: Bar) -> list[SignalSpec]: ...
```

`sova/execution/registry.py`: `STRATEGIES: dict[key, class]`; `load_strategy(key)`;
`ensure_strategy_row(session, cls)` (status starts `'backtest'`).

### Execution engine (`sova/execution/engine.py`)

`ExecutionEngine(session, broker, risk_engine, allocator, now_fn)` with
`run_schedule(strategy_key) -> RunReport` and `process(strategy_row, signals) -> RunReport`:

1. Signal → `Signal` row.
2. Sizing: bucket = allocator effective target × portfolio equity; quantity from
   `size_pct_of_bucket` (default from `strategies.config["default_size_pct"]`, 5) at the
   latest known close; never exceeds bucket headroom.
3. `ProposedTrade(portfolio_id, symbol, side, notional, mode='paper', strategy_id=…,
   instrument_id=…, quantity=…, price=…)` — construct with only the fields
   `dataclasses.fields(ProposedTrade)` exposes (risk stream may extend the class).
4. `RiskEngine.approves` → `Decision` row (`risk_checks` = list of check dicts,
   status approved/rejected, `decided_by_kind='system'`, `decided_by_id='execution.engine'`).
5. Approved → `Order` row (`mode='paper'`, `broker=broker.name`) → `broker.submit_order`
   → `Fill` rows → lots (FIFO, `quantity_remaining`, realized P&L on close) and
   `positions` (UNIQUE portfolio/strategy/instrument) → `audit.record` per step.
6. `PortfolioSnapshot` written by `portfolio.snapshot(session, portfolio, now)`.

Rejected proposals are recorded too (decision status `rejected`), never silently dropped.

### Backtest (`sova/execution/backtest.py`)

Thin deterministic loop over 1d bars from the `bars` table (backfill through
`FallbackMarketData` when missing): for each session date t in `[start, end]`, build a
`StrategyContext` whose `bars()` cannot see anything after t's close, call
`on_schedule`, execute signals at the **next session's open** with slippage via
`SimulatedPaperBroker`, mark to market, write a `backtests` row (`metrics`: total
return, CAGR, max drawdown, Sharpe vs `null_baselines`, hit rate, trades, fees).
Backtest portfolios are throwaway rows (`name` prefixed `bt:`) inside one transaction
unless `--persist`. This is the nautilus fallback and the P4 acceptance harness.

### Brokers (`sova/providers/broker/`)

- `sim.py`: `SimulatedPaperBroker` grows: prices from a `price_fn(symbol, at)`; refuses
  market orders when `calendar.is_open(market_for(...))` is false unless `allow_closed`
  (backtests); fee model per asset class; partial fills off by default. Keeps
  `get_positions()`; add `get_account() -> {"cash", "equity"}`.
- `alpaca_paper.py`: `AlpacaPaperBroker(api_key, secret, base_url, client=None)`; hard-fails
  in `__init__` unless `urlparse(base_url).hostname == "paper-api.alpaca.markets"`;
  `submit_order` (market/limit, `time_in_force='day'`), `get_positions`, `get_account`,
  `check() -> SourceCheck`; maps Alpaca statuses onto `OrderResult.status`; sends keys in
  headers only; never logs them. US equities/ETFs only.
- `__init__.py`: `build_broker(settings, name='sim'|'alpaca_paper')`.
- CLI: `sova broker check`, `sova broker account`, `sova broker positions` (`--broker`).

### Risk engine (`sova/risk/engine.py`) and allocator (`sova/risk/allocation.py`)

Implement every row of design §9 as a `RiskCheckResult`; verdict = all pass; thresholds
from `risk_limits` (key → `value` JSON) with documented defaults:
`max_position_pct` 10, `reserved_capital` (portfolio field), `strategy_bucket` (from
allocator), `instrument_exposure_pct` 20, `theme_exposure_pct` 30,
`currency_exposure_pct` 40, `instrument_constraints` (`instruments.constraints`:
`max_holding_days`, leveraged session window), `liquidity_pct_adv` 5,
`daily_loss_breaker_pct` 3, `strategy_loss_limit` (`allocations.loss_limit_pct`),
`strategy_status` ∈ {paper, live}, `stale_data_hours` per strategy config (default 30).
`ProposedTrade` keeps its existing fields and gains optional `strategy_id`,
`instrument_id`, `quantity`, `price` (defaults `None`).

Allocator: `effective_targets(session, portfolio, now) -> dict[strategy_id, pct]` =
base target ± bounded tilt from **realized** metrics only (Brier via
`calibration_table`, paper Sharpe vs null, drawdown, hit rate), clamped to
`[min_pct, max_pct]`, renormalised so Σ ≤ 100 − reserve%. `propose_rebalance(...)`
writes `allocations` rows with `set_by_kind='system'` and a rationale; anything
outside bounds or touching the reserve is rejected and logged. `sova allocate show|review`.

## Rules for every stream

- Read `lessons/0007` (format-tolerant patching; run `uv run ruff format` before exact-string
  edits) and `lessons/0008` (tests must survive a dirty dev DB: nonces, scoped queries,
  rolled-back `db_session` fixture from `tests/conftest.py`).
- `cd backend && SOVA_REQUIRE_DB=1 uv run pytest -q` must stay green; `uv run ruff check sova tests`.
- No employer tooling. No new paid services. No network calls in tests (httpx
  `MockTransport` for Alpaca).
- Never write to `orders` with any mode but `'paper'`; never add a bypass for the gate.
- Report: what shipped (files), test count delta, live checks run, open questions.
