# 03 — Instrument Constraints and Structural Risks

**Purpose:** Catalogue the mechanical properties that make an instrument behave differently from "the thing it is supposed to track": leveraged-ETF daily reset and decay, futures specs/roll/expiry, commodity-ETF roll drag, ADR quirks, Indian lot sizes/circuits/surveillance lists/margin rules, crypto venue risk, forex conventions, illiquid-stock red flags, and earnings-gap risk. These are constraints the risk engine enforces structurally; agents must know them so they never propose a trade the structure will punish.

## 1. Leveraged and inverse ETFs

### 1a. Mechanics
- A ±2x/±3x ETF targets **L × the daily return of its index**, rebalanced at each close via swaps/futures. It does not target L × the multi-day return. Holding periods > 1 day expose you to path dependence ("volatility decay" or "beta slippage").
- Reference indices (verified via issuer/secondary sources): **TNA (+3x) / TZA (−3x) → Russell 2000**; **SOXL (+3x) / SOXS (−3x) → NYSE Semiconductor Index** (formerly ICE Semiconductor Index; the same 30-name modified-cap-weighted index tracked by SOXX). SOXL/SOXS are therefore not 3x SMH — SMH follows a different, more TSM/NVDA-concentrated index.
- Costs: expense ratios ~0.75-1.0% plus swap financing (roughly the short rate × (L−1)), both continuous drags on top of decay.

### 1b. Worked decay example (L = 3)
| Day | Index return | Index level | 3x daily return | 3x ETF level |
|---|---|---|---|---|
| 0 | — | 100.00 | — | 100.00 |
| 1 | +10.00% | 110.00 | +30.00% | 130.00 |
| 2 | −9.09% | 100.00 | −27.27% | 94.55 |

Index round-trips to flat; the 3x fund is down 5.45%. A milder ±5% two-day whipsaw: index −0.25%, 3x fund −2.25%. Approximate expected daily drag in a trendless market ≈ (L − L²)/2 × σ_daily². For L = 3 and σ_daily = 2% (annualised ~32%): −0.12%/day ≈ −26%/year. For σ_daily = 3% (typical for the semiconductor index): −0.27%/day ≈ −50%/year. In a strong smooth trend the compounding works in your favour (3x can exceed 3× the period return), which is why these products look great in hindsight charts and terrible in realised P&L.

### 1c. Operating constraints
- **Max holding ≈ 1 trading day for 3x products** (Sova risk engine: `max_holding_days: 1` on TNA/TZA/SOXL/SOXS). Overnight holds are the exception, require an explicit gap-risk statement, and are never rolled into a second night on the same thesis.
- Gap risk: a −33.3% one-day move in the index takes a +3x fund to zero. Sector indices have no market-wide circuit breaker of their own (the US MWCB triggers on the S&P 500 at 7/13/20%). Issuers may not achieve the stated multiple in extreme moves and can terminate funds (cf. XIV, Feb 2018).
- Pre-market/after-hours prices of leveraged ETFs are unreliable (wide spreads, stale NAV); size only in regular hours.
- Use the underlying ETF (IWM, SOXX) to form the view and the leveraged product only to express a same-day view with defined stop; the 3x return is roughly 3 × (index intraday move) only if entered and exited within the day.

## 2. Futures

### 2a. Contract specifications (sizes/ticks verified; termination rules per exchange rulebooks)

| Contract | Exchange | Code | Size | Tick | Tick value | Listed months | Last trade / expiry rule | Settlement |
|---|---|---|---|---|---|---|---|---|
| WTI crude | NYMEX (CME) | CL | 1,000 bbl | $0.01 | $10 | Monthly | 3 business days before the 25th calendar day of the month preceding the contract month (if the 25th is not a business day, 3 business days before the last business day before the 25th) | Physical, Cushing OK |
| Micro WTI | NYMEX | MCL | 100 bbl | $0.01 | $1 | Monthly | One business day before CL termination (verify) | Cash vs CL settlement |
| Brent | ICE Futures Europe | B (BRN) | 1,000 bbl | $0.01 | $10 | Monthly, up to 156 months | Last business day of the second month preceding the contract month (e.g., March contract expires last business day of January) | Cash vs ICE Brent Index, or EFP |
| Brent (CME "Last Day Financial") | NYMEX | BZ | 1,000 bbl | $0.01 | $10 | Monthly | Same last day as ICE Brent (verify) | Cash vs ICE Brent settlement; note Yahoo `BZ=F` is this CME contract, not ICE's |
| Gold | COMEX (CME) | GC | 100 troy oz | $0.10 | $10 | Active: Feb, Apr, Jun, Aug, Oct, Dec | Third-last business day of the contract (delivery) month | Physical |
| Micro gold | COMEX | MGC | 10 troy oz | $0.10 | $1 | Same as GC | Same as GC | Physical (10 oz via ACE) / effectively cash for most |
| Silver | COMEX | SI | 5,000 troy oz | $0.005 | $25 | Active: Jan, Mar, May, Jul, Sep, Dec | Third-last business day of contract month | Physical |
| Copper | COMEX | HG | 25,000 lb | $0.0005 | $12.50 | Active: Mar, May, Jul, Sep, Dec | Third-last business day of contract month | Physical |
| Henry Hub natgas | NYMEX | NG | 10,000 MMBtu | $0.001 | $10 | Monthly | Third-last business day of the month prior to the contract month | Physical, Henry Hub |
| E-mini S&P 500 | CME | ES | $50 × index | 0.25 | $12.50 | Mar, Jun, Sep, Dec (H, M, U, Z) | Third Friday of contract month, 08:30 CT | Cash vs Special Opening Quotation |
| E-mini Nasdaq-100 | CME | NQ | $20 × index | 0.25 | $5 | H, M, U, Z | Third Friday, 08:30 CT | Cash |
| Micro E-mini S&P 500 | CME | MES | $5 × index | 0.25 | $1.25 | H, M, U, Z | Third Friday, 08:30 CT | Cash |
| Micro E-mini Nasdaq-100 | CME | MNQ | $2 × index | 0.25 | $0.50 | H, M, U, Z | Third Friday, 08:30 CT | Cash |

Month codes: F Jan, G Feb, H Mar, J Apr, K May, M Jun, N Jul, Q Aug, U Sep, V Oct, X Nov, Z Dec. Initial margins are set by the exchange and change frequently (order of magnitude: ES ~$15-20k, MES ~$1.5-2k, CL ~$6-9k, MCL ~$600-900, GC ~$10-14k, NG ~$3-6k) (verify current values before sizing).

### 2b. Roll, expiry and continuous series
- **Front month** = nearest listed contract; liquidity migrates to the next month roughly 5-8 trading days before expiry for CL and ~1 week before the third Friday for ES ("roll week"). Trading the expiring contract after volume has moved is a liquidity trap; taking a physical contract into its last days invites delivery/exit risk (WTI May 2020 settled at −$37.63 on 20 Apr 2020, the day before expiry, because holders could not take delivery at Cushing).
- **Continuous series** (e.g., `CL=F`, `CL1!`) splice contracts. Unadjusted splices show artificial gaps equal to the calendar spread on roll day; back-adjusted series remove the gap but change historical price levels. Never compute "crude fell X% today" across a roll without checking which contract each print refers to.
- **Contango** (later months priced above nearer): storage/oversupply regime; a long position that rolls pays the spread ("negative roll yield"). Example: front $70, next $71 → ~1.4%/month cost if the curve is static. **Backwardation** (nearer above later): tight physical market; long rollers earn the spread. The prompt spread (M1−M2) is itself a signal: steepening backwardation = tightening; flip to contango = surplus building.
- For index futures, the basis to spot ≈ (risk-free rate − dividend yield) × time; a basis far from fair value signals stress (e.g., discount during forced selling).

## 3. Commodity ETFs and ETNs
- **USO** (United States Oil Fund): holds the **near-month NYMEX WTI contract** ("Benchmark Oil Futures Contract") and rolls over a multi-day window each month (issuer states a five-day period at the start of the month; verify current window). In contango it bleeds roll yield relative to spot; 2020 forced a temporary multi-month structure and a 1-for-8 reverse split. Tax: US partnership (K-1). It is a fine 1-10 day WTI proxy and a poor multi-month one.
- **BNO** (United States Brent Oil Fund): same structure on ICE Brent front month (verify roll window). Brent's curve is often less contango-prone than WTI's, so BNO's drag has historically been smaller, but the mechanism is identical.
- **UNG**: natgas front-month roller; steep seasonal contango makes it one of the worst long-term holds in the ETF universe. Day-trade vehicle only.
- **GLD** (SPDR Gold Shares): physically backed; all gold held in **allocated** form at day end with custodians HSBC and JPMorgan (London vaults); sponsor fee 0.40%; baskets of 100,000 shares; benchmark LBMA Gold Price PM. No roll drag; tracking is fee-only. Cheaper equivalents: IAU, GLDM.
- Leveraged commodity products (UCO/SCO, BOIL/KOLD) combine Section 1 decay with Section 2b roll drag: strictly intraday.
- ETNs (unsecured issuer debt) add issuer credit risk and can be delisted/accelerated; prefer ETFs.

## 4. ADRs and cross-listings
- An ADR is a US-listed receipt for foreign shares held by a depositary bank; ratio may be 1:1, 1:2, 4:1, etc. Sponsored Level II/III ADRs report to the SEC; unsponsored/OTC (Level I) have thin disclosure and liquidity.
- Price information flows from the home market: TSM (ADR) vs 2330.TW, INFY (NYSE) vs INFY.NS, HDB vs HDFCBANK.NS. The ADR premium/discount to home-market close × FX is a sentiment/flow signal (Indian ADRs have historically traded at a premium because of FII limits). US-hours moves in the ADR predict the home-market open gap, and vice versa.
- Embedded FX: an INR fall lowers the USD value of Indian ADRs even if the local price is unchanged. Dividends suffer withholding tax; depositary fees are deducted from dividends.
- Delisting/sanction risk (Chinese ADRs 2021-22) and holiday mismatches (home market closed, ADR trading on stale information) are structural.

## 5. India-specific constraints

### 5a. F&O contract structure
- Lot sizes are set so that contract value stays within SEBI's minimum band (₹15-20 lakh at introduction, per the Oct 2024 framework). Current index lots (verify — revised periodically): Nifty 50 = 75; Bank Nifty = 35; FinNifty = 65; Midcap Nifty = 140; Sensex = 20; Bankex = 30. Stock F&O lot sizes vary by underlying.
- **Weekly expiries only for one benchmark index per exchange**: Nifty 50 on NSE, Sensex on BSE (Bank Nifty, FinNifty, Midcap Nifty are monthly only since Nov 2024). NSE moved its expiry day to **Tuesday** from 1 Sep 2025; BSE uses Thursday (verify). Monthly contracts expire on the last such weekday of the month.
- Expiry-day rules (Oct 2024 SEBI measures): extra 2% ELM on short options on expiry day; no calendar-spread margin offset on expiry day; upfront collection of option premium; intraday position-limit monitoring.
- Stock F&O is **physically settled**: in-the-money stock options and futures held to expiry result in delivery obligations, with delivery margins ramping from four sessions before expiry. Close or roll stock F&O positions before expiry week unless delivery is intended.

### 5b. Price bands and circuit breakers
- Individual scrips carry daily price bands of **2%, 5%, 10% or 20%** (exchange-assigned by liquidity/surveillance). Stocks with derivatives have no fixed band but a **dynamic price band** (typically 10%) that is relaxed in steps after a cooling-off period once hit.
- An **upper/lower circuit** locks the price: at lower circuit there are only sellers, at upper circuit only buyers. A stock locked at lower circuit for consecutive days cannot be exited at any price ("circuit-to-circuit"); this is the primary exit risk in small caps and the reason position size must be set from delivery volume, not conviction.
- **Market-wide circuit breaker** (index-based, triggered by Nifty 50 or Sensex, whichever first): ±10% before 13:00 → 45-min halt; 13:00-14:30 → 15-min halt; after 14:30 → no halt. ±15% before 13:00 → 1h45m halt; 13:00-14:00 → 45 min; after 14:00 → rest of day. ±20% → halt for rest of day. Each halt is followed by a 15-minute pre-open.

### 5c. Surveillance frameworks (SEBI + exchanges)
- **ASM (Additional Surveillance Measure)**: long-term (stages I-IV) and short-term (stages I-II) lists based on price variation, client concentration, volume, delivery %, market cap and P/E filters. Consequences: 100% margin (no intraday leverage), price band tightened to 5% (or 2%), and **trade-for-trade** settlement in higher stages (verify stage specifics). Entry into ASM often marks the end of a momentum run because leveraged buyers are removed.
- **GSM (Graded Surveillance Measure)**: stages 0-VI for fundamentally weak/illiquid companies; adds an **Additional Surveillance Deposit** (100-200% of trade value, held ~5 months) and restricts trading frequency to once a week or once a month in the upper stages (verify stage specifics). Treat GSM stocks as untradeable for Sova.
- **ESM (Enhanced Surveillance Measure)** for very small caps (market cap below a threshold, ~₹500-1,000 crore (verify)): T2T with 5%/2% bands and periodic call auctions in stage II.
- **T2T / trade-for-trade** (NSE series BE; BSE group T): every trade must result in delivery; no intraday netting; brokers disable MIS. Also **periodic call auction** for illiquid scrips (hourly auctions instead of continuous trading).
- Exchanges publish ASM/GSM/ESM lists daily; check before every Indian small/mid-cap proposal.

### 5d. Margin and short-selling rules
- Upfront VaR + ELM margin in the cash segment; peak-margin reporting means intraday leverage is capped (~5x on liquid names, none on T2T/ASM). F&O: SPAN + Exposure; option buyers pay full premium.
- Overnight short exposure in cash is not available to retail (intraday MIS only; SLB is institutional and thin); express bearish views via stock/index futures or puts.
- Costs are material: STT (0.1% delivery both sides; 0.025% intraday sell; 0.0625% on options premium sell, 0.125% on exercise) plus exchange charges, stamp duty and GST; a round trip on delivery costs ~0.25-0.30% before slippage.

## 6. Crypto venue and instrument risks
- **Exchange counterparty risk**: FTX (Nov 2022), Mt. Gox (2014), QuadrigaCX (2019). Pattern before failure: withdrawal delays or halts, stablecoin/native-token discounts on the venue, proof-of-reserves that omit liabilities, executives "reassuring" on social media. Exchange balances are unsecured claims; keep working capital only.
- **Stablecoin depeg**: UST collapsed to ~$0 (May 2022); USDC traded to ~$0.87 (11 Mar 2023, SVB exposure) before recovering; USDT has had brief dips. A depeg of the collateral stablecoin flows straight into perp margin and liquidations.
- **Perpetual funding** (Binance reference): settled every 8h at 00:00/08:00/16:00 UTC (some contracts 4h or 1h); rate = premium index + clamped interest (0.01%/8h); positive → longs pay shorts. Persistently high positive funding = crowded longs = squeeze fuel for a down move; deeply negative funding = crowded shorts.
- **Open interest and liquidation cascades**: rising OI with flat price = leverage building; a sharp move liquidates the over-levered side, whose forced orders push price into the next cluster. Cascades are gap-like despite 24/7 trading — stops are not honoured at the trigger price.
- Thin weekend and 00:00-04:00 UTC liquidity amplifies moves; CME futures gaps on Sunday open.
- Regulatory/legal event risk (enforcement actions, delistings, ETF decisions) lands without market-hours constraints.

## 7. Forex conventions
- **Pip** = 0.0001 for most pairs (0.01 for JPY pairs); USD/INR quoted to 4 decimals but discussed in paise (0.01 INR). **Lot**: standard 100,000 units; mini 10,000; micro 1,000. Pip value on a standard lot of a USD-quote pair (EUR/USD) = $10.
- **Carry**: holding the higher-yielding currency earns the rate differential via daily swap points (rollover at 17:00 ET; Wednesday counts 3 days). Carry trades are short volatility: they earn slowly and lose fast (JPY unwind, Aug 2024).
- **USD/INR**: a **managed float**. RBI intervenes in spot, forwards and NDF to smooth volatility on both sides, so realised vol is low (~3-5% annualised) with occasional step moves when RBI steps back; large one-day moves (> 0.5%) are informational. Typical daily range 10-30 paise (heuristic). Onshore trading 09:00-17:00 IST; offshore **NDF** trades around the clock and leads the onshore open. RBI's forward book and reserve data show intervention footprints.
- Leverage on retail FX is 50:1 (US majors) / 30:1 (EU/UK); at 50:1 a 2% move is total loss.

## 8. Penny / illiquid stock red flags
- Price < $5 (US) or < ₹50 (India) with market cap < $300m / < ₹500 crore and dollar ADV < $500k / < ₹1 crore.
- Promotional newsflow (paid articles, social pumps), sudden volume spikes without fundamental news, frequent reverse splits, serial dilution (ATM offerings, warrants), toxic convertibles, going-concern language, auditor changes, late filings.
- India-specific: presence on ASM/GSM/ESM lists, T2T series, high promoter pledge, preferential allotments at deep discounts, name changes to trendy sectors, upper-circuit streaks on negligible delivery volume, SME-platform listing with tiny float.
- Any instrument failing two or more of these is out of scope for automated proposals.

## 9. Earnings-gap and overnight-hold risk
- US: most companies report after the close (16:00-16:30 ET) or before the open (06:00-08:00 ET); the stock reprices in the next session's open. Typical implied moves: S&P 500 names ±4-7%; small/mid caps ±8-15%; high-growth software/semis ±10-20%. Realised moves exceed the implied move roughly one time in three (heuristic).
- India: results are announced any time on the board-meeting day, often **during market hours**, so gaps can occur intraday; the board-meeting date is intimated in advance (SEBI LODR), so the date is known even when the hour is not.
- An overnight hold across an earnings date, an index rebalance, a central-bank decision, or a weekend OPEC+ meeting is an explicit event bet; the risk engine treats it as such. Leveraged ETFs over these windows compound gap risk with multiple risk.
- Check the options-implied move (straddle price / spot) before any hold across a known event; if the position's stop is inside the implied move, the stop is fiction.

## 10. Pre-proposal constraint checklist

Every instrument proposal carries this block; a missing or failing row blocks the proposal.

| Check | Pass condition | Source to consult |
|---|---|---|
| Venue open at intended time (UTC) | Session and no maintenance break/holiday | 02 §2, §4 |
| Embedded leverage and max holding | 1x: no limit; 2x: ≤ 2 days; 3x: ≤ 1 day (risk-engine constraint) | §1; `instruments.yaml` constraints |
| Futures contract month and days to expiry | ≥ 5 sessions to last trade for physical contracts; roll window noted | §2a-2b; exchange calendar |
| Roll structure of commodity ETF | Contango/backwardation state stated; expected monthly roll cost estimated | §3; curve data |
| Liquidity | Order ≤ 1% ADV; dollar ADV ≥ $1m (US) / ₹2-5 crore (India); spread ≤ 20 bps for size | 00 §5; quotes |
| Indian surveillance and band | Not on GSM/ESM/T2T; ASM stage noted; price band and current circuit status | §5b-5c; NSE/BSE lists |
| Indian lot and expiry | Lot size current; expiry weekday and physical-settlement window checked | §5a |
| Event window | No earnings/board meeting/central-bank/OPEC+ inside hold unless declared as event trade; implied move vs stop | §9; 02 §5 |
| Crypto venue and leverage state | Venue passes red-flag list; funding and OI state recorded; leverage ≤ 2x | §6; 07 |
| FX exposure | Currency of the instrument vs base; INR/USD assumption stated | §7; 06 |
| Cost estimate | Commissions, STT/stamp (India), borrow (shorts), funding (perps), expense ratio (ETFs) | §5d; §1c |

## How an agent uses this

- Before proposing any instrument, emit its constraint block: leverage multiple and max holding days; futures contract month, expiry date and roll window; ETF roll structure; Indian price band, surveillance list status and lot size; crypto venue and funding state; upcoming earnings/board-meeting date.
- Reject or escalate proposals that (a) hold a 3x ETF overnight without a stated gap-risk case, (b) hold a physical-delivery future into its last five sessions, (c) touch a GSM/ESM/T2T scrip or one locked at circuit, (d) rely on a stop inside the implied event move.
- When quoting a futures move, name the contract (e.g., CLX26) and check for a roll between the two timestamps; when quoting USO/BNO/UNG performance over more than a few days, attribute the roll component separately.
- Translate every futures idea into micro contracts (MES/MNQ/MCL/MGC) when notional exceeds the risk budget; never size by "number of contracts" without the tick-value arithmetic.
- Items marked (verify) — lot sizes, expiry weekdays, margin levels, surveillance thresholds — change by circular; re-check against NSE/SEBI/CME primary pages before they are used as hard constraints.

Last reviewed: 2026-09-05

## Sources

- Direxion leveraged ETF product pages (TNA/TZA Russell 2000; SOXL/SOXS NYSE Semiconductor Index): https://www.direxion.com/
- iShares SOXX (NYSE Semiconductor Index): https://www.ishares.com/us/products/239705/ishares-phlx-semiconductor-etf
- SEC/FINRA investor alert on leveraged and inverse ETFs: https://www.sec.gov/investor/pubs/leveragedetfs-alert.htm
- CME WTI (CL) contract specs: https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude.contractSpecs.html
- CME E-mini S&P 500 (ES) specs: https://www.cmegroup.com/markets/equities/sp/e-mini-sandp500.contractSpecs.html
- CME Gold (GC) specs: https://www.cmegroup.com/markets/metals/precious/gold.contractSpecs.html
- CME Henry Hub (NG) specs: https://www.cmegroup.com/markets/energy/natural-gas/natural-gas.contractSpecs.html
- ICE Brent futures specs: https://www.ice.com/products/219/Brent-Crude-Futures
- AMP Futures contract specification table (cross-check of sizes/ticks): https://www.ampfutures.com/trading-info/contract-specifications
- USCF — USO fund page and prospectus: https://www.uscfinvestments.com/uso
- SPDR Gold Shares (GLD) — custody, fee, baskets: https://www.spdrgoldshares.com/usa/gld/
- SEBI — measures to strengthen equity index derivatives framework (Oct 2024): https://www.sebi.gov.in/legal/circulars
- NSE — surveillance measures (ASM/GSM/ESM lists): https://www.nseindia.com/regulations/member-sebi-surveillance-actions
- BSE — ASM framework page: https://www.bseindia.com/markets/equity/EQReports/asm.aspx
- SEBI — index-based market-wide circuit breaker (CIR/MRD/DP/25/2013): https://www.sebi.gov.in/legal/circulars/sep-2013/index-based-market-wide-circuit-breaker-mechanism_25518.html
- Binance funding-rate methodology: https://www.binance.com/en/support/faq/detail/360033525031
- RBI — FX market regulations and intervention data (Weekly Statistical Supplement): https://www.rbi.org.in/Scripts/WSSViewDetail.aspx
