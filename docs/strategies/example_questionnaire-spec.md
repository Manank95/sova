# Small-cap value with promoter discipline — strategy spec (elicited draft)

Status: draft — elicited 2026-09-20 from `docs/strategies/intake/example-questionnaire.md`; model `us.anthropic.claude-haiku-4-5-20251001-v1:0`; confidence in spec 0.72. Not implemented. Answer §9 before any code is written (docs/strategies/intake/README.md, step 2).

Key: `example_questionnaire` · Family: `long_term` · Markets: NSE · `strategies` row status: `draft`

## 1. Summary

Owner buys small/mid-cap NSE companies (₹500–10,000 crore) with trailing P/E ≤ 15, revenue CAGR ≥ 15% over 3 years, profitable for several years, promoter ownership high with zero pledge, and low debt. Holds 8–10 stocks, max 15% per position. Exits when stock doubles (sell 50%) or if promoters sell (exit completely) or on narrative change. Re-checks at 2–3 years. Avoids banks, NBFCs, recent IPOs, auditor changes, SEBI cases.

## 2. Universe

- Exchanges: NSE
- Market-cap range: 500 – 10000 INR crore
- Sector exclusions: banks, NBFCs
- Explicit symbols: —
- Liquidity floor: NSE listed, liquid enough for ₹500–10,000 crore cap band (default ADV ≥ ₹5 crore for midcaps)
- Notes: Excludes NSE Emerge, BSE SME, BE/T2T series, ASM/GSM-listed names by default. Only mainboard NSE.

## 3. Entry rules

| # | Owner's words (verbatim) | Deterministic proxy | Parameters (name = default [sweep] unit) | Well-defined |
|---|---|---|---|---|
| 1 | “Cheap to me is a P/E below 15” | trailing P/E ≤ pe_max | pe_max = 15 [10–20] x | yes |
| 2 | “I look for companies that are cheap and have been profitable for several years” | PAT > 0 in each of the last k fiscal years (as first reported) _Owner said 'several years'; default of 3 is a standard proxy for this language_ | k = 3 [2–5] years | no |
| 3 | “I also want sales growing, say 15% a year or more over the last three years” | revenue CAGR over 3 years ≥ g_min | g_min = 15 [10–25] %; lookback_years = 3 [2–5] years | yes |
| 4 | “The promoters should own a big chunk of the company and should not have pledged their shares” | promoter stake ≥ ps_min AND promoter pledge = 0 _'Big chunk' is subjective; 40% is a standard threshold for promoter control in India_ | ps_min = 40 [30–55] % | no |
| 5 | “Debt should be low — I don't like companies with too much debt” | Debt/Equity ≤ de_max _'Too much' is subjective; 0.5 D/E is a conservative default for quality small caps_ | de_max = 0.5 [0.3–1] x | no |

## 4. Exit rules

| # | Owner's words (verbatim) | Deterministic proxy | Parameters (name = default [sweep] unit) | Well-defined |
|---|---|---|---|---|
| 1 | “When the stock has doubled I sell half” | when close ≥ 2.0 × average cost, sell 50% of position | target_multiple = 2 [1.5–3] x; sell_fraction = 0.5 [0.25–1] fraction | yes |
| 2 | “If the promoters start selling their shares, I get out completely” | any promoter open-market sale, OFS, or block deal disclosed in last lookback_days, exit entire position _Owner did not specify timing; 90 days is a standard sliding window for promoter action_ | lookback_days = 90 [30–180] days | no |
| 3 | “If a company's story changes — a big acquisition, a new business I don't understand — I sell” | Reg 30 disclosure of major M&A, segment entry → manual review + LLM narrative-change detection _Qualitative rule; requires both event trigger and narrative assessment_ | — | no |
| 4 | “Otherwise I hold for two or three years and then re-check” | time-stop exit at h_max months unless thesis intact; minimum hold h_min months _Owner said 'two or three years'; default midpoint is 30 months, cap at 36_ | h_min = 24 [12–36] months; h_max = 36 [24–60] months | no |

## 5. Sizing, holding period, concurrency

- Position sizing: Equal weight across 8–10 positions: w_i = min(0.15, 1 / actual_positions). Never exceeds 15% per position.
- Holding period: Minimum 24 months (soft, re-evaluation permitted); hard stop at 36 months unless thesis is re-confirmed.
- Max positions: 10

## 6. Filters and skip conditions

- Exclude if auditor changed in last 2 fiscal years (mid-term resignation; Reg 30 checked)
- Exclude if any SEBI enforcement case (penalty order or directive) against promoter/directors in last 5 years
- Exclude if listed on NSE/BSE in last 24 months (IPO date from regulatory records)
- Exclude banks and NBFCs per owner statement
- Exclude NSE Emerge, BSE SME, BE/T2T, ASM/GSM-listed by default

## 7. Data requirements

- Daily OHLCV price and volume history with delisting-inclusive data; minimum 3-year history for NSE ₹500–10,000 crore names
- Point-in-time fundamentals (as first reported / Reg 33 dates): P/E, revenue, CAGR, PAT, Debt, Equity, D/E ratio
- Shareholding patterns (quarterly within 21 days of quarter-end): promoter %, pledge %, historical trend
- Promoter insider trades (PIT Reg 7): open-market sales, OFS, block-deal disclosures with dates and quantities
- Bulk and block deals (NSE/BSE daily): counterparty identities, quantity, price, date
- Auditor changes and Reg 30 filings: resignation notices, material events, filing dates
- SEBI enforcement database: penalty orders, directions within 5 years
- IPO dates and lock-in expiry schedules from NSE/BSE listing history

## 8. LLM steps (qualitative rules only)

| Owner rule (verbatim) | Question to the model | Output | Scored how |
|---|---|---|---|
| “If a company's story changes — a big acquisition, a new business I don't understand — I sell” | How should the system detect material story change or new business outside owner's expertise? | Model scores narrative coherence (0–1 scale) by comparing entry thesis to recent Reg 30 M&A/segment announcements and management commentary. Outputs change_score and two evidence claims. | change_score ≥ 0.65 triggers manual review alert; later calibrated against post-announcement 3-month returns vs index as secondary validation (not live veto without owner approval). |

## 9. Ambiguities — owner answers needed

Answer in place (edit this file) or in chat. Where you say “I don't know” the assumed default stands and becomes a backtest sweep parameter.

1. **When you say 'profitable for several years', do you mean 3 years, 4 years, or 5 years of consecutive PAT > 0?**
   - assumed default: 3 consecutive fiscal years
   - why it matters: 5 years excludes IPOs and turnarounds; 2 years permits cyclicals. Affects universe size by ~30–50%.
2. **What is 'a big chunk' for promoter ownership? Is 35%, 40%, 45% or 50% the minimum threshold?**
   - assumed default: 40% promoter stake minimum
   - why it matters: At 35%, PE/institutional-dominated small caps qualify; at 50%, only closely-held names. 40% is de facto control threshold in India.
3. **For 'low debt', should the cap be Debt/Equity ratio or another metric (e.g., Debt/EBITDA ≤ 2x, Interest Coverage ≥ 4x)?**
   - assumed default: Debt/Equity ≤ 0.5x
   - why it matters: D/E is simple and observable; D/EBITDA is more informative but requires EBITDA quality checks. 0.5 admits sound small caps; 0.3 is very restrictive.
4. **When promoters sell, should any size transaction trigger review, or only sales above a threshold (e.g., >5% of promoter holding)?**
   - assumed default: Any promoter open-market sale ≥ ₹10 lakh in 90 days triggers review; bulk deals >₹10 crore trigger immediate exit
   - why it matters: Tiny trims vs strategic exits. Default is sensitive; higher threshold misses important signals.
5. **If a stock doubles and you sell 50%, what happens to the remaining 50%? Do you re-screen it against entry rules?**
   - assumed default: Remaining 50% held at original thesis unless exit rules fire; not re-screened on price alone
   - why it matters: Clarifies 'let winners run' bias. Determines if a now-expensive stock (P/E 25) with ≥15% growth is kept or sold.
6. **At the 2–3 year re-check, do you re-apply all entry filters (P/E, growth, promoter, debt) or only check for red flags?**
   - assumed default: At 24 months, manual re-evaluation optional; at 36 months, hard time-stop triggers re-screening of all entry rules
   - why it matters: Determines if a re-rated (expensive) stock is held if growth persists, or sold by rule.
7. **You said skip 'listed in the last two years'. Does this mean 2 years from today or from backtest date (point-in-time)?**
   - assumed default: Two years from backtest/entry date (point-in-time); controls for lock-in expiry supply shocks
   - why it matters: Prevents lookahead bias and avoids 6/18-month post-IPO lock-in expiry events.
8. **For auditor changes, should mid-term resignation exclude the company, or only the normal AGM rotation?**
   - assumed default: Mid-term resignation (Reg 30 within results window) excludes; planned AGM rotation is permitted
   - why it matters: Mid-tenure exits are SEBI red flags. Planned rotations are mechanical. Default treats former as veto.
9. **What is 'any SEBI case'? Should minor penalties (late-filing fines) exclude, or only substantive enforcement?**
   - assumed default: Exclude if SEBI issued penalty ≥₹10 lakh or direction on substantive violations (insider trading, disclosure, accounting) within 5 years
   - why it matters: Minor fines are noise; substantive enforcement signals governance risk and legal drag.
10. **If both exit conditions fire (stock doubles AND promoter sells same week), which takes priority?**
   - assumed default: Promoter selling = full exit immediately; overrides doubling rule
   - why it matters: Promoter selling often precedes declines; default biases toward the stronger signal.
11. **Are the 8–10 stocks equal-weight (rebalanced quarterly) or allowed to drift with prices?**
   - assumed default: Equal weight at entry; allowed to drift; no forced rebalancing (turnover minimized)
   - why it matters: Rebalancing adds costs; drift is passive. Default is passive-only entry weighting.

## 10. Risks and known biases

- **Survivorship bias**: universe from NSE ₹500–10,000 crore mainboard. Small/mid caps delist and merge; delisting-inclusive price history mandatory.
- **Lookahead / restatement**: fundamentals must be as first reported on Reg 33 filing date (45 days post-quarter), not restated. Use point-in-time snapshots by results date.
- **Data availability**: shareholding patterns, pledge disclosures and promoter trades reliable from NSE/BSE since ~2010 for mainboard. Pre-2010 data sparse.
- **Liquidity and circuit limits**: ₹500–10,000 crore band includes illiquid names with 20-day ADV < ₹5 crore. 50% exits face slippage. 2% daily circuit can block exits.
- **IPO-lock timing**: promoter lock-in expires 6 months post-listing; anchor at 30/90 days. 24-month filter assumes accurate listing dates from NSE.
- **Promoter pledge mechanics**: pledge rises can trigger lender invocation (not publicly disclosed). Rises >50% of holding flagged as veto; actual invocations disclosed post-facto.
- **Narrative-change LLM risk**: model assessment of 'story change' is subjective; high false-positive/negative risk. Default triggers manual review, not automated exit.
- **Results-season timing**: results drop within 45-day post-quarter window; entry/exit off-limits 21 days post-quarter-end (Reg 29 blackout).
- **Cash-flow quality**: owner does not explicitly screen CFO/PAT or RPT growth; PAT>0 with CFO/PAT <0.6 for years is hidden red flag. Secondary screen recommended.

## 11. Parameter sweep table

| Parameter | Rule | Default | Sweep | Unit |
|---|---|---|---|---|
| `pe_max` | entry: “Cheap to me is a P/E below 15” | 15 | 10 – 20 | x |
| `k` | entry: “I look for companies that are cheap and have been profitable for several years” | 3 | 2 – 5 | years |
| `g_min` | entry: “I also want sales growing, say 15% a year or more over the last three years” | 15 | 10 – 25 | % |
| `lookback_years` | entry: “I also want sales growing, say 15% a year or more over the last three years” | 3 | 2 – 5 | years |
| `ps_min` | entry: “The promoters should own a big chunk of the company and should not have pledged” | 40 | 30 – 55 | % |
| `de_max` | entry: “Debt should be low — I don't like companies with too much debt” | 0.5 | 0.3 – 1 | x |
| `target_multiple` | exit: “When the stock has doubled I sell half” | 2 | 1.5 – 3 | x |
| `sell_fraction` | exit: “When the stock has doubled I sell half” | 0.5 | 0.25 – 1 | fraction |
| `lookback_days` | exit: “If the promoters start selling their shares, I get out completely” | 90 | 30 – 180 | days |
| `h_min` | exit: “Otherwise I hold for two or three years and then re-check” | 24 | 12 – 36 | months |
| `h_max` | exit: “Otherwise I hold for two or three years and then re-check” | 36 | 24 – 60 | months |

## 12. Provenance

- Source: `docs/strategies/intake/example-questionnaire.md` sha256 `171340272cec78cd9494ad70943f7e536796716c54d572b064be8613c3f339fa`
- Model: `us.anthropic.claude-haiku-4-5-20251001-v1:0`; tokens in/out: 9793/9580 (cache read 15211, write 15211); chunks: 1
- Skills: agent.strategy_elicitor@f613dd1e-e116-4a55-bbf8-11083e4178d2, seed.08-india-markets@c55a5ebe-a18c-4ef4-8ec0-b1b098c16990, seed.10-analyst-standards@1f235c0e-7c58-413f-adbd-d2378b6276e6
- Elicited: 2026-09-20T00:35:50.149211+00:00; elicitor v1; stub: no; injection suspected: no
- Machine-readable copy: `docs/strategies/example_questionnaire-spec.json`
