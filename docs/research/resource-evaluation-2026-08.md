# Resource evaluation — 2026-08-15

Three parallel research passes over the owner's collected resources (data/broker
APIs, trading frameworks, AI models/agent frameworks), verified against live
repo/docs/pricing pages. Verdicts: **ADOPT** (use as dependency/service),
**MINE** (steal design ideas, not code), **LATER**, **SKIP**.

## Decisions adopted into the plan

1. **Backtesting: adopt `nautilus_trader` (LGPL-3.0) instead of building our own
   event-driven engine in Phase 3.** Rust core, Python API, deterministic,
   identical backtest/live code path, realistic fills/fees/slippage, multi-asset.
   LGPL as unmodified pip dependency is fine for personal and later multi-user
   use. Plan change: Phase 3 starts with a 2-week spike (one strategy, one venue,
   our cost model); fallback is a thin custom loop using
   `investing-algorithm-framework` (Apache-2.0) as design reference.
   `vectorbt` (Apache+Commons-Clause — flag before any commercial use) as the
   fast parameter-screening layer in front of it.
2. **Forecasting signals: adopt Kronos (MIT) + TimesFM 2.5 (Apache-2.0) behind
   one `ForecastProvider` port in Phase 2.** Both run locally at $0 (4M–200M
   params). Treated as unvalidated priors: they earn allocation weight only
   through our pre-registered calibration scoring. Kronos's own backtest is
   disclaimed; validate walk-forward net of costs.
3. **Agent architecture: mine TradingAgents (Apache-2.0, 98k stars).** Import:
   analyst-role decomposition (fundamentals/sentiment/news/technical),
   bull-vs-bear debate before decisions, deep/quick two-tier model routing
   (maps to our Ollama-vs-frontier LLMProvider tiering), risk-gate + PM
   approval checkpoint, decision-log-with-reflection memory, look-ahead-
   filtered data access for backtests.
4. **Data plan (Phase 1) and paper brokers (Phase 3):** see
   `phase1-source-list.md`. Alpaca emerged as the anchor: free paper trading
   with no funded account plus free realtime IEX US data.
5. **Charting: adopt TradingView `lightweight-charts` (Apache-2.0, attribution
   required — keep `attributionLogo` on) for the Phase 5 dashboard.** No
   TradingView data API exists; widgets are display-only.
6. **Orchestration: skip n8n.** License (Sustainable Use) is fine for personal
   self-host, but it's the wrong abstraction — our agent-to-agent bus +
   ~200-line Postgres scheduler is the design. Also skip OpenBB *core embedding*;
   if we want its provider catalog later, run it as a separate AGPL-contained
   process behind our MarketDataSource port.
7. **Graph conventions: mine Graphify's edge-provenance labels**
   (EXTRACTED/INFERRED/AMBIGUOUS) into `edges.evidence`, and consider Leiden
   clustering for narrative detection later.
8. **OSINT feeds: mine Shadowbroker's catalog** (AGPL — ideas only, or run
   unmodified as a sidecar): AIS tanker flows → crude signals, corporate jet
   tracking → M&A signals, GPS-jamming layers → geopolitical risk. Phase 1/2
   candidates.
9. **Execution UX: mine OpenAlice's "trading as git"** staged/approval-gated
   execution and Vibe-Trading's grounding gate (refuse price claims lacking
   recorded OHLC evidence) + hash-chained run ledger for our provenance story.

## Verdict table (condensed)

| Resource | License | Verdict | One-liner |
|---|---|---|---|
| yfinance | Apache-2.0 | ADOPT-P1 | Only free source covering India+commodities+crypto; personal-use terms — revisit before multi-user |
| pandas-datareader | BSD | LATER | Now macro-only (FRED/WorldBank); good research-engine context source |
| alpha_vantage | MIT | SKIP | Free tier collapsed to 25 req/day |
| twelvedata-python | MIT | ADOPT-P1 | Free realtime forex+crypto (800 credits/day); no free India/commodities |
| Massive (ex-Polygon) | MIT | LATER | Great paid path; free tier (5/min EOD US) beaten by alternatives |
| Tradier | — | ADOPT-P3 | Free sandbox paper trading US equities+options, 15-min delayed |
| Tiingo | — | ADOPT-P1 | Clean-licensed US EOD 30y + news API; 500 symbols/mo cap → watchlist use |
| IBKR TWS API | custom | LATER | Right live broker for multi-asset Phase 4+; account/data friction now |
| TradingView lightweight-charts | Apache-2.0* | ADOPT-P5 | Dashboard charting; attribution required; no data API |
| **Alpaca (write-in)** | — | **ADOPT-P1+P3** | Free paper broker (no funding) + free realtime IEX data |
| Stooq (write-in) | — | MINE | Keyless CSV backfill/cross-check |
| OpenBB | AGPL-3.0 | LATER | Provider catalog as isolated sidecar process if needed |
| QuantConnect Lean | Apache-2.0 | LATER | Best-in-class but heavy; data costs kill $0 phase |
| investing-algorithm-framework | Apache-2.0 | MINE | Declarative risk rules, dual engines, backtest→paper→live contract; fallback engine |
| **nautilus_trader (write-in)** | LGPL-3.0 | **ADOPT-P3** | The Phase 3 engine; spike before committing |
| vectorbt (write-in) | Apache+CC | ADOPT-P3 (narrow) | Fast screening only; Commons Clause flagged |
| backtrader (write-in) | GPL-3.0 | SKIP | Effectively dead |
| tensortrade | Apache-2.0 | SKIP | RL paradigm mismatch; fragile maintenance |
| QuantMuse | MIT | SKIP | 9 commits, placeholder README — star-farmed |
| FinceptTerminal | AGPL-3.0 | MINE | Terminal UX + connector catalog as checklist |
| Shadowbroker | AGPL-3.0 | MINE | Geospatial OSINT feed catalog; possible sidecar |
| OpenAlice | AGPL-3.0 | MINE | "Trading as git" approval gate; anonymous maintainer — never wire credentials into it |
| Kronos | MIT | ADOPT-P2 | K-line foundation model, CPU-sized; unvalidated — calibration-gate it |
| TimesFM 2.5 | Apache-2.0 | ADOPT-P2 | Better-maintained generic TSFM; quantiles + covariates |
| TradingAgents | Apache-2.0 | MINE | Best agent-architecture source in the batch |
| Vibe-Trading | MIT | MINE | Grounding gate + hash-chained audit ledger ideas |
| MiroFish | AGPL-3.0 | MINE | Seed→KG→simulate→report pipeline shape; SaaS deps, high burn |
| hermes-agent | MIT | MINE | Versioned self-improving skills; script-RPC pattern for cheap local models |
| AgentFarm | Apache-2.0 | SKIP | Classic RL/ABM, no finance/LLM relevance |
| Paperclip | MIT | SKIP | Fleet console for human teams; steal per-agent budget hard-stops idea |
| n8n | Sustainable Use | SKIP | Wrong abstraction for agent orchestration |
| Graphify | Apache/MIT | MINE | Edge provenance labels; Leiden clustering |

*Attribution requirement.

## Addendum — 2026-08-24 evaluation round

| Resource | License/terms | Verdict | One-liner |
|---|---|---|---|
| OpenAlgo (marketcalls) | AGPL-3.0 | ADOPT-P7 (sidecar) | 36 Indian broker plugins incl. Dhan live+sandbox behind unified REST/WS; run as separate service so AGPL stays out of Sova |
| Tickerbot.io | closed SaaS | SKIP | US-only precomputed signals; duplicates our data layer |
| DhanHQ API v2 | free w/ account (verify data fee) | ADOPT-P7 | NSE/BSE/MCX coverage, sandbox, MIT `dhanhq` SDK v2.2+ |
| X API | pay-per-use (~$0.005/post read) | DEFER→P7 | tiers abolished; ~$15–30/mo for a 10-account watchlist, cap spend |
| marketaux | free 100 req/day | ADOPT-P1 | best free news tier checked; hourly watchlist polling fits |
| Massive news endpoint | free all plans, 5/min | ADOPT-P1 | includes sentiment + per-ticker insights |
| Webshare proxies | free 10 proxies | owner-directed last resort | legit service, but rotating past Yahoo throttling is deliberate ToS circumvention — cache/backoff/shift sources first |

## Warnings carried forward
- Star counts in the AI-tool batch are hype-inflated; never weight popularity.
- TradingAgents/Vibe-Trading/Kronos performance claims are unreproducible or
  self-reported — mine architecture, not expectations.
- Two fetched vendor doc pages contained prompt-injection attempts
  (see lessons/0002) — ingestion must treat scraped text as untrusted data.
