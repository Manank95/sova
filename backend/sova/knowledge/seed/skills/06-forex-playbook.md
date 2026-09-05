# 06 — Forex Playbook

**Purpose:** Equip agents to read currency moves as macro and risk signals and to model USD/INR specifically: what drives the majors, how the dollar index is built, how the RBI manages the rupee, how JPY carry unwinds propagate to equities, how the CNY fix works, and typical daily ranges so that "big move" is defined numerically. Sova rarely trades FX directly; it uses FX as the transmission layer between US macro and Indian assets.

## 1. Majors and INR — one-line character sheets

| Pair | Convention | What it mostly reflects | Typical daily range (ADR, heuristic 2024-26) | Notes |
|---|---|---|---|---|
| EUR/USD | USD per EUR | Fed-ECB differential, eurozone growth, energy prices (EUR is an energy importer), risk sentiment (mild) | 60-90 pips (0.6-0.8%) | 57.6% of DXY; DXY moves are largely EUR/USD inverted |
| USD/JPY | JPY per USD | US-Japan yield differential (10y UST − 10y JGB), BoJ policy, carry positioning, MoF intervention (defended ~150-162 in 2022-24) | 100-150 pips (0.7-1.0%) | Global carry barometer; falls sharply in risk-off |
| GBP/USD | USD per GBP | BoE path, UK fiscal credibility (gilt episodes), risk sentiment | 80-120 pips | Higher beta than EUR |
| USD/CHF | CHF per USD | Safe haven, SNB intervention, eurozone stress | 50-80 pips | CHF strength = European risk-off |
| AUD/USD | USD per AUD | China growth, iron ore/copper, RBA, global risk appetite | 50-80 pips | Cleanest liquid "risk-on/China" proxy |
| USD/CAD | CAD per USD | Oil prices (inverse), BoC-Fed differential, US growth | 60-90 pips | Oil beta useful as a cross-check on crude moves |
| NZD/USD | | Dairy, RBNZ, risk | 50-80 pips | |
| USD/CNY (onshore) / USD/CNH (offshore) | CNY per USD | PBoC fixing and ±2% band, China growth/deflation, trade policy, capital controls | 100-300 pips onshore; CNH wider | CNH−CNY spread widening = pressure the PBoC is resisting |
| USD/INR | INR per USD | Oil import bill, FII flows, USD trend, RBI intervention, inflation differential (~2-3%/yr structural depreciation) | 10-30 paise (0.1-0.35%) | Managed float; low realised vol; step moves when RBI steps back |
| USD/KRW, USD/TWD | | Semiconductor cycle, exporter hedging | | Useful cross-check for semis shocks |
| USD/BRL, USD/ZAR, USD/MXN, USD/TRY | | High-beta EM: commodities, carry, politics | 0.8-1.5% | EM FX index proxies for risk-off intensity |

## 2. Drivers — the hierarchy

1. **Rate differentials (expected path, not spot rate):** 2-year yield spread between the two countries explains most G10 moves over weeks-months. A hawkish surprise moves the currency via the front end.
2. **Growth differentials:** relative PMI/GDP surprises → equity inflows → currency (US exceptionalism 2022-24).
3. **Terms of trade:** commodity exporters (AUD, CAD, NOK, BRL, ZAR) strengthen with their exports; importers (INR, JPY, EUR, KRW, TRY) weaken when oil/gas rise.
4. **Risk sentiment:** in risk-off, USD, JPY, CHF strengthen; AUD, EM FX weaken. The USD is on the "left side of the smile" (see 04 Section 4).
5. **Positioning and flows:** CFTC COT for G10; FII/FPI data for INR; corporate hedging seasonality (fiscal year-ends); month-end fixes (London 16:00 fix has predictable rebalancing flow).
6. **Intervention and policy:** RBI (continuous), BoJ/MoF (episodic, verbal then actual), PBoC (fix), SNB, occasional coordinated action. Intervention changes the *distribution* of outcomes (fat tail when it stops), not the trend.
7. **Fiscal credibility / politics:** gilt crisis (Sep 2022), Turkish policy, US debt-ceiling and tariff episodes (2025) show that fiscal/policy shocks can dominate rates for weeks.

## 3. DXY composition

| Currency | Weight |
|---|---|
| EUR | 57.6% |
| JPY | 13.6% |
| GBP | 11.9% |
| CAD | 9.1% |
| SEK | 4.2% |
| CHF | 3.6% |

Geometric-weighted; base March 1973 = 100; only change was the 1999 euro substitution. Implications: DXY is a Europe-heavy index — it can rise on a euro-specific problem while the dollar is flat against Asia and EM; it excludes CNY, MXN, KRW, INR entirely. For EM and India analysis use the Fed's broad trade-weighted dollar or an EM FX index (JPM EMCI, MSCI EM Currency) alongside DXY.

## 4. USD/INR specifics

### 4a. Managed float
- The RBI does not target a level but leans against volatility on both sides, using spot sales/purchases, forwards, the NDF market (since 2020), and occasionally administrative measures. Result: realised vol ~3-5% annualised (among the lowest in EM) punctuated by step moves when the RBI tolerates a new range (e.g., 2022 tightening cycle, 2024-25 when the rupee was allowed to depreciate toward 85-88 (verify current range)).
- Reserves ~$650-700 bn (2025-26, verify) including a large forward book; the Weekly Statistical Supplement (Fridays 17:00 IST) shows reserve changes = intervention footprint (adjusted for valuation).
- Structural trend: INR depreciates ~2-4%/yr against USD on average over decades (inflation differential); a flat year is effectively appreciation in real terms.

### 4b. Flow drivers
| Driver | Direction for INR | Data | Notes |
|---|---|---|---|
| FII/FPI equity and debt flows | Inflows strengthen | NSE daily provisional (FII/DII), NSDL FPI monitor (daily/fortnightly), CDSL | $1-2 bn/day of selling is a heavy day; debt inflows rose after JP Morgan GBI-EM inclusion (June 2024 onward) |
| Oil import bill | Higher crude weakens | PPAC monthly; every +$10/bbl ≈ +$13-16 bn/yr (heuristic) | OMC dollar demand is lumpy and often met by RBI |
| Trade deficit (goods) | Wider weakens | Monthly ~15th | Gold imports are the swing item |
| Services exports and remittances | Support | RBI BoP quarterly; remittances ~$125-135 bn/yr (verify) — world's largest recipient | Steady, partly offsets goods deficit |
| FDI and ECB (external commercial borrowing) | Support/hedging demand | RBI monthly | Corporate hedge ratios matter in stress |
| Dollar index / global risk | Broad USD strength weakens INR but less than peers (beta ~0.3-0.5 to EM FX index, heuristic) | DXY, EM FX index | INR out/underperformance vs peers is itself a signal of domestic stress or RBI stance |
| RBI policy and liquidity | Rate hikes/hawkish tilt support; CRR/OMO liquidity ops affect forwards | MPC calendar | Forward premia (1y ~1.5-2.5%) reflect rate differential and RBI forward book |

### 4c. NDF market and reading the open
- Offshore non-deliverable forwards (Singapore, London, Dubai, NY) trade around the clock and price weekend/overnight news; the 1-month NDF vs onshore spot at 09:00 IST gives the expected gap. Since 2020 Indian banks may participate in NDF, which narrowed but did not eliminate the onshore-offshore basis; a widening basis = offshore pressure the RBI is resisting.
- Onshore interbank ~09:00-17:00 IST; currency futures (NSE/BSE) 09:00-17:00 IST require underlying exposure for large positions. Fix: the FBIL reference rate is published ~13:30 IST.

### 4d. What an INR move tells you
- INR weakens on a day when DXY is flat and oil is flat → domestic flow (FII selling, corporate dollar demand) or RBI stepping back → check NSE FII data at ~18:00 IST.
- INR stable while EM FX sells off → RBI intervening heavily → watch for a delayed catch-up move and for tighter rupee liquidity (call rates up) in the following days.
- Sharp INR strength on FII inflows without RBI absorption is rare; the RBI typically buys dollars into inflows, so equity inflows show up more in reserves than in the rate.

## 5. JPY carry unwind dynamics

- Carry trade: borrow JPY at ~0-0.5%, invest in higher-yielding assets (USD deposits, US equities/tech, MXN, INR, BRL). It earns the differential slowly and is short volatility. Trigger conditions: BoJ hawkish surprise, weak US data (differential narrows), or a risk-off shock that raises vol and forces deleveraging.
- Reference episode: BoJ hike to 0.25% on 31 Jul 2024 followed by a weak NFP on 2 Aug; USD/JPY fell from ~162 (early July) to ~142 (5 Aug), Nikkei −12.4% on 5 Aug, VIX briefly > 60, Nasdaq and BTC sold hard, INR and other EM barely moved because the RBI absorbed it. Recovery in equities took ~2 weeks; USD/JPY did not revisit 160.
- Propagation order: USD/JPY ↓ → Nikkei ↓ (exporters) → US futures ↓ (deleveraging of levered longs) → crypto ↓ (24/7 liquidation) → EM FX ↓ (funded positions closed) → gold initially ↓ (liquidity), then ↑.
- Early-warning: CFTC yen shorts at extremes; USD/JPY breaking 50-day trend after a long carry rally; BoJ communications on "excess volatility"; MoF verbal intervention (Kanda/Mimura-style) marks levels the authorities dislike.
- For Sova: a fast USD/JPY drop of > 2% in a session is a global deleveraging alarm that should tighten risk on all long-beta positions (TNA, SOXL, BTC momentum) regardless of their own theses.

## 6. CNY fixing
- PBoC publishes the USD/CNY central parity at 09:15 CST (01:15 UTC) each trading day; onshore spot may trade ±2% around it. The fix incorporates the prior close, overnight basket moves, and a discretionary "countercyclical factor". A fix stronger than models predict = PBoC resisting depreciation; a series of weaker fixes = tolerating it (often ahead of tariffs or to support exports).
- CNH (offshore Hong Kong) trades freely; CNH weaker than CNY by > 200-300 pips signals pressure. State-bank dollar selling and tightening of CNH liquidity (HIBOR spikes) are intervention tools.
- CNY weakness spills to Asian FX (KRW, TWD, MYR, INR) via competitiveness and sentiment; a large deliberate devaluation (Aug 2015) is a global risk-off trigger.

## 7. Reading FX as a risk signal for equities

| Observation | Read | Action for Sova |
|---|---|---|
| AUD/JPY falling > 1% in a day | Global risk-off / China worry | Reduce beta; check Nasdaq futures and BTC for confirmation |
| USD/JPY falling fast (> 1.5-2%) | Carry unwind / deleveraging | Treat as alarm for all leveraged longs |
| DXY up with US yields up, equities up | Right side of smile (US growth) | EM/India relative underperformance; Nifty IT relative outperformance |
| DXY up with yields down, equities down | Left side (crisis) | Everything down; gold down first then up; no dispersion trades |
| DXY down, gold up, yields down | Easing/pivot regime | EM inflows, INR firm, Nifty Bank/Realty up; BTC up |
| EM FX index falling while INR stable | RBI leaning in | Delayed INR catch-up risk; tighter INR liquidity |
| CNH weakening beyond fix trend | China stress or policy devaluation | Metals, AUD, Asian exporters down; Indian metals down |
| CHF strength + EUR weakness | European stress | Check European banks and peripheral spreads |
| USD/INR NDF gap > 0.3% at 09:00 IST | Overnight external shock priced | Expect FII selling, bank/NBFC weakness at open |

## 8. Position and conviction sizing in FX terms

- Define "big move" numerically per pair using the ADR table: 1.5× ADR is notable, 2.5× ADR is a regime event. For USD/INR a 0.5% day is a regime event; for USD/JPY it is a normal day.
- Correlations are regime-dependent: EUR/USD vs DXY ≈ −0.95 always; USD/INR vs DXY ~0.3-0.6; USD/JPY vs Nasdaq positive in carry regimes and near zero otherwise. Re-estimate over 20-60 sessions before using a correlation in a chain.
- Leverage in FX is extreme by default; Sova expresses FX views through liquid ETFs or as inputs to equity/commodity chains, not through leveraged spot.

## 9. Translation arithmetic and intervention playbooks

### 9a. Arithmetic every agent should be able to do
- **USD return of an Indian asset** ≈ INR return − INR depreciation (log-additive). Nifty +8% with USD/INR from 84 to 88 (−4.5% INR) ≈ +3.1% in USD; FIIs judge India on the USD number.
- **Import-bill sensitivity**: India crude imports ~4.9 mb/d × 365 ≈ 1.79 bn bbl/yr; +$10/bbl ≈ +$17.9 bn gross, ~$13-16 bn net of product exports (heuristic) ≈ 0.3-0.4% of GDP.
- **Exporter margin**: an IT services firm with ~55-60% USD revenue and mostly INR costs gains roughly 25-40 bp of EBIT margin per 1% INR depreciation before hedges (hedge books of 6-12 months delay the effect).
- **Pip value**: standard lot of EUR/USD = $10/pip; USD/JPY = ¥1,000/pip (÷ USD/JPY for USD); USD/INR futures (NSE, $1,000 lot) = ₹0.25 per 0.0025 tick.
- **Carry**: annualised carry ≈ rate differential; USD/INR 1y forward premium ~1.5-2.5% means a USD long financed in INR pays that much per year (heuristic).
- **ADR multiples**: move / ADR; > 1.5 notable, > 2.5 regime.

### 9b. Intervention playbooks by central bank
| Bank | Trigger | Typical action | Tell | Market implication |
|---|---|---|---|---|
| RBI | Volatility, disorderly moves, defending a range around round numbers | Spot sales/purchases via state banks; forwards; NDF; occasional macro-prudential steps | Reserve changes in WSS; forward-book data; dealer talk of "state-run banks selling dollars" | Compresses realised vol; step moves when the range shifts; INR liquidity tightens after large dollar sales |
| BoJ/MoF | Rapid yen weakness (e.g., > 10 yen in weeks), "excessive/speculative" language | Verbal warnings → rate checks → spot intervention (tens of billions USD per episode: 2022, 2024) | Statements from the vice-minister for international affairs; sudden 2-3% yen spikes in thin hours | Marks a level; not a trend change unless BoJ policy also shifts |
| PBoC | CNY pressure beyond the tolerated pace | Stronger-than-model fix, CNH liquidity squeeze, state-bank dollar sales, reserve-requirement tweaks on FX | Fix vs model deviation; CNH−CNY spread; CNH HIBOR | Stabilises Asian FX; a weaker fix trend is a deliberate signal (tariff response) |
| SNB | CHF strength hurting inflation target | Sight-deposit changes; direct purchases/sales | Weekly sight deposits | European stress gauge |
| ECB/Fed | Rare; coordinated only in crises (2011 yen, 2000 euro) | Statements; swap lines | G7 communiqués | Swap-line usage is a dollar-funding stress signal |

## How an agent uses this

- Start each session summary with the four FX tells: DXY (and its reason), USD/JPY (carry), AUD/JPY or EM FX index (risk), USD/INR NDF gap (India-specific). Label the regime before discussing equities.
- Any claim about INR must name the driver (oil, FII flow, USD trend, RBI) and cite the data that would confirm it (NSE FII print, WSS reserves, PPAC imports, NDF basis).
- Use ADR multiples to describe moves ("USD/INR +0.6%, ~2.5× ADR, largest since ...") so that downstream agents can calibrate significance.
- When a US macro chain reaches the USD link, check DXY composition: a EUR-driven DXY move need not affect INR; use the broad or EM dollar index for the India leg.
- Treat a fast USD/JPY decline as an exogenous risk-limit trigger across the book, independent of individual theses.
- Numbers marked (verify) — reserve levels, remittance totals, current INR range, Russian/EU price-cap details — must be refreshed from RBI/PPAC/official sources before quantitative use.

Last reviewed: 2026-09-05

## Sources

- ICE US Dollar Index (DXY) product and methodology: https://www.ice.com/products/194/US-Dollar-Index-Futures
- Federal Reserve — trade-weighted dollar indexes (broad, AFE, EME): https://www.federalreserve.gov/releases/h10/summary/
- RBI Weekly Statistical Supplement (reserves): https://www.rbi.org.in/Scripts/WSSViewDetail.aspx
- RBI — Balance of Payments and remittances data: https://www.rbi.org.in/Scripts/BS_ViewBulletin.aspx
- FBIL reference rates: https://www.fbil.org.in/
- NSDL FPI monitor (foreign portfolio flows): https://www.fpi.nsdl.co.in/
- NSE FII/DII provisional activity: https://www.nseindia.com/reports/fii-dii
- Bank of Japan monetary policy: https://www.boj.or.jp/en/mopo/index.htm
- Japan MoF foreign exchange intervention operations: https://www.mof.go.jp/english/policy/international_policy/reference/feio/index.htm
- PBoC central parity announcements (CFETS): https://www.chinamoney.com.cn/english/
- BIS Triennial Central Bank Survey (FX turnover by currency and centre): https://www.bis.org/statistics/rpfx22.htm
- CFTC Commitments of Traders (FX positioning): https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm
- SEBI/RBI framework for exchange-traded currency derivatives (underlying exposure requirement): https://www.rbi.org.in/Scripts/NotificationUser.aspx
