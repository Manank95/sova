# Two Claude skill repos: decision (2026-11-21)

Owner question: use `anthropics/financial-services` and `Jakeschincariol/day-trader-skill` as
separate strategies, inside existing workflows, or not at all? Both were cloned read-only on
2026-11-16 (no script run); the findings on Sova's side were checked against the code.

## Decision

Neither becomes a Sova strategy and neither is installed next to Sova. Five pieces are worth
porting into existing modules, in this order, after the open strategy questions are judged.

| # | Port | From | Into | Effort | Judge by |
|---|---|---|---|---|---|
| 1 | 8-K item codes (2.02, 5.02, 4.02, 1.03, 2.06, 3.01, 1.05) and CIK → ticker | day-trader `news.py` idea; SEC `company_tickers.json` | `ingestion/news/edgar_source.py` (`symbols` is empty today), triage skill | S | EDGAR events carry a symbol; a 5.02 / 4.02 filing ranks above routine filings. EDGAR was 14k events and 0 high-importance in three weeks, so this is also a data-quality fix |
| 2 | House PTR per-trade parser | day-trader `ptr.py` (MIT, keep the notice) | `ingestion/news/congress_source.py` (`trades_parsed: False` today) — closes B4 | M | 20 hand-checked PTRs match on ticker / side / amount |
| 3 | A document reader with no tools: the agent that reads untrusted text returns constrained JSON; the agent that holds tools never reads raw documents | Anthropic `managed-agent-cookbooks/earnings-reviewer` | P5 step 2 (conversational agent) design | S design, M build | an injection test set produces no tool call or memory write traceable to document text |
| 4 | SEC XBRL `companyfacts` quarterly table as free US fundamentals | day-trader `facts.py` | `ingestion/fundamentals/` (yfinance-only today) | M | five companies spot-checked against their 10-Qs |
| 5 | Thesis scorecard and earnings bull/base/bear table as checklist text | Anthropic `equity-research` | `research.sector-company.md` via staged `skill_versions` | S | per-agent Brier before/after; drop if it does not move |

## Why not more

- `anthropics/financial-services` is genuine (Anthropic org, Apache-2.0) but is sell-side
  document tooling — DCF/LBO/comps workbooks, pitch decks, IC memos, fund admin, KYC — built on
  twelve paid data connectors (FactSet, Capital IQ, Daloopa, LSEG, PitchBook, ...). The
  wealth-management plugin named in its description was removed in September 2026. It contains
  no trading rule and nothing backtestable. Sova's constraint is $0 data and no paid terminals.
- `day-trader-skill` is one person's single-commit repo (MIT). Its only complete rule is a
  long-only 15-minute opening-range breakout on single stocks; its own worked example is
  −0.06 R on TSLA over 59 sessions. At most a backtest-only null.
- Do not install the day-trader pack in the Sova environment: `trader-broker` wires Alpaca's
  trading MCP server (and Interactive Brokers) outside Sova's structural paper gate (ADR-0005),
  and its scripts call Yahoo's unofficial endpoints directly with a browser-style user agent
  (Sova rule: no user-agent spoofing; fetch through Sova's own adapters).
- For the owner's own Claude Code sessions, outside this repo: the Anthropic `equity-research`
  plugin with its `.mcp.json` entries deleted is usable for a one-off deep dive on one
  name. It is not part of Sova's audit chain.

## Not verified

Whether the day-trader repo's 8,000 stars are organic; its claims about FINRA's day-trader rule,
the Alpaca MCP default and an IBKR connector; whether its tests pass; most of the
investment-banking / private-equity / fund-admin skill bodies in the Anthropic repo.
