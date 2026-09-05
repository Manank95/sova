# 07 — Crypto Playbook (BTC/ETH-centric)

**Purpose:** Make agents fluent in what actually drives BTC/ETH prices and how crypto market structure (perpetuals, funding, open interest, liquidations, stablecoins) turns ordinary moves into cascades; how the correlation regime with Nasdaq and gold shifts; what weekend and thin-liquidity behaviour looks like; the few on-chain signals worth tracking; the red flags that precede venue failures; and how momentum strategies in this asset class typically define trend and risk. Crypto is treated in Sova as a high-beta liquidity asset and a momentum vehicle, not as a fundamental investment.

## 1. Drivers, ranked by explanatory power

| Driver | Mechanism | Evidence to watch | Horizon |
|---|---|---|---|
| Global liquidity and real rates | BTC behaves as the highest-beta long-duration asset: falls when real yields rise and dollar liquidity tightens (2022), rises when easing is anticipated (late 2023-24) | 10y TIPS real yield, DXY, Fed balance sheet/reserve balances, FedWatch path; Nasdaq direction | Weeks-months |
| ETF and institutional flows | US spot BTC ETFs (approved 10 Jan 2024, trading 11 Jan) and spot ETH ETFs (Jul 2024) created a daily, observable demand channel; net inflows of hundreds of millions per day were the dominant marginal buyer in 2024-25 | Daily issuer flow tables (IBIT, FBTC, GBTC, ETHA...); aggregate published after US close; corporate treasury buyers (Strategy/MSTR and imitators) | Days-weeks |
| Halving cycle | Block subsidy halves every 210,000 blocks (~4 years): 20 Apr 2024 → 3.125 BTC; next ~2028. Historically peaks came 12-18 months after halvings (2013, 2017, 2021) — three observations, heavy survivorship; the supply effect is now small relative to ETF flows | Sell-side pressure from miners (hash price, miner reserves) | Months (narrative) |
| Regulation and legal events | Approvals (ETFs, stablecoin law), enforcement (exchange lawsuits, delistings), tax and accounting rules, bank access (2023 US bank failures cut fiat rails) | SEC/CFTC/Treasury actions, EU MiCA implementation, US stablecoin legislation (GENIUS Act 2025) and market-structure bills (verify status) | Hours (headline) to years (structure) |
| Exchange and protocol events | Hacks, insolvencies (FTX Nov 2022), stablecoin depegs, chain outages, large token unlocks, forks | Exchange status pages, on-chain outflows, proof-of-reserve pages | Hours-days; contagion weeks |
| Leverage and positioning | Perp funding, open interest, options skew determine how far a move runs once started | Coinglass/Velo/Laevitas dashboards; exchange APIs | Hours-days |
| Macro risk events | FOMC, CPI, NFP move BTC in the same direction as Nasdaq in liquidity regimes; BTC also trades weekends when equities cannot | Calendar in 02 | Minutes-days |
| Narrative/retail attention | Memecoins, "digital gold"/debasement trade (2025), AI-token cycles; attention is reflexive with price | Search trends, social volume, app-store ranks, Coinbase premium (US retail bid) | Days-weeks; fragile |

ETH-specific: ETF flows (smaller), staking yield and supply dynamics post-merge, L2 activity and fee burn, ETH/BTC ratio as a risk-appetite gauge within crypto (falling ratio = risk-off inside crypto even when BTC is stable).

## 2. Market structure

### 2a. Perpetual swaps and funding
- Perps are futures without expiry; price is tethered to the index via a **funding payment** exchanged between longs and shorts. Binance settles every 8h at 00:00/08:00/16:00 UTC (some contracts 4h or 1h); rate = premium index + clamped interest component (0.01%/8h baseline); caps roughly ±0.3% for BTC/ETH per interval on Binance (higher on alts). Positive → longs pay shorts.
- Interpretation: baseline 0.01%/8h ≈ 11% annualised is neutral. Sustained > 0.05%/8h (~55% annualised) = crowded, expensive longs = squeeze fuel for a down move; negative funding after a drop = crowded shorts = short-squeeze fuel. Funding extremes are contrarian at extremes and confirmatory in trends — the difference is whether OI is also extreme.
- Perp basis and CME futures basis (annualised) attract cash-and-carry arbitrage (long spot/ETF, short futures); when basis collapses, arbitrageurs unwind, adding sell pressure on futures and buy pressure on spot — watch ETF outflows that coincide with basis compression (they are hedged unwinds, not directional selling).

### 2b. Open interest and liquidations
- **Open interest (OI)** rising with price = new longs (trend healthy but leverage building); OI rising while price falls = new shorts; OI falling on a sharp move = liquidations/forced unwinds. OI in USD terms mechanically rises with price; compare OI in coin terms or OI/market cap.
- **Liquidation cascade**: when a levered position's margin is exhausted the exchange force-closes it with a market order, which pushes price into the next cluster of liquidation levels. Liquidation heatmaps show where the clusters sit; moves accelerate into them and often reverse after they are cleared. Cascades are gap-like: stops are executed far from trigger prices. Typical cascade sizes: $0.5-2 bn of liquidations in a day is large; > $2 bn marks a regime event (verify against current market size).
- Cross-venue: Binance, Bybit, OKX, Hyperliquid, CME (institutional) — cascades propagate within seconds; thin venues print the extremes.

### 2c. Stablecoin supply as a liquidity proxy
- Aggregate stablecoin supply (USDT ~$150-170 bn, USDC ~$60-75 bn in 2025-26 (verify)) is the dry powder inside the system. Rising supply = fiat entering = supportive; contracting supply (2022-23) = exits. Stablecoin balances on exchanges (vs cold storage) are the more immediate buying-power gauge.
- USDT dominance vs USDC reflects offshore vs US-regulated demand; USDC growth tracks US institutional participation.
- Depeg watch: any major stablecoin trading > 1% below $1 is a systemic alarm (USDC to ~$0.87 on 11 Mar 2023; UST to ~$0 in May 2022).

### 2d. Options
- Deribit (dominant) and CME options: 25-delta skew (puts vs calls) shows fear; implied vs realised vol; large quarterly expiries (last Friday of Mar/Jun/Sep/Dec, 08:00 UTC) create "max pain" pinning narratives of doubtful reliability.

## 3. Correlation regimes

| Regime | BTC vs Nasdaq (rolling 60-90d) | BTC vs gold | Typical context | Implication |
|---|---|---|---|---|
| Liquidity-driven (2020-22, mid-2024, 2025 macro scares) | +0.4 to +0.7 | ~0 | Fed-centric market; BTC trades as 3x QQQ | Macro releases dominate; use 04's sign table with the Nasdaq column ×2-3 |
| Crypto-idiosyncratic (2023 banking stress rally, ETF approval run) | ~0 to +0.3 | mixed | Crypto-specific catalysts | Macro is secondary; flows and positioning dominate |
| Debasement/"digital gold" (parts of 2024-25) | low | +0.3 to +0.5 | Fiscal worry, gold at highs, USD weakness | BTC rises with gold on dollar-debasement narrative; fragile — reverts to Nasdaq beta in risk-off |
| Stress (Mar 2020, Aug 2024, tariff shock Apr 2025) | → +0.8 within days | negative briefly | Deleveraging | Everything correlates; crypto falls first (24/7) and hardest |

Rule: estimate the current regime from the 60-day rolling correlation before using either analogue; state which regime you assume.

## 4. Weekend and thin-liquidity behaviour
- Weekend spot volume is ~30-60% of weekday levels (heuristic); depth is thinner, so news or a single large order moves price more. Saturday/Sunday moves reverse by Monday US open more often than weekday moves do, but the exceptions (weekend crashes on regulatory or exchange news) are large.
- CME BTC futures close Friday 16:00 CT and reopen Sunday 17:00 CT; the weekend spot move shows up as a CME gap that is frequently but not reliably "filled" within the week.
- Daily candle and many analytics reset at 00:00 UTC; funding settlements at 00:00/08:00/16:00 UTC cluster activity; US hours (13:30-20:00 UTC) carry ETF flow; Asian hours (00:00-08:00 UTC) often set the day's direction for alts.
- Month-end/quarter-end options expiries and US macro prints on Friday morning bleed into thin Friday-evening and weekend trading.

## 5. On-chain signals (brief)

| Signal | What it shows | Use |
|---|---|---|
| Exchange net flows (BTC/ETH) | Coins moving to exchanges (potential selling) vs to cold storage (holding) | Sustained outflows = supply tightening; large inflows before/after a rally = distribution |
| Stablecoin exchange reserves | Buying power sitting on venues | Rising = fuel; falling = exits |
| Realised price / MVRV | Average cost basis of all coins; market value / realised value | MVRV > ~3 has marked cycle tops, < 1 bottoms (few observations) |
| SOPR / long-term holder behaviour | Whether coins are being sold at profit or loss; LTH supply changes | LTH distribution into strength = late cycle |
| Miner reserves and hash price | Miner selling pressure | Capitulation (hash rate drop, reserve selling) has coincided with bottoms |
| Whale/entity flows, ETF custodian wallets | Large holder behaviour | Corroborate ETF flow data; label as INFERRED |
| Active addresses, fees, L2 throughput | Usage | Slow-moving; narrative support only |

Caveats: on-chain heuristics are derived from three or four cycles and have wide error bands; treat them as context, not triggers.

## 6. Red flags — venue and asset

- **Exchange insolvency pattern:** withdrawal delays or "maintenance"; the exchange's own token used as collateral or dominating its balance sheet (FTT/FTX); an affiliated trading firm (Alameda); proof-of-reserves that shows assets but not liabilities; executives denying rumours on social media; native token and stablecoin trading at a discount on that venue; departures of compliance/finance officers; regulatory notices. Two or more = withdraw and exclude the venue.
- **Stablecoin depeg:** > 1% discount on major venues, reserve attestation delays, banking-partner news (SVB/Silvergate/Signature in Mar 2023), redemption suspensions.
- **Token-level:** large unlocks, concentrated holders, market-maker agreements ending, delistings, wash-traded volume (volume/market-cap ratios that make no sense), bridge hacks.
- **Data-level:** a price print that exists only on one thin venue is not "the price"; use volume-weighted composite indices (exchange index prices, Coinbase/Kraken/Binance composite).

## 7. How momentum strategies typically define trend and risk

| Element | Common definitions | Notes / failure modes |
|---|---|---|
| Trend filter | Price above/below 200-day SMA; 50/200 or 20/50 cross; 12-month (skip last month) return sign; Donchian 20/55-day breakouts; EMA ribbons on 4h/daily | Whipsaws in ranges are the cost; require confirmation (two closes, or a volatility-scaled buffer) to reduce false signals |
| Entry | Breakout of N-day high with rising OI but non-extreme funding; pullback to 20-day EMA in an established trend | Breakouts into extreme positive funding (> 0.05%/8h) have historically poor follow-through (heuristic) |
| Position sizing | Volatility targeting (e.g., size so that the position contributes 1-2% portfolio vol/day; annualised target 20-40%); ATR-based (risk per trade = 0.5-1% of equity, stop at 2-3× ATR(14)) | BTC realised vol ranges 30-80% annualised; sizing must be recomputed weekly, not fixed |
| Exits | Trailing stop (2-3× ATR or below 20/50-day MA); time stop; regime exit when 60-day correlation to Nasdaq spikes and Nasdaq breaks trend | Cascades gap through stops; use smaller size instead of tighter stops |
| Risk overlays | Reduce size before FOMC/CPI and over weekends; cap exposure when OI/market-cap or funding are at 90th percentile; venue diversification; no leverage beyond 2x for systematic; hard drawdown limit (e.g., pause after −15% strategy drawdown) | Overlays reduce return in strong trends; accept that |
| Evaluation | Out-of-sample, fee- and funding-inclusive; slippage assumed ≥ 5-10 bps on BTC, more on alts | Backtests over 2017-2021 overstate trend persistence |

Known failure modes: (1) buying the breakout that is a liquidation squeeze; (2) trend filters flipping repeatedly in 2019/2022-style ranges; (3) treating a weekend spike as a signal; (4) ignoring that BTC "trend" during liquidity regimes is Nasdaq trend with leverage; (5) single-venue price data.

## 8. Crypto-specific calendar and data sources

| Item | Timing | Why it matters |
|---|---|---|
| Funding settlements (Binance, others similar) | 00:00 / 08:00 / 16:00 UTC (4h/1h variants) | Position closes before settlement avoid paying; activity clusters |
| Daily/weekly candle close | 00:00 UTC daily; Monday 00:00 UTC weekly | Trend filters and many systematic strategies evaluate here |
| US spot ETF flow prints | After US close; aggregated late evening UTC / next morning | Dominant demand channel; hedged vs directional distinction |
| Deribit quarterly options expiry | Last Friday of Mar/Jun/Sep/Dec, 08:00 UTC | Dealer hedging and vol reset |
| CME futures expiry | Last Friday of the contract month, 16:00 London | Basis and CME gap behaviour |
| FOMC, CPI, NFP | See 02 §5 | Macro beta; reduce leverage into them |
| Token unlocks / vesting cliffs | Project-specific calendars | Supply overhang for alts |
| Exchange proof-of-reserve updates, audits | Monthly/quarterly | Venue risk |
| Regulatory dates (rule effective dates, court hearings, ETF decision deadlines) | Case-specific | Binary events |
| Bitcoin difficulty adjustment | Every 2,016 blocks (~2 weeks) | Miner economics |

Data sources: exchange APIs (Binance, Bybit, OKX, Coinbase) for price/OI/funding; Coinglass/Velo/Laevitas for aggregated derivatives; Deribit for options; issuer sites and aggregators (Farside) for ETF flows; Glassnode/CryptoQuant for on-chain; DefiLlama for stablecoin supply and TVL; Circle/Tether transparency pages for reserves; CME for regulated futures.

## 9. Common misreads

| Misread | Correct handling |
|---|---|
| USD open interest rising = new leverage | OI in USD rises mechanically with price; use coin-denominated OI or OI/market cap |
| ETF outflows = institutions selling | Basis-trade unwinds are hedged; compare with CME basis compression before inferring direction |
| Reported exchange volume = liquidity | Wash trading inflates volume on some venues; use depth (order-book size within 1%) and slippage tests |
| A single-venue price print is "the price" | Use composite/index prices; extremes on thin venues are liquidation artefacts |
| Funding rate quoted per 8h treated as annualised (or vice versa) | State both; 0.01%/8h ≈ 11%/yr |
| "Halving cycle" as a schedule for price | Three data points; ETF flows and macro dominate since 2024 |
| Weekend move as a signal | Wait for the Monday US open; weekend moves reverse more often |
| Stablecoin supply growth as bullish per se | Check where it sits (exchange vs off-exchange) and whether it reflects treasury-yield arbitrage rather than buying intent |
| On-chain "whale" transfers as sells | Many are internal/custodial moves; label INFERRED and corroborate |

## How an agent uses this

- Before any crypto claim, state the regime (Section 3) and the leverage state: funding level (per 8h and annualised), OI trend, recent liquidation totals, stablecoin supply direction, and the last ETF flow print; without these, direction calls are not accepted.
- Treat crypto as the earliest-printing risk signal over weekends and Asian hours: a > 5% BTC move while equities are closed is an input to the next open of ES/Nifty, labelled INFERRED until equity futures confirm.
- Distinguish hedged flows (basis unwinds) from directional flows before interpreting ETF outflows; check CME basis alongside.
- Apply the red-flag checklist to any venue whose data Sova consumes; a venue with two or more flags is excluded from price/volume sources.
- For strategy proposals, require vol-targeted sizing, event/weekend overlays and a stated maximum leverage (≤ 2x), and attach the falsifier (trend filter flip level) explicitly.
- Refresh (verify) items — stablecoin supplies, legislation status, cascade-size thresholds — from primary sources before quantitative use.

Last reviewed: 2026-09-05

## Sources

- Binance — Introduction to Funding Rates (mechanics, intervals, caps): https://www.binance.com/en/support/faq/detail/360033525031
- CME Bitcoin futures specs and hours: https://www.cmegroup.com/markets/cryptocurrencies/bitcoin/bitcoin.contractSpecs.html
- SEC — approval of spot bitcoin ETP listings (10 Jan 2024): https://www.sec.gov/newsroom/speeches-statements/gensler-statement-spot-bitcoin-011023
- iShares Bitcoin Trust (IBIT) — holdings/flows: https://www.ishares.com/us/products/333011/ishares-bitcoin-trust
- Coinglass — funding, OI, liquidations dashboards: https://www.coinglass.com/
- Deribit — options metrics: https://www.deribit.com/statistics
- Glassnode Academy (on-chain metric definitions: MVRV, SOPR, realised price): https://academy.glassnode.com/
- Circle — USDC transparency and reserve attestations: https://www.circle.com/transparency
- Tether — transparency reports: https://tether.to/en/transparency/
- European Commission — MiCA regulation: https://finance.ec.europa.eu/regulation-and-supervision/financial-services-legislation/implementing-and-delegated-acts/markets-crypto-assets-regulation-mica_en
- Bitcoin block-subsidy schedule (halving): https://en.bitcoin.it/wiki/Controlled_supply
