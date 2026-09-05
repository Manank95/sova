# 00 — Finance Fundamentals

**Purpose:** Baseline market literacy for every Sova agent: how prices are actually set, what each asset class is and how it settles, who the participants are and which of them move price, the mechanics of orders/liquidity/margin/shorting, and the valuation ratios and vocabulary an analyst must use correctly. Everything downstream (sector, macro, chain reasoning) assumes this document.

## 1. Price discovery — what actually moves a price

- A price is the last match between a resting limit order and an incoming order. Between matches there is only a bid, an ask, and depth behind each. "The market fell on news X" means: after X, sellers hit bids faster than buyers lifted offers. News does not move prices; **order-flow imbalance relative to available liquidity** does.
- Consequences an agent must internalise:
  - **Priced-in:** if a scheduled event lands at consensus, flow is roughly balanced and price barely moves. The tradable quantity is the *surprise* (actual minus consensus), not the level.
  - **Positioning:** the same surprise produces a bigger move when the crowd is leaning the other way (short squeeze, long liquidation). Always ask "who is offside?"
  - **Liquidity regime:** the same order moves price 5-10x more in thin sessions (pre-market, holidays, weekends in crypto, Asian hours for US assets).
  - **Auctions:** open (9:30 ET / 9:15 IST) and close (4:00 ET / 3:30 IST) auctions concentrate institutional volume; closing auctions carry index rebalance flow and set the official close used for NAVs, options settlement and margin.
- Efficiency is partial and time-varying: mega-cap equities and G10 FX incorporate public information in seconds; small caps, Indian SMEs, and event chains that require two or three inferential steps can take days to weeks. Sova's edge, if any, lives in the second category, never the first.

## 2. Asset classes

| Class | What you hold | Pricing driver | Settlement | Typical Sova use | Key structural risk |
|---|---|---|---|---|---|
| Equity (common stock) | Residual claim on a company's cash flows; voting rights | Earnings, growth, discount rate (rates + risk premium), flows | US T+1; India T+1 (optional T+0 for select scrips) | Directional and relative-value expression of company/sector theses | Idiosyncratic (earnings gaps, dilution, fraud), delisting |
| ETF | Shares in a fund holding a basket (physical) or swaps/futures (synthetic) | Underlying basket via creation/redemption arbitrage by APs | Same as equities | Sector/factor/commodity exposure without single-name risk | Tracking error, premium/discount in stress, leveraged-ETF decay (see 03) |
| Futures | Obligation to buy/sell an asset at a date; exchange-cleared; daily mark-to-market | Spot + cost of carry (rates, storage, convenience yield) | Daily variation margin; final cash or physical delivery | Crude, gold, index exposure; hedging | Leverage (5-20x), roll cost, expiry/delivery mechanics, gap through stops |
| Options | Right (not obligation) to buy (call) / sell (put) at strike by expiry | Underlying, implied volatility, time, rates, dividends | Premium paid upfront; exercise/assignment | Defined-risk directional bets, event hedges, reading positioning (skew, put/call, gamma) | Theta decay, IV crush after events, liquidity in far strikes |
| Forex (spot/forward) | One currency vs another; OTC | Rate differentials, growth, terms of trade, risk sentiment, central-bank intervention | Spot T+2 (USD/CAD T+1); rolled daily via swap points | Risk barometer (USD/JPY, USD/INR), macro chains | Leverage, weekend gaps, intervention, offshore/onshore basis (INR NDF) |
| Crypto | Bearer digital asset on a blockchain (spot) or perpetual swaps on exchanges | Global liquidity, ETF flows, leverage cycles, regulation, exchange events | Spot: on-chain finality (minutes); perps: continuous funding | Momentum strategies; liquidity-regime signal | Exchange insolvency, depegs, 24/7 gap-less but cascade-prone, custody |
| Commodities | Physical goods via futures/ETFs; almost never physical for us | Supply/demand balances, inventories, USD, weather, geopolitics | Futures conventions per exchange | Crude/gold/natgas chains; India import-cost linkages | Roll drag, contango, delivery risk, extreme tails (WTI at -$37.63 on 20 Apr 2020) |
| Bonds / rates | Fixed claims; sovereign curve is the discount rate for everything else | Inflation expectations, policy path, term premium, issuance | T+1 (US Treasuries), G-sec T+1 (India) | We rarely trade them; we read them constantly as the driver of multiples, USD, gold, EM flows | Duration; price falls when yields rise |

### Bonds/rates as the driver
- Price and yield move inversely; **duration** ≈ % price change per 100bp yield change (10y UST ≈ 7-8, 30y ≈ 17-20).
- The 10y yield is the benchmark discount rate for equities: a higher real yield compresses P/E multiples, hurts long-duration equities (unprofitable tech, small caps, REITs, utilities) most, and supports USD; a lower real yield does the reverse and supports gold.
- Curve shape: 2s10s inversion historically precedes recessions by 6-24 months but is a poor timing tool; bear steepening (long end up) is the most equity-hostile move; bull steepening (front end down on cuts) is what pivots look like.
- Real yield = nominal − expected inflation (US: 10y TIPS yield). Gold tracks real yields inversely more than it tracks CPI.
- Credit spreads (HY OAS, IG OAS) are the cleanest "risk-off" gauge after equity vol; spreads widening while equities are flat is a warning.

## 3. Market participants — who moves what

| Participant | Share / role | Time horizon | How they move markets | What to watch |
|---|---|---|---|---|
| Passive funds (index ETFs, target-date) | Largest steady owner of US equities; ~50%+ of US fund assets | Permanent; rebalance on flows and index changes | Index inclusion/deletion, quarter-end rebalances, closing-auction flow | S&P/Russell/MSCI/Nifty rebalance dates; ETF flow data |
| Active long-only (mutual funds, pensions, insurers, SWFs) | Trillions; slow | Quarters to years | Persistent multi-week accumulation/distribution; 13F disclosures (45-day lag) | Sector allocation shifts; India DII flows (MFs, LIC) |
| Hedge funds: L/S equity, macro, multi-strategy | High turnover; crowded names | Days to months | Crowding and deleveraging events (Jan 2021, Mar 2020, Aug 2024); factor unwinds | Prime-broker positioning reports, short interest, CFTC COT |
| CTAs / trend followers & vol-control funds | Systematic; ~$300-400bn CTA + larger vol-target pools (approx.) | Days to weeks | Mechanical buying/selling as trend or realised vol crosses thresholds; amplify moves after breakouts and VIX spikes | Trend-signal flip levels, realised vol vs target |
| HFT / electronic market makers | Majority of US equity volume; tight spreads | Milliseconds to minutes | Provide liquidity in normal times, withdraw in stress (widening spreads, flash crashes) | Spread and depth deterioration as a stress signal |
| Dealers (options market makers) | Delta-hedge customer option flow | Intraday | **Gamma**: long gamma dampens moves, short gamma amplifies them; large 0DTE volume means intraday pinning/acceleration | Gamma exposure estimates, large strikes at expiry |
| Retail | 15-25% of US equity volume (approx.); dominant in Indian options volume | Minutes to months | Meme squeezes, 0DTE, concentrated single-name flow; in India, weekly index options | Social volume, broker activity, India SEBI F&O participation data |
| Corporates (buybacks) | Largest net buyer of US equities most years | Continuous except blackout (roughly 2 weeks before earnings to 2 days after) | Steady bid; absence during blackout windows increases downside vol | Buyback authorisations; blackout calendar |
| Central banks | Set policy rate, balance sheet, sometimes FX | Months to years | Rate decisions, QT/QE, FX intervention (RBI both sides of USD/INR; BOJ occasional; SNB) | Meeting calendars (02), speeches, balance-sheet data |
| Sovereign wealth funds / reserve managers | Multi-trillion; slow | Years | Diversification out of USD into gold (major driver of gold 2022-25); large strategic stakes | Reserve data, gold purchase reports (World Gold Council) |
| Promoters (India) | Controlling shareholders, typically 40-75% | Years | Pledging, selling, buying, preferential issues; their behaviour is the single most informative signal in Indian small/mid caps | SEBI SAST/PIT disclosures (see 08) |

Heuristic: the marginal price-setter changes with horizon. Intraday: dealers, HFT, retail options. Days-weeks: hedge funds, CTAs. Months: long-only allocators, buybacks, central banks. Match the participant to the horizon of the chain you are analysing.

## 4. Order types

| Order | Behaviour | Use | Failure mode |
|---|---|---|---|
| Market | Execute now at best available | Never for illiquid names; acceptable for liquid ETFs in regular hours | Slippage through thin books; catastrophic at open/close of illiquid stocks |
| Limit | Execute at price or better | Default for entries | May not fill; partial fills |
| Stop (stop-market) | Becomes market order when trigger touched | Risk exit | Gaps through the stop; triggers on wicks; not honoured pre/post market on many venues |
| Stop-limit | Becomes limit order at trigger | Exit with price protection | Can fail to fill in a fast market, leaving you exposed |
| MOC / LOC | Market/Limit-on-close in the closing auction | Match index/NAV; rebalance | Imbalance publication moves price into close |
| IOC / FOK | Immediate-or-cancel / fill-or-kill | Liquidity probing | Partial fills (IOC) |
| GTC / Day / GTD | Time in force | Housekeeping | Stale GTC orders after corporate actions |
| Iceberg / hidden | Displays part of size | Large orders | Detected by HFT anyway |
| Trailing stop | Stop follows price by offset | Trend exits | Whipsaw in high vol |
| India product types | CNC (delivery), MIS (intraday, auto square-off ~3:20 PM), NRML (F&O overnight), AMO (after-market order queued for pre-open), GTT (good-till-triggered, broker-side) | Broker-level constructs, not exchange order types | MIS auto square-off at a bad price; AMO fills at pre-open discovery price |

## 5. Liquidity, spread, slippage

- **Spread** = ask − bid; quote in bps of mid. Liquid US large caps 1-3 bps; small caps 20-100+ bps; Indian large caps 1-5 bps; Indian small caps 50-300 bps.
- **Depth**: size available at the top few levels. A book showing 500 shares at the inside quote cannot absorb a 10,000-share market order without walking several levels.
- **Slippage** = fill price − decision price; **market impact** is the part you caused. Rule-of-thumb square-root model: impact ≈ k · σ_daily · sqrt(order size / ADV), k ≈ 0.5-1. Practical caps: keep a single order ≤ 1% of ADV and a full position ≤ 5-10% of ADV if you expect to exit within a day; exceed that only with multi-day working.
- **ADV** (average daily volume, 20-30 day) and **dollar ADV** are mandatory fields before any position sizing. Turnover < $1m/day (US) or < ₹2-5 crore/day (India) means you cannot exit in stress.
- Liquidity is **procyclical**: it disappears exactly when you need it (gap opens, circuit locks, exchange outages, crypto cascades). Size for the exit, not the entry.

## 6. Market cap and float

- **Market cap** = price × shares outstanding. **Free float** excludes promoter/insider/strategic/government holdings; most major indices (S&P 500, Nifty 50, MSCI) weight by free-float cap.
- Float matters for squeezes: low float + high short interest + catalyst = violent moves both ways.
- Size buckets (heuristics; US): mega > $200bn, large $10-200bn, mid $2-10bn, small $300m-2bn, micro < $300m. India (AMFI/SEBI classification, updated semi-annually): large cap = top 100 by full market cap, mid cap = 101st-250th, small cap = 251st onward. Small caps have wider spreads, more promoter-driven price action, and thinner analyst coverage.
- **Enterprise value** = market cap + debt + preferred + minorities − cash. Use EV for capital-structure-neutral comparisons.

## 7. Leverage and margin

- US equities (Reg T): 50% initial, 25% maintenance (brokers often 30-40%); portfolio margin for qualified accounts is risk-based. Leveraged ETFs and futures embed leverage without margin loans but with their own decay/roll costs.
- Futures: initial margin set by exchange (SPAN), typically 3-12% of notional → 8-30x leverage. Daily variation margin is settled in cash; a margin call must be met or positions are liquidated.
- India: SEBI requires **upfront margin** (VaR + ELM) even for intraday cash trades; **peak margin** reporting (100% since Sept 2021) ended the era of 20-50x intraday leverage; brokers offer roughly up to 5x intraday on liquid cash stocks and none on illiquid/T2T. F&O: SPAN + Exposure margin; option buyers pay full premium upfront.
- Margin math: at leverage L, a move of 1/L against you wipes equity. Leverage converts volatility into ruin probability; position sizing must use worst-case daily move (gap), not average move.

## 8. Short selling mechanics

- To short a stock you borrow it (via prime broker/stock-loan desk), sell it, and later buy it back. Costs: borrow fee (general collateral ~0.3-1%/yr; hard-to-borrow can be 20-100%+/yr), dividends owed, margin.
- **Locate** required before shorting (Reg SHO). **SSR (uptick rule)** activates when a stock falls 10% from prior close and restricts shorting at the bid for the rest of that day and the next.
- **Short interest** (% of float; reported twice monthly in the US) and **days-to-cover** (short interest / ADV) quantify squeeze risk; > 20% of float and > 5 days-to-cover is crowded.
- Squeeze mechanics: rising price → margin calls on shorts → forced buying → higher price. Unlimited loss potential; risk-manage with defined-risk instruments (puts) where possible.
- India: no naked short delivery; retail shorting in cash is intraday-only (MIS); overnight short exposure is expressed via stock/index futures or options; institutional SLB (securities lending and borrowing) exists but is thin. A stock locked at lower circuit cannot be shorted or exited.

## 9. Key ratios — definitions, typical ranges, failure modes

| Ratio | Formula | Typical range (heuristic, 2020s) | Read | Failure mode |
|---|---|---|---|---|
| P/E (trailing / forward) | Price / EPS | S&P 500 ~17-22x fwd; Nifty 50 ~18-23x fwd; growth tech 25-40x; banks 8-14x; utilities 14-18x; energy 8-14x; Indian consumer staples 40-70x; Indian small caps wildly dispersed | Years of earnings you pay for | Meaningless with negative/cyclical-peak earnings; use normalised EPS for cyclicals |
| EV/EBITDA | Enterprise value / EBITDA | Industrials 8-14x; telecom 5-8x; software 15-30x; cement (India) 10-18x; oil majors 4-7x | Capital-structure-neutral multiple | Ignores capex intensity (EBITDA ≠ cash); leases (IFRS 16) inflate EBITDA |
| P/B | Price / Book equity | Banks 0.7-3x (Indian private banks 2-4x, PSU banks 0.7-1.5x); asset-light firms not meaningful | Valuation vs accounting net assets | Book can be stale or impaired; intangibles distort |
| ROE | Net income / avg equity | Quality threshold ~15%; Indian FMCG 30-80%; banks 12-18% | Return on shareholder capital | Boosted by leverage; decompose via DuPont (margin × turnover × leverage) |
| ROCE / ROIC | EBIT(1−t) / (equity + debt − cash) | > 15% sustained = quality; India small-cap median well below | Return on all capital regardless of financing | Cyclical peaks masquerade as quality |
| FCF yield | Free cash flow / market cap (or EV) | 3-6% "fair" for mature businesses; < 2% pricing high growth | Cash return available to holders | One-off working-capital swings; capex holidays flatter FCF |
| Debt/Equity; Net debt/EBITDA | Total debt / equity; net debt / EBITDA | Net debt/EBITDA > 3x is stretched (utilities/REITs run higher by design); Indian infra/real estate often 2-5x | Balance-sheet risk | Off-balance-sheet debt, promoter-level debt (India), hidden leases |
| Interest coverage | EBIT / interest | > 3x comfortable; < 1.5x distress watch | Ability to service debt | Falls fast when rates reset on floating debt |
| PEG | P/E / EPS growth (%) | ~1 "fair" folk heuristic | Growth-adjusted P/E | Growth estimates are the least reliable input |
| EV/Sales | EV / revenue | Pre-profit tech 3-15x | For loss-makers | Says nothing about margins |
| Dividend yield | DPS / price | S&P ~1.3-1.8%; Nifty ~1.2-1.5%; PSU/utilities 3-6% | Income; sometimes value trap | High yield often signals expected cut |
| Cash conversion | CFO / EBITDA or CFO / net income | > 0.8 healthy | Are profits real? | Receivable build-ups (India small caps) |

Sector-appropriate metric: banks → P/B, ROE, NIM, GNPA/NNPA, credit cost, CASA; insurers → embedded value, VNB; REITs → FFO, cap rate, NAV; E&P → EV/2P reserves, netbacks; refiners → GRM, EV/complexity barrel; software → EV/Sales, rule of 40, NRR; semis → EV/EBITDA on normalised cycle, book-to-bill, inventory days; airlines → EV/EBITDAR, CASK/RASK; telecom → EV/EBITDA, ARPU.

## 10. Glossary (≈60 terms)

| Term | Meaning |
|---|---|
| ADV | Average daily volume |
| Alpha / Beta | Return unexplained by market / sensitivity to market |
| AP (authorised participant) | Institution that creates/redeems ETF shares against baskets |
| Ask / Bid / Mid | Lowest offer / highest bid / average |
| ATR | Average true range; daily volatility in price units |
| Backwardation / Contango | Futures below spot (near > far) / above spot (near < far) |
| Basis | Futures − spot (or perp − index in crypto) |
| Basis point (bp) | 0.01% |
| Block / Bulk deal (India) | Negotiated large trade in a window / any trade > 0.5% of shares by one client |
| Bookbuilding | IPO price discovery via institutional bids |
| Breadth | Fraction of constituents rising or above moving averages |
| Buyback | Company repurchasing its own shares |
| CAD | Current account deficit (macro), not Canadian dollar in Indian context; disambiguate |
| Carry | Yield earned by holding (rate differential in FX; roll yield in futures) |
| Circuit / price band | Exchange-imposed daily move limit (India: 2/5/10/20%) |
| Consensus | Median analyst/economist estimate the surprise is measured against |
| COT | CFTC Commitments of Traders positioning report (Fridays) |
| Crack spread | Refining margin: product prices − crude |
| Delta / Gamma / Vega / Theta | Option sensitivity to price / to delta / to IV / to time |
| DII / FII (FPI) | Domestic / foreign institutional investors (India) |
| Dilution | Increase in share count reducing per-share claims |
| Drawdown | Peak-to-trough decline |
| Duration | Bond price sensitivity to yields |
| EPS | Earnings per share |
| Ex-date / record date | Date after which a buyer does not receive the dividend / date of holder registration |
| Expiry / settlement | Derivative maturity / cash or physical closeout |
| Float | Shares available for public trading |
| Funding rate | Periodic payment between perp longs and shorts |
| Gap | Open price away from prior close |
| GRM | Gross refining margin ($/bbl) |
| Guidance | Company's forward estimates |
| Hedge ratio | Units of hedge per unit of exposure |
| HTB (hard to borrow) | Stock with scarce/expensive borrow |
| Implied vol (IV) | Volatility implied by option prices; IV rank/percentile for context |
| Lot size | Minimum contract quantity (India F&O) |
| Margin call | Demand for additional collateral |
| Mark-to-market | Daily revaluation at settlement price |
| Momentum | Persistence of past returns (3-12 month) |
| NAV | Net asset value per share of a fund |
| NIM / GNPA / CASA | Bank net interest margin / gross non-performing assets / current+savings deposit share |
| Notional | Face value controlled by a derivative |
| OI (open interest) | Outstanding derivative contracts |
| OPEX / CAPEX | Operating / capital expenditure |
| Pledge (promoter) | Promoter shares pledged as loan collateral (India) |
| Pre-open / post-close | Auction/order sessions around regular hours |
| Prime broker | Bank providing leverage, custody, borrow to funds |
| Promoter | Controlling shareholder group (India) |
| Put/call ratio | Put volume or OI / call volume or OI; sentiment gauge |
| QT / QE | Central-bank balance-sheet shrink / expand |
| Rebalance | Scheduled index or fund reweighting |
| Real yield | Nominal yield − expected inflation |
| Risk-on / risk-off | Regime of rising / falling appetite for volatile assets |
| Roll | Moving a futures position to a later contract |
| Sharpe | Excess return / volatility |
| Short interest | Shares sold short outstanding |
| Skew | IV of puts vs calls; downside fear gauge |
| Slippage | Fill price vs intended price |
| Spread (bid-ask; credit; time) | Ask−bid; corporate yield − sovereign; near contract − far contract |
| SPAN | Exchange futures margin methodology |
| Squeeze | Forced covering (short) or forced selling (long) accelerating price |
| Stop hunt | Price pushed through obvious stop clusters then reversing |
| T+1 / T+0 | Settlement one business day after / same day as trade |
| Tick | Minimum price increment |
| Term premium | Extra yield for holding long bonds beyond expected short rates |
| VaR / ELM | Value-at-risk margin / extreme loss margin (India cash segment) |
| VIX / India VIX | 30-day implied vol of S&P 500 / Nifty 50 options |
| VWAP | Volume-weighted average price; execution benchmark |
| Whipsaw | Rapid reversal triggering stops both ways |
| YoY / QoQ / MoM | Year-, quarter-, month-on-year growth |

## How an agent uses this

- Before proposing any instrument, fill: asset class, venue, session hours (see 02), settlement, ADV/dollar ADV, spread, and embedded leverage. If any is unknown, the proposal is incomplete.
- Convert every "news" claim into a flow statement: who must buy/sell because of this, how much, over what horizon, and is it already in the price (compare to consensus/prior positioning).
- Use the right ratio for the sector (Section 9 footnote); flag P/E on cyclicals at peak margins and EBITDA on capex-heavy businesses as low-confidence signals.
- Size to exit liquidity: cap single orders at ~1% of ADV and treat leverage L as "ruin at a 1/L adverse gap"; this is a constraint, not a preference.
- Match the participant type to the horizon of the claim (dealers/HFT intraday; CTAs/hedge funds days-weeks; allocators/central banks months) and state which participant is assumed to be the marginal price-setter.
- Any numeric range in this file is a heuristic with a stated failure mode; cite it as such and never as certainty.

Last reviewed: 2026-09-05

## Sources

- SEC, Reg T / Reg SHO overview: https://www.sec.gov/investor/pubs/regsho.htm
- FINRA margin requirements: https://www.finra.org/rules-guidance/key-topics/margin-accounts
- NYSE trading hours and auctions: https://www.nyse.com/markets/hours-calendars
- SEBI peak margin framework (circular Jul 2020, phased to 100% Sept 2021): https://www.sebi.gov.in/legal/circulars/jul-2020/collection-and-reporting-of-margins-by-trading-member-tm-clearing-member-cm-in-cash-segment_47133.html
- AMFI/SEBI market-cap categorisation (large/mid/small): https://www.amfiindia.com/research-information/other-data/categorization-of-stocks
- CFTC Commitments of Traders: https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm
- CME SPAN margin overview: https://www.cmegroup.com/clearing/risk-management/span-overview.html
- Cboe VIX methodology: https://www.cboe.com/tradable_products/vix/
