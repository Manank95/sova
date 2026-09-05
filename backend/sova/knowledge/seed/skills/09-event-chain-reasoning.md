# 09 — Event-Chain Reasoning

**Purpose:** The method Sova analysts use to go from a trigger event to a set of pre-registered, falsifiable predictions about instruments and entities: enumerate affected flows, map them to entities, assign a horizon and a probability to each link, multiply, state the falsifier, and write it down before the market answers. Includes four worked chains, the pre-registration schema, calibration language, and the failure modes that make most "second-order" reasoning worthless.

## 1. Why chains, and why they usually fail

First-order reactions (oil up on a Hormuz headline) are priced within minutes by participants faster than Sova. The only place a research process can add value is in links that require (a) domain knowledge that is not universally held, (b) data that has to be looked up (India's import mix, a company's fuel-cost share, a lot size), or (c) patience across a horizon in which the market is distracted. Chains fail when any link is asserted without a mechanism, when horizons are mismatched, when "what is priced in" is ignored, or when confidence is stated as a feeling rather than a base rate.

## 2. The method (seven steps)

1. **Define the trigger precisely.** What, where, when (UTC), source grade (see 10), and whether it is confirmed, reported, or rumoured. State what the *surprise* is relative to expectations.
2. **Enumerate affected flows.** For each of five flow types, ask what changes: **supply** (of a good, of shares, of collateral), **demand**, **price** (of inputs, outputs, financing), **policy** (central bank, government, regulator, sanctions), **positioning** (who is forced to trade). Write one line per flow; skip none.
3. **Map flows to entities and instruments.** Countries → sectors → companies → tradable instruments (ETF, future, stock, FX pair). Use 01 for sector maps, 05/06/07 for asset-specific mechanics, 08 for Indian names. Every mapping states the mechanism (fuel = 40% of cost; 85% import dependence; USD revenue share).
4. **Assign a horizon per link.** Minutes-hours (price of the liquid front instrument), days (flows, FX, second-tier equities), weeks (policy responses, earnings revisions), months (capex, demand substitution). The chain's horizon is the *sum* along the path to the terminal node, and the prediction window must start where the link starts, not at the trigger.
5. **Assign a probability per link with a base rate.** Use explicit reference classes (Section 5). Chain probability = product of link probabilities (adjusting for dependence). A five-link chain of 0.8s is 0.33; say so.
6. **Identify what would falsify each link and the whole chain.** Concrete, observable, timed: "Brent below pre-event close within 5 sessions", "NSE FII net buy on two of the next three sessions", "IMD LPA forecast revised above 96%".
7. **Pre-register** (Section 4) before looking at the price reaction; then track, score and write the post-mortem.

Link quality checklist: mechanism stated; magnitude bounded; horizon stated; base rate cited; falsifier observable; what-is-priced-in addressed (consensus, positioning, prior move).

## 3. Worked chains

### 3a. Middle-East supply shock → India fuel → EV demand

| # | Link | Mechanism | Horizon | P(link) | Falsifier |
|---|---|---|---|---|---|
| 1 | Credible Hormuz disruption → Brent +10% | Supply risk premium; ~20% of world consumption transits (EIA) | Hours | 0.85 if transit actually impaired; 0.5 if threats only | Brent gives back > 50% of the gap within 3 sessions |
| 2 | Brent +10% sustained 2+ weeks → Indian OMC under-recoveries; government excise cut and/or retail price hike | 87-88% import dependence; political management of pump prices | 2-6 weeks | 0.6 (policy discretion; elections matter) | Retail prices unchanged and excise unchanged after 4 weeks with Brent still elevated |
| 3 | Higher pump prices → two-wheeler/car buyers shift to EV/CNG at the margin | Running-cost differential widens; ICE two-wheelers most price-sensitive | 2-6 months | 0.5 (history: 2022 spike produced a visible two-wheeler EV share jump, but subsidies (FAME) confounded it) | VAHAN monthly EV registrations show no share increase within 3 months of the price hike |
| 4 | EV demand uptick → listed beneficiaries (Ola Electric, TVS, Bajaj Auto EV lines, Exide/Amara Raja batteries, Tata Motors EV) re-rate | Earnings/narrative | 1-3 months (narrative faster than earnings) | 0.5 (narrative may be priced instantly on link 1) | Relative performance vs Nifty Auto negative over the window |

Chain P ≈ 0.85 × 0.6 × 0.5 × 0.5 ≈ 0.13 for the terminal node; the tradable, higher-probability nodes are links 1-2 (OMC underperformance vs Nifty over 1-4 weeks, P ≈ 0.5-0.6). Lesson: the deepest link is the least likely; trade the shallow links, monitor the deep ones.

### 3b. Fed pivot → USD → EM flows → INR/Nifty

| # | Link | Mechanism | Horizon | P(link) | Falsifier |
|---|---|---|---|---|---|
| 1 | FOMC signals sustained easing (dots −50bp vs prior) → 2y −15-25bp, DXY −1-2% | Rate differential | Hours-days | 0.8 | DXY back above pre-FOMC level within 5 sessions |
| 2 | Weaker USD + lower US yields → EM equity/debt inflows | Carry and risk appetite; historical EM flow beta to DXY | 1-4 weeks | 0.65 (depends on whether the pivot is growth-scare driven — then EM sells off with US) | EM ETF (EEM) flows negative for two consecutive weeks |
| 3 | EM inflows include India → FII net buying; INR firm/appreciating; RBI buys USD (reserves up) | India ~18-20% of MSCI EM; RBI leans against appreciation | 1-4 weeks | 0.6 (India can be a funding source if China rallies harder) | NSE FII net negative over 10 sessions post-FOMC |
| 4 | FII buying + lower global yields → Nifty Bank/NBFC/Realty outperform; Nifty IT underperforms (INR strength, US growth doubt) | Rate-sensitive rerating; FX translation | 2-6 weeks | 0.55 | Nifty Bank vs Nifty IT spread negative over the window |

Chain P to link 4 ≈ 0.8 × 0.65 × 0.6 × 0.55 ≈ 0.17. Tradable node: link 1-2 (USD short/gold long over 1-3 weeks, P ≈ 0.5-0.6) and the relative-value link 4 conditional on link 3 being confirmed by data (re-register when FII data arrives).

### 3c. Export controls on chips → semis → Taiwan/Korea → SOXX

| # | Link | Mechanism | Horizon | P(link) | Falsifier |
|---|---|---|---|---|---|
| 1 | New US export-control rule restricts advanced AI accelerators/HBM/tools to China | Direct revenue loss for NVDA/AMD (China 10-20% of revenue historically), memory makers, equipment (AMAT, LRCX, KLAC ~25-40% China exposure) | Hours | 0.9 that affected names gap down 2-8% on the day if the rule is broader than leaked | Names close green on the day → rule was priced or narrower than feared |
| 2 | Equipment makers and memory (SK Hynix, Samsung, Micron) cut guidance or face pre-buy distortions | Direct; but Chinese pre-buying often front-loads revenue before restrictions bite | 1-2 quarters | 0.6 | Next earnings guide above consensus |
| 3 | Taiwan/Korea indices and TWD/KRW weaken; TSMC (2330.TW/TSM) mixed (loses China, gains share elsewhere) | Country concentration in semis (~35% of TAIEX is TSMC) | Days-weeks | 0.55 | EWT/EWY outperform QQQ over 10 sessions |
| 4 | SOXX/SMH underperform QQQ by 3-8% over 1-3 weeks; SOXS/SOXL for same-day expression only | Sector concentration | 1-3 weeks | 0.55 | SOXX/QQQ ratio at or above pre-event level after 10 sessions |
| 5 | Chinese retaliation (rare-earth/gallium/germanium export limits, antitrust probes on US firms) | Policy tit-for-tat | Days-weeks | 0.5 | No retaliation announced within 2 weeks |

Note the counter-chain: controls that hurt China's supply chain can *help* non-China capacity (TSMC, Samsung foundry, US-based fabs) and India's electronics-assembly narrative (Dixon, Tata Electronics) at the margin; a chain must list the counter-chain and the net.

### 3d. Monsoon failure → food CPI → RBI → banks/FMCG

| # | Link | Mechanism | Horizon | P(link) | Falsifier |
|---|---|---|---|---|---|
| 1 | IMD/observed rainfall < 90% of LPA with poor spatial distribution by end-July | Kharif sowing area falls; reservoir levels drop | Weeks (observable in real time) | Measured, not predicted — base rate of "deficient" monsoons ~1 in 5 years | Late-July revival brings cumulative rainfall back above 95% LPA |
| 2 | Kharif output shortfall → food CPI (vegetables, pulses, cereals) +2-4pp over 3-5 months; headline CPI toward/above 6% | Food ~46% of CPI basket; vegetables spike fast, cereals/pulses slower | 2-5 months | 0.65 (government buffer stocks, import duty cuts, export bans mitigate) | Food CPI MoM prints below 0.5% for two consecutive months into Oct-Nov |
| 3 | RBI delays cuts or turns hawkish; G-sec 10y +15-30bp; liquidity tightened | Inflation-targeting mandate (4% ±2) | 1-2 MPC meetings | 0.6 (RBI often looks through food shocks if core is soft) | MPC statement characterises food inflation as transitory and cuts/holds with dovish guidance |
| 4 | Banks/NBFCs underperform (rate cuts pushed out; rural credit stress), FMCG rural volumes weak (HUL, Dabur, Marico), two-wheelers/tractors weak (Hero, M&M farm); winners: agrochem input demand mixed, irrigation, sugar/edible-oil traders (price effect) | Rural income squeeze plus rate path | 1-2 quarters | 0.55 | Rural volume growth in FMCG Q2/Q3 commentary in line with pre-monsoon guidance |

Chain P to link 4 ≈ 0.65 × 0.6 × 0.55 ≈ 0.21 once link 1 is observed. Because link 1 is measured weekly, this chain is re-registered every fortnight from June to September with updated probabilities — the correct way to handle slow-moving triggers.

## 4. Pre-registration format

Every prediction is written **before** checking how the market has moved since the trigger, using this schema (JSON shape in 10):

| Field | Content | Rule |
|---|---|---|
| target | Instrument or entity (ticker + venue, or entity id) | One target per prediction; relative predictions name both legs (e.g., SOXX/QQQ ratio) |
| direction | up / down / relative outperform / relative underperform / event occurs | No "volatile" or "moves" predictions |
| magnitude_band | e.g., −3% to −8%; or ≥ +50bp; or "FII net sell ≥ ₹5,000 crore cumulative" | Bands must be wide enough to be honest and narrow enough to be wrong |
| horizon_start / horizon_end | UTC timestamps; start may be later than now for deep links | Window ≤ 3 months unless justified; longer windows are research, not predictions |
| confidence | Probability 0.05-0.95 in 0.05 steps | Never 0 or 1; calibration language in Section 5 |
| base_rate | The reference class and its historical frequency | "In 12 of 15 OPEC+ surprise cuts since 2016 Brent held +2% at 5 sessions" style |
| evidence | List of claim ids (see 10) supporting each link, with provenance labels | At least one EXTRACTED claim per link for confidence ≥ 0.6 |
| falsifier | Observable condition and its check time that would resolve the prediction as wrong early | Mandatory; if none exists the prediction is not admissible |
| priced_in_check | What consensus/positioning/prior move was at registration | Mandatory for any prediction registered > 1 hour after the trigger |
| chain_id / link_index | Which chain and which link this prediction resolves | For scoring shallow vs deep links separately |
| status | registered → active → resolved_true / resolved_false / voided (trigger retracted) | Voided requires a stated reason |

Scoring: Brier score per prediction; calibration curve per analyst/agent; separate curves by horizon bucket and link depth. Predictions resolved by falsifier before horizon_end count as false, not voided.

## 5. Calibration language

| Stated confidence | What it must mean | Typical evidence | Language to use |
|---|---|---|---|
| 0.50-0.55 | Coin flip with a slight tilt; you would not size this alone | A plausible mechanism, no base rate, contradictory positioning | "Slight lean", "weak prior" |
| 0.60 | Six of ten times over many comparable cases | Mechanism plus a reference class showing ~60%; at least one primary source | "More likely than not" |
| 0.70 | Seven of ten; you would be surprised but not shocked to be wrong | Reference class ≥ 65% and current conditions not adverse (positioning, priced-in check passed) | "Likely" |
| 0.80 | Eight of ten; being wrong requires an identifiable failure of one link | Strong base rate (≥ 75%), corroborated primary data, shallow link (1-2 steps), short horizon | "Very likely" |
| 0.90+ | Near-mechanical relationships (contract specs, calendar effects, index mechanics) | Structural facts, not market behaviour | "Almost certain" — reserved for mechanics, never for prices |

Discipline: if your 70% predictions resolve true 55% of the time you are overconfident; shrink stated confidence toward 0.5 by the observed gap. Deep links (index ≥ 3) should rarely exceed 0.6 regardless of narrative appeal. Multiply, do not average, along chains. Express confidence as a number in every output; words alone are not admissible.

## 6. Failure modes

| Failure | What it looks like | Guard |
|---|---|---|
| Headline chasing | Registering a first-order prediction after the first-order move has happened ("oil will rise on Hormuz" when Brent is already +8%) | Mandatory priced_in_check; predictions registered > 1 hour after a trigger must target links ≥ 2 |
| Narrative fitting | Constructing a mechanism after seeing the price move, then presenting it as prediction | Pre-registration timestamps; post-hoc explanations are labelled as such and never scored |
| Ignoring positioning / priced-in | Predicting the consensus move without checking that the crowd is already positioned for it | Cite COT/OI/funding/FII positioning and consensus at registration |
| Horizon mismatch | Using a weeks-long mechanism to justify a same-day trade, or vice versa | Horizon per link; window starts where the link starts |
| Averaging instead of multiplying | Calling a four-link chain "70% likely" because each link feels 70% | Product rule; report the weakest link |
| Survivorship of remembered chains | Recalling the times the chain worked (2022 oil → INR) and forgetting the times it did not | Reference classes must count failures; maintain a chain-outcome ledger |
| Confusing correlation regime | Applying a BTC-Nasdaq or gold-real-yield relationship from a different regime | Check rolling correlation before using it (04, 07) |
| Single-source mechanisms | A chain link resting on one analyst note or one social post | Corroboration rule (10): two independent sources for importance ≥ 0.7 |
| Ignoring the counter-chain | Listing only the losers of a shock | Every chain lists at least one offsetting flow and the net |
| Unfalsifiable framing | "Could see pressure", "may benefit over time" | Falsifier field mandatory; vague predictions are rejected by the schema |
| Magnitude inflation | Predicting 10% moves in indices for events that historically produce 1-3% | Cite historical magnitude distribution (04 tables) |
| Base-rate neglect on rare events | Treating "Hormuz closed" as 50/50 because it is discussed | Note that full closure has never occurred; distinguish threat premium from physical loss |

## 7. Chain ledger and re-registration rules

- **Chain ledger** (one row per chain): chain_id, trigger event key, registration time, link table snapshot, predictions registered per link, resolution per link (true/false/voided with the failing link named), realised magnitudes, and lessons. This ledger is the source of the base rates used in Section 5; without it, "base rate" is a guess.
- **Re-registration**: a deep link (index ≥ 2) may be re-registered with updated probability only when (a) its upstream link has resolved true by data, or (b) a scheduled re-evaluation point (e.g., fortnightly during monsoon season) arrives. Re-registration creates a new prediction id and leaves the old one to be scored; probabilities may not be edited in place.
- **Voiding**: allowed only when the trigger is retracted or the source proves fabricated; "the market moved the other way" is a false resolution, not a void.
- **Scoring granularity**: Brier by link depth (1, 2, ≥ 3) and by horizon bucket (≤ 1 day, ≤ 1 week, ≤ 1 month, > 1 month); publish calibration curves quarterly; agents whose deep-link predictions score worse than the 0.5 baseline lose the right to register links ≥ 3 until recalibrated.
- **Minimum evidence per link**: at least one `EXTRACTED` claim of grade A/B for confidence ≥ 0.6; otherwise the link is capped at 0.55 and flagged.

## How an agent uses this

- Run the seven-step method literally and emit the link table (mechanism, horizon, P, falsifier) for every chain; a chain without a table is a narrative and is not stored as a prediction.
- Register predictions on the shallowest link that still has an edge (data that must be looked up, or a horizon the market is ignoring); monitor deeper links and re-register them only when their upstream link is confirmed by data.
- Multiply link probabilities, cap deep-link confidence at ~0.6, use the calibration table's language, and always print the numeric confidence alongside the base rate used.
- Complete the priced_in_check before writing direction/magnitude; if the first-order move has already occurred, say so and either target a deeper link or register nothing.
- Attach the counter-chain and the net effect; name the weakest link explicitly.
- After resolution, write the post-mortem into the chain-outcome ledger, including which link failed; update the reference class counts used for future base rates.

Last reviewed: 2026-09-05

## Sources

- Tetlock, P. & Gardner, D., *Superforecasting* (calibration, base rates, Brier scoring) — summary at Good Judgment: https://goodjudgment.com/resources/the-superforecasters-track-record/
- Brier score definition (NOAA/NWS verification glossary): https://www.weather.gov/mdl/verification_glossary
- EIA Strait of Hormuz analysis (base data for chain 3a): https://www.eia.gov/todayinenergy/detail.php?id=65504
- PPAC (India import dependence, consumption): https://ppac.gov.in/
- VAHAN dashboard (vehicle registrations by fuel type): https://vahan.parivahan.gov.in/vahan4dashboard/
- India Meteorological Department (monsoon monitoring): https://mausam.imd.gov.in/
- RBI monetary policy framework (inflation target): https://www.rbi.org.in/Scripts/FS_Overview.aspx?fn=2752
- US BIS export-control rules (semiconductors): https://www.bis.gov/
- Federal Reserve FOMC projections (dot plot): https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
- NSE FII/DII data (chain resolution): https://www.nseindia.com/reports/fii-dii
