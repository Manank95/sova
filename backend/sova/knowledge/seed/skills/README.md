# Sova Domain-Knowledge Seed Pack — Skills Index

These markdown files are loaded by `sova/knowledge/seed_loader.py` into the `skills` / `skill_versions` tables (key `seed.<file-stem>`) and injected as system context for every finance agent. They are baseline domain skills, not strategy definitions: they tell an agent how markets work and how to reason and write, so that it does not start financially illiterate. Each file ends with "How an agent uses this", a "Last reviewed" date, and authoritative sources; facts that could not be verified against a primary source at review time are marked "(verify)" inline and must be re-checked before being used as hard constraints.

| File | Purpose | Primary consumers (agent roles) |
|---|---|---|
| [00-finance-fundamentals.md](00-finance-fundamentals.md) | Price discovery, asset classes, participants, order types, liquidity, market cap/float, leverage, short selling, valuation ratios, glossary | All agents (mandatory baseline); research analysts; strategy operators; risk reviewer |
| [01-sector-taxonomy.md](01-sector-taxonomy.md) | GICS sectors with drivers/betas, US ETF proxies, Indian equivalents; cross-asset who-benefits/who-suffers matrix for six shocks | Research analysts (event → exposure mapping); chain-reasoning agent; portfolio/strategy operators |
| [02-market-calendars.md](02-market-calendars.md) | Sessions in local and UTC with DST, settlement cycles, 2026 NYSE/NSE holidays, recurring macro calendar, hour-by-hour "what is open" grid | Scheduler/worker agents; ingestion and event-timestamping; strategy operators (order timing); research analysts (causality checks) |
| [03-instrument-constraints.md](03-instrument-constraints.md) | Leveraged-ETF decay and holding limits, futures specs/roll/expiry, commodity-ETF roll drag, ADRs, Indian lot sizes/circuits/ASM-GSM/margins, crypto venue risk, FX conventions, illiquid-stock and earnings-gap risk | Risk engine reviewer; strategy operators; execution/proposal agents; research analysts proposing instruments |
| [04-macro-playbook.md](04-macro-playbook.md) | Per-release: what it measures, timing, consensus sources, first-order reaction by asset with magnitude/persistence; regime concepts; release → India chain template | Macro research analysts; chain-reasoning agent; strategy operators (event overlays) |
| [05-commodities-crude-playbook.md](05-commodities-crude-playbook.md) | Crude supply/demand, OPEC+, shale, inventories, spreads, chokepoints, tanker/AIS signals, India's import exposure and listed winners/losers, chain templates, other commodities, seasonality | Energy/commodity analysts; OSINT/shipping-signal ingestion; India-sector analysts; chain-reasoning agent |
| [06-forex-playbook.md](06-forex-playbook.md) | Majors and INR drivers, DXY composition, USD/INR managed float and flow drivers, JPY carry unwind, CNY fix, FX as risk signal, daily-range norms | Macro/FX analysts; risk reviewer (deleveraging alarms); India-sector analysts |
| [07-crypto-playbook.md](07-crypto-playbook.md) | BTC/ETH drivers, perps/funding/OI/liquidations/stablecoins, correlation regimes, weekend behaviour, on-chain basics, venue red flags, momentum-strategy conventions | Crypto momentum strategy operator; risk reviewer; weekend/overnight monitoring agent |
| [08-india-markets.md](08-india-markets.md) | NSE/BSE structure, indices, flow-data sources, SEBI LODR/PIT/SAST disclosure rules, promoter behaviour, bulk/block deals, IPO/SME risk, red-flag and quality checklists, macro linkages | India equity analysts; governance screener; ingestion of exchange filings; strategy operators on Indian names |
| [09-event-chain-reasoning.md](09-event-chain-reasoning.md) | Seven-step second-order inference method, four worked chains, pre-registration schema, calibration language, failure modes | Chain-reasoning agent; all research analysts producing predictions; evaluator/calibration scorer |
| [10-analyst-standards.md](10-analyst-standards.md) | Evidence grading, provenance labels, untrusted-content rule, corroboration/dedup, claim writing, uncertainty language, prohibitions, JSON output schemas for event/edge/prediction | All agents (mandatory); ingestion/extraction agents; evaluator; audit |

Conventions across files:
- Times are given in local time and UTC; DST states are spelled out (see 02 §1).
- Numeric ranges for market reactions, betas and ratios are heuristics with stated failure modes, never certainties.
- "(verify)" marks a fact that was not confirmed against a primary source at the last review; the owner review list is produced by `grep -n "(verify)"` over this directory.
- Sources sections list official/authoritative URLs first; broker/secondary pages are included only where they were used for cross-checks.

## How an agent uses this

- Load 00 and 10 unconditionally; load the others by role as listed in the table (the loader keys are `seed.<file-stem>`).
- When a task touches timing, consult 02 before asserting causality or scheduling; when it touches an instrument, run the checklist in 03 §10.
- Treat every numeric heuristic as a prior with a failure mode; treat every "(verify)" item as unconfirmed until the primary source is checked.
- Follow 09 for any prediction and 10 for any stored claim, edge or prediction; outputs that do not match the schemas are rejected.

Last reviewed: 2026-09-05

## Sources

- Loader and storage: `sova/knowledge/seed_loader.py`, `sova/models/intelligence.py` (Skill, SkillVersion, Prediction), `sova/models/knowledge.py` (Event, Claim, Edge)
- Per-file primary sources are listed in each document's Sources section.
