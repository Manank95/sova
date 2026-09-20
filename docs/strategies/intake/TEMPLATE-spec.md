# <Strategy name> — strategy spec (elicited draft)

Status: draft — elicited <YYYY-MM-DD> from `docs/strategies/intake/<file>`; model `<model id>`; confidence in spec <0.00–1.00>. Not implemented. Answer §9 before any code is written (docs/strategies/intake/README.md, step 2).

Key: `<key>` · Family: `<quant|algo|short_term|long_term|ai|custom>` · Markets: <US, NSE, …> · `strategies` row status: `draft`

> This file documents the shape `sova strategy elicit` produces. The twelve numbered sections below are emitted in this order with these titles (`backend/tests/test_elicit.py` keeps the renderer and this template in step). A machine-readable copy lands beside the Markdown as `<key>-spec.json`.

## 1. Summary

Two to five sentences in the elicitor's words: what the owner does, on which market, over what horizon, and how much of it was quantified versus left as ambiguity.

## 2. Universe

- Exchanges: <NSE, BSE, US …>
- Market-cap range: <min – max unit, e.g. 500 – 20000 INR crore>
- Sector exclusions: <…>
- Explicit symbols: <only names the owner wrote; NSE symbols carry `.NS`>
- Liquidity floor: <e.g. 20-day average traded value ≥ ₹2 crore>
- Notes: <surveillance-series exclusions, SME platforms, etc.>

## 3. Entry rules

| # | Owner's words (verbatim) | Deterministic proxy | Parameters (name = default [sweep] unit) | Well-defined |
|---|---|---|---|---|
| 1 | “<exact quote from the intake text>” | <quantitative formulation> | `pe_max = 15 [10–25] x` | yes / no |

“Well-defined = yes” means the owner supplied the number. Every “no” row has a matching entry in §9.

## 4. Exit rules

Same table as §3. If the owner never said what makes them sell, this section is empty and §9 opens with that question (most owner strategies under-specify exits).

## 5. Sizing, holding period, concurrency

- Position sizing: <equal weight / % of capital / risk-based; quoted where stated>
- Holding period: <as stated; time stop derived from it>
- Max positions: <N>

## 6. Filters and skip conditions

- What makes the owner skip a candidate even when the rules say buy (governance red flags, sectors avoided, recent IPOs, …).

## 7. Data requirements

- Concrete datasets the proxies need: daily OHLCV with delistings; point-in-time fundamentals dated by filing; shareholding pattern / pledge; corporate actions; …

## 8. LLM steps (qualitative rules only)

| Owner rule (verbatim) | Question to the model | Output | Scored how |
|---|---|---|---|
| “<quote>” | <bounded question> | <e.g. score 0–1 + two cited claims> | <e.g. against 6-month forward return, like any prediction> |

Empty (“None — every rule has a code-only proxy.”) is the preferred state.

## 9. Ambiguities — owner answers needed

Answer in place (edit this file) or in chat. Where you say “I don't know” the assumed default stands and becomes a backtest sweep parameter.

1. **<Question to the owner, one decision each>**
   - assumed default: <the value the backtest uses until answered>
   - why it matters: <what changes if the answer differs>

## 10. Risks and known biases

- Survivorship, lookahead/restatement, data availability, liquidity/circuits, winner-tuned examples — made specific to this spec.

## 11. Parameter sweep table

| Parameter | Rule | Default | Sweep | Unit |
|---|---|---|---|---|
| `pe_max` | entry: “<quote>” | 15 | 10 – 25 | x |

Every parameter from §3/§4 collected once; this is what `sova backtest` sweeps after §9 is answered.

## 12. Provenance

- Source: `docs/strategies/intake/<file>` sha256 `<digest>`
- Model: `<model id>`; tokens in/out: <n>/<n> (cache read <n>, write <n>); chunks: <n>
- Skills: `agent.strategy_elicitor@<skill_version id>`, `seed.10-analyst-standards@<id>`, `seed.08-india-markets@<id>` (India texts only)
- Elicited: <ISO timestamp>; elicitor v<n>; stub: yes/no; injection suspected: yes/no
- Machine-readable copy: `docs/strategies/<key>-spec.json`
