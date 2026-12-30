# Macro-event SOP (`agent.macro_event`) — on demand, advisory, bull or bear

Status: built 2026-11-06 (owner request the same day, after the 2026-11-04 US midterms were recorded and triaged but never researched or turned into a call). Not a strategy row and not scheduled: the owner runs it when they catch news. Code `backend/sova/intelligence/macro_event.py`; role skill `backend/sova/knowledge/seed/skills/agents/macro_event.md` (key `agent.macro_event`); CLI `sova macro-event run|list` (`make macro-event EVENT="..."`); reports under `data/reports/macro-event/<UTC stamp>-<slug>.md` (gitignored). Cost: one Haiku-tier call, about $0.03.

## 1. What it does

```
sova macro-event run --event "US midterms: Democrats take both chambers; Trump says veto; crude falls on Iran de-escalation"
sova macro-event run --event "RBI surprise 50 bp hike" --symbols INDA,EEM,UUP,TLT --since-hours 12 --dry-run
make macro-event EVENT="FOMC holds, dots show two more hikes" DRY=1
```

| Step | What | Bounded by |
|---|---|---|
| Terms | The owner's capitalised words (names) and words of ≥ 5 letters, minus stopwords, plus `--terms`; printed in the report so they can be tuned | ≤ 12 terms |
| Pack | (a) stored events whose title or summary matches a term on a word boundary, last `--since-hours` (36), by triage importance, Sova's own pack/brief events and collapsed duplicates excluded; (b) open live predictions by other agents on the universe (neutral forecasts dropped); (c) latest stored 1d features per symbol (`bar_stats`: close, change, ATR %, SMA distances, 20-day breakout) plus the leveraged leg's underlying and side | ≤ 25 events, ≤ 40 predictions, 30 symbols |
| Universe | `HEDGE_UNIVERSE`: SPY QQQ IWM SOXX, the eleven sector SPDRs, TLT IEF HYG UUP GLD USO ITA, EEM INDA FXI EWJ, and the 3x legs TNA TZA SOXL SOXS — every symbol seeded and refreshed by `bars.us`; `--symbols` overrides for one run (unknown symbols are listed and dropped) | — |
| One model call | system = cached seed skills (analyst standards, event-chain reasoning, sectors, macro playbook incl. §9 political outcomes, instrument constraints) + the role skill; user = the pack under the untrusted-data frame; `max_tokens` 1800 | exactly one call |
| Validation | symbol in the universe; direction `up` or `down`; confidence inside [0.2, 0.8] and move inside [0.3 %, 30 %] (dropped, never clamped); horizon ≤ 5 sessions; one call per symbol, most confident first; ≤ `--max-calls` (4) | dropped calls listed with the reason |
| Registration | each call → live `Prediction` (ADR-0003): `magnitude_min_pct` = the expected move, `horizon_end` = close of the Nth US session via the exchange calendar, evidence = the pack event (`market.macro_event_pack`, pre-triaged) + up to five matched events, attrs with thesis/falsifier/risks/entry note/last close; `agent_key = agent.macro_event`, no strategy | abstentions register nothing |
| Report | scenario, calls table + per-call thesis/falsifier/risks/execution note/prediction id, dropped calls, events used, predictions seen, instrument table, run tokens; `--dry-run` prints it and rolls every DB write back | one file per run |

Scoring is strict: a call is a hit only when the close-to-close move from the last stored close reaches the expected move in the called direction by the horizon close; Brier = (confidence − hit)². `sova agents list` shows the agent's runs and spend; the calibration table covers it like every agent.

## 2. Why this shape

- **Both directions.** The thesis is scored on the underlying (`SOXX down`); the 3x leg is the owner's execution instrument named in `entry_note`, one session only (instrument constraints). A call directly on TZA/SOXS is allowed when the owner asks for the leg.
- **On demand, not scheduled.** The automatic path is the research swarm (now highest-importance first, with expiry; see docs/operations.md). This SOP is the owner's hand on the wheel for the hours between a result and the next swarm pass, and for anything the triage scale under-rates.
- **Existing stores only.** No live news fetch: the pack is what Sova already knows plus the owner's note, so a run is cheap, fast and reproducible. If the stored events are thin the report says so and the model reasons from the note and the features.
- **Honest numbers.** The skill asks for 0.25–0.65 confidence, ATR-sized moves, a named weakest link and a falsifier per call, and abstention when every candidate already moved with no continuation case. The first live dry-run (2026-11-06 09:21 UTC, midterm outcome, Haiku 4.5) returned TLT up 0.50 / 1.0 % / 3 sessions, SOXX down 0.45 / 3.5 % / 2, XLE down 0.40 / 1.5 % / 2, each with a chain and a falsifier; the pack had 25 matched events and 13 non-neutral open predictions.

## 3. Limitations and open questions

- US calendar only (`MARKET = "US"`) and an NSE variant would need its own universe.
- No backtest exists or is meaningful; evidence accrues on the live scoreboard.
- The pack carries headlines, not article bodies; a wrong triage `why` propagates. The owner's note is the only trusted text and should state the outcome, not an opinion.
- Open: should a run also queue the matched events for the research swarm (`sova research <event_id>`) when the swarm has not reached them? Should the dashboard (P5) expose a one-field form for this command?
