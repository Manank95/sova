# Call follower — paper learning mode (`call_follower`)

Status: **built 2026-11-21, not promoted** (the row is created at `backtest`). Paper only.
Code: `backend/sova/strategies/call_follower.py`. Tests: `backend/tests/test_strategy_call_follower.py`.
CLI: `sova calls report | coverage | init`.

## 1. Why it exists

Measured on 2026-11-21: seven strategies in `paper`, three had ever filled an order,
0.66 % of the 100k paper book invested. The research swarm had 141 scored predictions
and no position ever followed one outside crude; `daily_picks` registered picks with
entry / stop / target and never placed an order. Owner decision: "'Not making any
trades' or 'Advisory only' doesn't benefit us in any way. But paper trading does. Fail
fast is better than waiting (even better failing on paper)."

So every scored directional call takes one small fixed-size paper position, held for the
call's own horizon. The Brier score says whether the agent was right; this says whether
being right paid, net of the simulator's fees. The paper gate (ADR-0005), the risk
engine and the audit trail are unchanged: the follower is an ordinary strategy that
emits signals and lets the engine size, check, order and fill them.

## 2. Rules

**Which calls.** Predictions with `mode = 'live'`, direction `up` or `down`, made by an
agent listed in `agents`, registered no more than `max_entry_delay_hours` ago, still
inside their horizon (and `status = 'open'` under the wall clock). Never followed and
not recorded: retrodictions (also under a simulated clock), `neutral` / `volatile`
calls, agents matching `exclude_agents` (`forecast.*`, `*.null_*`), agents not listed.

**One outcome per call, written once.** Each call ends in exactly one of:

| Outcome | Where it is recorded |
|---|---|
| followed | buy signal with `prediction_id` → approved decision → order → fill |
| rejected | buy signal with `prediction_id` → rejected decision; the failed sizing / risk checks are on the decision |
| `not_expressible` | `call_follower.skipped` audit row on the prediction |
| `duplicate_call`, `symbol_cap`, `capacity`, `entry_limit`, `horizon_too_short`, `below_confidence_floor`, `evidence_flagged` | `call_follower.skipped` audit row on the prediction |

A call with any decision or skip row is never proposed again: a rejection is not
retried. An advisory transaction lock per strategy and portfolio serialises the dispatch
job and the scheduled tick, so two overlapping jobs cannot both follow the same call.

**One open position per agent, instrument and direction.** While an agent's earlier
call on the same instrument (or entity) and direction is still open in this book, its
repeat is recorded as `duplicate_call` — not as `symbol_cap` — so an agent that says the
same thing every pass cannot fill a symbol's slots and crowd the other agents out. A
different agent, or the opposite direction, is a different call. Once the earlier
position has closed the agent may make the call again.

**Direction (long-only).** The ledger and the simulator hold no short positions — the
engine caps every sell at the quantity held. The follower does not add shorting:

- `up` on a tradable instrument (`tradable_asset_classes`: equity, etf, crypto) buys it;
- `up` on a future / index / FX pair buys its `proxy_map` ETF, or is not expressible;
- `down` buys the `inverse_map` ETF of the instrument or of its proxy, or is not
  expressible;
- an entity-level call goes through `entity_proxy` first;
- a target that is not a seeded instrument is never created (the engine would make it a
  USD equity); the call is not expressible.

Default maps (all targets are in `knowledge/seed/instruments.yaml`):

| Predicted | `up` | `down` |
|---|---|---|
| SPY / ES=F | SPY | SH |
| QQQ / NQ=F | QQQ | PSQ |
| IWM / RTY=F | IWM | RWM |
| EEM | EEM | EUM |
| TLT | TLT | TBF |
| SOXX | SOXX | SOXS (3x, one session) |
| BZ=F | BNO | — |
| CL=F | USO | — |
| GC=F | GLD | — |
| DX-Y.NYB | UUP | — |
| ^NSEI | INDA (approximate: USD-quoted, US hours, carries USDINR) | — |
| USDJPY=X | — | FXY |
| any other equity / ETF | itself | — |

Seed rows added for this: `SH`, `PSQ`, `RWM`, `EUM`, `TBF` (ProShares -1x daily-reset
funds, `asset_class: etf`, ARCA, USD, `constraints: {direction: bear, underlying: …}`,
no holding limit).

**Leveraged targets.** An instrument with `constraints.leveraged > 1` (SOXS, or a direct
call on SOXL / TNA / TZA) is opened only while its market is open — the risk engine's
`instrument_constraints` check refuses it otherwise, so a call arriving outside the
session is recorded `not_expressible` instead of producing a rejection. It is sized at
notional ÷ leverage. The engine's structural `max_holding_days` flatten (`etf.flatten`,
19:45 / 20:45 UTC) closes it before the close; that close carries no prediction id, and
the report attributes it to the call from the fills. A multi-day call expressed this way
is a one-session trade — read its P&L with that in mind, or set `allow_leveraged: false`.

**Size.** `notional_per_call` (1,000 in the base currency, 1 % of the book), converted
to the `size_pct_of_bucket` the engine expects. INR instruments go through the engine's
FX sizing path and fail closed without an FX bar (rejected decision, `fx_rate`).
`fractional_units` is on so every call carries the same notional whatever the share
price; NSE has no fractional shares in reality (see §6).

**Entry levels.** If the prediction's attrs carry an entry limit
(`entry_limit_attr_keys`), the call is followed only while the predicted instrument's
latest known close is not past the limit by more than `entry_limit_tolerance_pct`
(above for `up`, below for `down`); otherwise `entry_limit`.

**Exits**, each a `close` (or an exact partial `sell` when other calls share the
symbol) tagged with the call's `prediction_id`:

1. the prediction's `horizon_end` has passed;
2. the position has been held `max_holding_sessions` market sessions;
3. a stop or target from the prediction's attrs (`stop_attr_keys`, `target_attr_keys`)
   was reached on the **predicted** instrument's daily bar, in the call's direction (an
   `up` call is stopped below, a `down` call above — so a `down` pick held through an
   inverse ETF is still managed on the stock's own levels). `stop_trigger: close`
   (default) uses the daily close, `touch` the daily high / low. Only bars that closed
   after the fill count;
4. under the wall clock only: the prediction was withdrawn or invalidated.

A position no open call tracks any more (a broker-rejected exit, rounding dust) is
swept with an untagged `close`.

**A refused exit is bounded and visible.** The risk engine has no exemption for a
close on stale data or from a paused strategy, and none was added. When it rejects an
exit, the follower does not ask again for `exit_retry_hours` (20): one rejected decision
per session instead of one per 15-minute dispatch. The position is listed under
"POSITIONS PAST THEIR HORIZON" in `sova calls report` and `sova worker status` with the
failing check and the number of refusals (`follow_report()["overdue"]`). The existing
repeated-rejections summary needs three identical refusals in 24 hours, which a bounded
retry never reaches, hence the separate line. `sova doctor` shows the same positions as a `follower`
WARN row (symbol, how overdue, what happened to the exit).

**A buy that has not filled when its call ends is cancelled.** A deferred buy whose
prediction's horizon has passed (or, under the wall clock, was withdrawn or invalidated)
is cancelled through the engine's pending-buy cancel (`order.cancelled` audit row, phase
`call_follower`), only that order — another call's pending buy on the same symbol is
left alone. The call stays "followed, not filled" in the report.

## 3. `daily_picks`

Picks trade through the follower, not through `daily_picks` itself. `daily_picks` stays
advisory: it emits no signal, the engine still refuses advisory signals, and its strict
close-to-close scoreboard is not touched (the file is unchanged). Each pick is already a
prediction by `agent.daily_picks` with `entry_limit`, `stop_loss`, `target_price` in its
attrs and `horizon_end` = the close of its `hold_sessions`-th session; the follower
honours all four through the generic rules above. A `short` pick on a single stock has
no inverse instrument and is recorded `not_expressible`.

Why not `auto_paper_trade` inside `daily_picks`: it would put a second sizing and exit
implementation in an LLM-operated module, tie the pick's P&L to that strategy's bucket
and status, and give swarm calls and picks two different ledgers to compare.

## 4. Schedule

No new scheduler job.

| When (UTC) | Job | What the follower does |
|---|---|---|
| every 15 min | `predictions.dispatch` | `on_event`: follow the calls citing the evidence event; run the exit checks |
| 21:30 Mon–Fri | `paper.run` | `on_schedule`: exit checks; follow any call the event path did not see |
| 14:35 Mon–Fri | `paper.fill` | orders decided while the market was closed fill (US, others) |
| 10:19 Mon–Fri | `paper.fill.nse` | NSE/BSE deferred orders, at that session's open |
| 21:20 Mon–Fri | `paper.fill.us` | US deferred orders, at that session's open |
| 19:45 / 20:45 Mon–Fri | `etf.flatten` | engine closes leveraged positions (`max_holding_days`) |

Consequences: an entry decided while the market is closed fills at the next fill slot at
the open of the first session after the call (since 2026-11-22; before that, the latest
stored close) plus slippage; an exit is decided at the first dispatch or tick
after the horizon ends and fills at the next slot. Stops and targets are checked on
daily bars, so they act one session late compared with a resting order. Nothing ticks
at weekends; a crypto position whose horizon ends on Saturday closes on Monday.

## 5. Config (`strategies.config`; defaults in `DEFAULTS`)

| Key | Default | Why |
|---|---|---|
| `agents` | `research.synthesizer`, `agent.daily_picks`, `agent.macro_event`, `theme.analyst` | the four agents that make scored calls nobody trades |
| `exclude_agents` | `forecast.*`, `*.null_*` | baselines are yardsticks; excluded even if listed |
| `directions` | `up`, `down` | `neutral` / `volatile` have no long-only expression |
| `notional_per_call` | 1000 | 1 % of the book: big enough that the NSE per-order charge (₹16 ≈ 0.02 % of it) stays small next to the 11.5 bps taxes, small enough to hold 30 at once |
| `min_confidence` | none | learn from every call, the 0.45 ones included |
| `max_concurrent_positions` | 30 | measured over the 30 days to 2026-11-21: swarm + picks, expressible and de-duplicated, hold 11 positions on average and 15 at most (31 at most without de-duplication); plus up to ~10 for `theme.analyst` (about two new calls a day, horizons up to a week) and a few for `agent.macro_event`, which has made none yet |
| `max_positions_per_symbol` | 4 | one per followed agent, so no agent is shut out of a symbol by the others; 4 % of the book in one symbol at most |
| `one_per_agent_instrument_direction` | true | an agent repeating itself is one call (61 of 141 expressible calls in the window were repeats of a call still open) |
| `exit_retry_hours` | 20 | a refused exit is re-proposed once per session |
| `on_existing_position` | `add` | each call gets its own position and P&L; `skip` records later calls as `symbol_cap` |
| `max_holding_sessions` | 10 | swarm horizons average 3 days; a cap for the outliers |
| `max_entry_delay_hours` | 24 | entering a day late measures a different call |
| `min_hold_hours` | 1 | the horizon must outlive the earliest possible fill |
| `proxy_map`, `inverse_map`, `entity_proxy` | §2 | |
| `allow_leveraged` | true | false: leveraged targets are not expressible |
| `scale_leveraged_notional` | true | notional ÷ leverage keeps the exposure near 1x |
| `stop_attr_keys`, `target_attr_keys`, `entry_limit_attr_keys` | `stop_loss`/`stop_price`, `target_price`, `entry_limit` | what `daily_picks` writes today |
| `entry_limit_tolerance_pct` | 0.5 | picks set the limit within ~0.3 % of the last close |
| `stop_trigger` | `close` | what a daily-bar simulator can act on |
| `fractional_units` | true | equal notional per call |
| `bucket_pct` | 30 | engine fallback only; the risk engine still requires an allocation row |

## 6. What the numbers do and do not mean

- **The simulator's entry predates the call.** A deferred order fills at the last stored
  daily close, which was set before the prediction was registered, so whatever the news
  had already done to the price by the next open is credited (or charged) to the call.
  The fill model is unchanged; the report corrects the measurement instead. Next to the
  simulator's `net` it shows `net@ref`: the same trades with each entry re-priced at the
  first stored daily bar whose session opened after the call was registered (its open,
  or its close when the bar has no open), and `entry d` = `net` − `net@ref`. Judge an
  agent on `net@ref`. On the 56 measurable expressible calls of the 30 days to
  2026-11-21 the two entries differed by ≥ 0.5 % for 35 (62 %) and by ≥ 1 % for 22
  (39 %); mean absolute gap 1.15 %, mean signed gap −0.44 % (the reference was cheaper
  on average in that sample). A leveraged one-session trade has no meaningful reference
  (the next open is after it closed).
- **Fill prices are the simulator's**: the latest stored daily close ± slippage at the
  fill slot. An entry limit is checked against the last close, not against the real
  open, so a pick that gapped above its limit at the open still "fills". Stops and
  targets exit at the next slot's price, not at the level.
- **Fees are the simulator's fee model**: zero for US equities and ETFs, 11.5 bps + ₹16
  per order for NSE equities (≈ 0.27 % round trip on 1,000 USD), 25 bps for crypto.
- **Fractional NSE shares do not exist.** Set `fractional_units: false` to trade whole
  shares; positions then vary in size and a share dearer than the notional is rejected.
- **Proxies are not the predicted instrument.** BNO is not Brent, UUP is not DXY, INDA
  is not the NIFTY; -1x funds reset daily. The call's Brier score is still scored on the
  predicted instrument; only the P&L is on the proxy.
- **Opposite calls coexist.** An `up` and a `down` call on QQQ hold QQQ and PSQ at the
  same time; each is measured on its own.
- **A call the follower never evaluated** (worker down, strategy not yet in paper, the
  24-hour entry window) has no outcome row; `sova calls report` counts it as `unseen`.

## 7. Reporting

`sova calls report [--since YYYY-MM-DD] [--calls]` prints, per source agent: calls with
an outcome, followed, not expressible, otherwise skipped (with reasons), rejected (with
the failed checks), open / closed positions, wins, invested, realised and open P&L, fees
and net, `net@ref` and the entry difference (§6), in the base currency, followed by any
position past its horizon. `--calls` lists every call with both entry prices. The function behind it is
`sova.strategies.call_follower.follow_report(session, portfolio, since=, now=)`, which
returns the same numbers plus one row per call (confidence, outcome, target, net,
return %) for an API or a dashboard.

P&L is attributed per call from the fills: a buy opens a lot for its call; a sell tagged
with a call closes that call's lots first; an untagged sell (engine flatten, sweep) is
FIFO.

`sova calls coverage [--days 30]` lists what the maps can and cannot express for the
followed agents' recent calls.

## 8. Enabling it (owner)

See docs/operations.md. In short: `sova seed`, `sova calls init --target-pct 30`,
`make promote STRATEGY=call_follower FORCE=1`. There is no backtest evidence: the
promotion is the audited `--force` path (ledger B27).
