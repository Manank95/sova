# 04 — Macro Release Playbook

**Purpose:** For each scheduled macro release that matters to Sova's universe (US equities/futures, crude, gold, USD, INR, Indian equities, BTC), state what it measures, when it prints, where consensus comes from, the typical first-order reaction by asset with rough magnitude and persistence, then the regime concepts and the second-order chain method that turns a print into an India-side hypothesis. All reaction magnitudes are heuristics conditioned on "normal" regimes; the regime section explains when the sign flips.

## 1. Reading a release correctly

1. **Surprise, not level:** reaction ∝ (actual − consensus), scaled by the recent volatility of surprises and by how much the market cares about that variable this cycle (2022-23: inflation prints dominated; 2025-26: labour prints dominate when the Fed's concern is employment).
2. **Revisions and composition** often matter more than the headline: NFP prior-month revisions, CPI core services ex-shelter ("supercore"), ISM new orders/prices paid, retail sales control group.
3. **Positioning** amplifies: check CFTC COT, put/call, and recent trend. The first 1-5 minutes can reverse fully when the headline and the details disagree.
4. **Rates are the transmission**: nearly every reaction below runs through the 2y (Fed path) and 10y (discount rate/term premium) and then to USD, gold, EM FX and equities. Log the yield move first.
5. **Persistence** is short for most prints (hours to 1-2 sessions) unless the print changes the policy path narrative; central-bank decisions and pivots persist for weeks.

Consensus sources: Bloomberg and Reuters economist polls (via news wires), Trading Economics, Investing.com and ForexFactory calendars, CME FedWatch (implied policy path), Cleveland Fed Inflation Nowcast (CPI/PCE), Atlanta Fed GDPNow, NY Fed Nowcast, Kalshi/Polymarket release markets (crowd consensus; informative but unverified), for India: Reuters/Bloomberg polls, RBI professional forecasters survey, CMIE.

Notation in tables: **Hot** = above consensus (stronger growth / higher inflation / more hawkish). Reactions are for Hot; Cold is approximately the mirror. Magnitudes are rough interquartile ranges for a one-standard-deviation surprise in a normal regime.

## 2. US releases

| Release | Measures | Cadence / time | Hot reaction (first-order) | Magnitude (1σ surprise) | Persistence |
|---|---|---|---|---|---|
| CPI (headline, core; BLS) | Consumer prices; core ex food/energy; supercore services | Monthly ~10th-14th, 08:30 ET (2026 dates in 02) | Equities ↓, 2y/10y ↑, USD ↑, gold ↓, oil ↔ (slightly ↓ on demand fears), INR ↓ (offshore), BTC ↓ | 0.1pp core MoM miss/beat: S&P ∓0.5-1.5%, 10y ±5-12bp, DXY ±0.3-0.7%, gold ∓0.5-1.5%, BTC ∓1-4% | Intraday to 2 sessions; longer if it shifts FedWatch pricing by >10bp for the next meeting |
| Core PCE (BEA) | Fed's preferred inflation gauge; mostly predictable from CPI+PPI | Last week of month, 08:30 ET | Same direction as CPI but muted because components are known | Half the CPI response unless the nowcast was wrong | Hours |
| Employment Situation (NFP, unemployment, AHE) | Payroll change, unemployment rate, wages | First Friday, 08:30 ET | Hot payrolls/wages: yields ↑, USD ↑, gold ↓; equities ambiguous (good news = bad news in inflation regimes; good news = good news in growth-scare regimes) | ±100k payroll surprise ≈ 10y ±5-10bp, DXY ±0.3-0.6%; unemployment ±0.1pp is comparable | 1-2 sessions; sets tone into CPI |
| FOMC decision + statement + SEP (dot plot) + presser | Policy rate, forward guidance, balance sheet, projections | 8/yr, 14:00 ET statement, 14:30 ET presser (dates in 02) | Hawkish: 2y ↑ most, 10y ↑ less (flattening), USD ↑, gold ↓, equities ↓, BTC ↓, INR ↓ next morning; dovish mirror with steepening | S&P ±1-2%, 2y ±10-20bp, DXY ±0.5-1%, gold ±1-2%; dot-plot median shift of 25bp is the key number | Days to weeks; 14:00 vs 14:30 reversals are common — wait for the presser |
| GDP (advance) | Real growth QoQ annualised; also PCE deflator | ~4 weeks after quarter end, 08:30 ET | Hot: yields ↑, USD ↑; equities mildly ↑ unless inflation component hot | Smaller than CPI/NFP: 10y ±3-6bp | Hours |
| ISM Manufacturing / Services PMI | Diffusion index (50 = neutral); sub-indices: new orders, prices paid, employment | 1st / 3rd business day, 10:00 ET | Hot: cyclicals ↑, yields ↑, USD ↑, oil ↑ (demand), copper ↑; prices-paid spikes hurt bonds | S&P ±0.3-0.8%, 10y ±3-7bp | Hours to 1 session |
| Retail sales (control group) | Nominal consumer spending | Mid-month, 08:30 ET | Hot: yields ↑, USD ↑, discretionary ↑ | 10y ±3-6bp | Hours |
| Initial jobless claims | Weekly layoffs proxy | Thursdays 08:30 ET | Rising claims: yields ↓, USD ↓, gold ↑, equities mixed | Small unless > ±20k vs consensus or a trend break | Hours; matters most in growth-scare regimes |
| EIA Weekly Petroleum Status Report | Crude, gasoline, distillate inventories; Cushing; production; refinery runs; implied demand | Wed 10:30 ET (Thu in holiday weeks) | Larger-than-expected crude build: WTI ↓; draw: WTI ↑; product draws support cracks | ±3-5 mb surprise ≈ WTI ∓1-3% within 30 min; often faded by settlement if products contradict | Hours; cumulative trend vs 5-yr average matters more |
| API weekly inventories | Industry preview of EIA | Tue 16:30 ET | Sets expectations for EIA; moves CL in thin post-settlement trade | ±0.5-1.5% | Overnight until EIA |
| CFTC COT | Speculative positioning (Tue data, Fri release) | Fri 15:30 ET | Extreme net-long in CL/GC/ES = fragility to reversals | Not a same-day mover | Weeks (context) |

## 3. Non-US central banks and data

| Release | Measures | Cadence / time | Hot / hawkish reaction | Magnitude | Persistence |
|---|---|---|---|---|---|
| ECB decision + presser | Deposit rate, guidance, PEPP/APP | 8/yr, 14:15 CET decision, 14:45 CET presser | Hawkish: EUR ↑ (DXY ↓ mechanically, 57.6% weight), Bunds ↓, European banks ↑, EU equities ↓ | EUR/USD ±0.5-1%, DXY ∓0.3-0.6% | Days |
| BoJ decision | Policy rate, JGB purchase pace, YCC legacy | 8/yr, ~11:30-13:00 JST (no fixed time) | Hawkish: JPY ↑ sharply, Nikkei ↓, global carry unwind risk (Aug 2024), US yields ↑ (repatriation), Nasdaq ↓ | USD/JPY ±1-3%; tail: carry unwind moves 5-10% over days | Days to weeks when carry unwinds |
| BoE decision | Bank Rate, votes split | 8/yr, 12:00 UK | Hawkish: GBP ↑, gilts ↓, FTSE ↓ | GBP/USD ±0.5-1% | Days |
| OPEC+ decision | Production quotas, voluntary cuts, compensation schedules | Ministerial ~Jun/Dec; JMMC bi-monthly; 8-country monthly (often weekend) | Cut/extension: Brent ↑ 2-5% at Sunday open; unwind/hike: Brent ↓ 2-5%; surprise vs leaks is the tradable part | 2-6% gap; frequently faded within a week if demand narrative dominates | Days to weeks; structural if it changes 2H balance estimates |
| RBI MPC | Repo rate, stance (accommodative/neutral/withdrawal), CRR, liquidity measures, growth/inflation forecasts | 6/yr, 10:00 IST | Hawkish: INR ↑ (mildly), G-sec yields ↑, Nifty Bank/Realty/Auto ↓, Nifty IT ↔; dovish mirror; CRR cuts are strongly bank-positive | Nifty ±0.5-1.5%, 10y G-sec ±5-10bp, USD/INR ∓0.1-0.3% | Days; stance changes persist for weeks |
| India CPI (MoSPI) | Headline; food (~46% weight); core | 12th (next working day if holiday), 16:00 IST (verify) | Hot: G-sec yields ↑, rate-cut hopes fade, banks/NBFCs ↓ next session; INR mildly ↑ | Nifty ±0.3-0.8% next open; 10y G-sec ±3-8bp | Days; a food-inflation spike changes RBI odds more than core |
| India IIP | Industrial output | 28th, 16:00 IST (verify) | Minor; capital-goods and consumer-durables components read for capex/consumption | Small | Hours |
| India GST collections | Indirect-tax receipts; consumption/compliance proxy | ~1st of month (portal) | Strong: sentiment positive for consumption names; fiscal comfort supports G-secs | Small unless record/collapse | Sentiment only |
| India trade balance | Goods deficit; oil and gold imports | ~15th, afternoon IST | Wide deficit: INR ↓; supports RBI USD sales | USD/INR ±0.1-0.2% | Days |
| China NBS / Caixin-RatingDog PMI | Factory and services activity | Last day / 1st business day, 09:30 / 09:45 CST | Hot: copper ↑, iron ore ↑, AUD ↑, oil ↑, metals equities ↑ (Hindalco, Tata Steel), EM ↑ | Copper ±1-2%, AUD ±0.3-0.6% | Hours to days |
| China trade data | Exports/imports; crude, copper, soybean import volumes | ~7th-10th, ~11:00 CST | Strong crude imports: Brent ↑; strong exports: risk-on Asia | Oil ±0.5-1.5% | Hours |
| China CPI/PPI, credit (TSF) | Deflation gauge; credit impulse | ~9th-10th / 10th-15th | Weak: deflation narrative → commodities ↓, CNY ↓ (fix watched), global disinflation impulse → US yields ↓ | Modest | Days (narrative) |

## 4. Regime concepts (which sign applies)

| Concept | Definition | Practical test | Trading implication |
|---|---|---|---|
| Risk-on / risk-off | Coordinated appetite shift: equities, HY credit, EM FX, AUD, BTC up together (on) or down while USD, JPY, CHF, Treasuries, gold rise (off) | Cross-asset correlation over 5-20 sessions; VIX level and term structure; HY OAS | In risk-off, chains that assume idiosyncratic pricing fail; everything trades as one factor. Wait for dispersion to return |
| Dollar smile | USD strengthens both when US growth outperforms (right side) and in global crisis (left side); weakest when global growth is synchronised and the Fed is easing (middle) | Ask which side of the smile the current USD move is on | Right-side USD strength is tolerable for US equities and bad for EM; left-side hurts everything including US equities |
| "Good news is bad news" | Inflation-fighting regime: strong data raises rate expectations and hurts equities; reverses to "good news is good news" when the market fears recession | Sign of the equity reaction to a hot NFP/ISM print over the last 3 prints | Determines the sign of the equity column in Section 2; re-estimate the regime after each NFP/CPI |
| Yield-curve inversion / re-steepening | 2s10s < 0 signals expected cuts; bull steepening (front end falls) = easing into weakness; bear steepening (long end rises) = fiscal/term-premium stress | Track 2s10s and the reason for steepening | Bear steepening is the most hostile regime for long-duration equities, REITs, EM; bull steepening supports small caps only after growth stabilises |
| Real yields vs gold | Gold ≈ inverse of 10y TIPS real yield, modulated by USD and central-bank/EM demand (2022-25 decoupling: gold rose despite high real yields due to official-sector buying) | Regress 20-day gold vs real-yield changes; if the relationship has broken, do not use real yields for gold calls | Use real yields as the first-order gold driver only when the rolling correlation is still strongly negative |
| Liquidity regime | Fed balance sheet, TGA, reserve balances, reverse-repo drain; global M2 | Net liquidity proxies; BTC and Nasdaq as high-beta liquidity assets | BTC and unprofitable tech are liquidity thermometers; a chain that predicts BTC must go through liquidity, not fundamentals |
| Inflation vs growth shock in oil | Supply-driven oil spike (geopolitics/OPEC) = stagflationary: yields up, equities down, INR down; demand-driven oil rise = reflationary: cyclicals up, INR less hurt | Was the move caused by supply news or by growth data? | Determines whether Indian equities' negative oil beta is large (supply) or small (demand) |
| Term premium / fiscal dominance | Long yields rising without policy-rate changes (deficits, issuance, foreign selling) | 10y up while 2y flat; failed auctions; swap spreads | Equity multiples compress independent of earnings; USD reaction ambiguous; gold benefits |

## 5. Second-order chain method (release → India)

Template: **release → rates → USD → global risk/EM flows → USD/INR → India sectors**, with a horizon and a falsifier at each link.

Example: hot US CPI (core +0.4% MoM vs +0.3% consensus).

| Link | Mechanism | Expected sign / size | Horizon | Falsifier |
|---|---|---|---|---|
| 1. Rates | Fed path repriced; 2y +10-15bp, 10y +6-10bp | ↑ yields | Minutes | 2y flat within 30 min → market had it priced; abandon chain |
| 2. USD | Rate differential widens; DXY +0.4-0.7% | ↑ USD | Minutes-hours | DXY fails to hold gains into London close next day |
| 3. EM flows | Higher US yields + stronger USD → FII selling of EM equities, EM bond outflows | Nifty FII net sell for 1-5 sessions | 1-5 sessions | NSE FII data shows net buying on the next 2 sessions |
| 4. USD/INR | Outflows + USD strength → INR weaker; RBI smooths (sells USD), so move is 0.1-0.4%, not 1% | ↓ INR | 1-3 sessions (NDF moves overnight) | NDF unchanged at 09:00 IST next day |
| 5. India sectors | Weaker INR: IT ↑ relative, importers ↓; higher global yields: Nifty Bank/NBFC/Realty ↓; oil in INR ↑ → OMCs/paints/aviation ↓ | Relative, not absolute: Nifty IT vs Nifty Bank spread +0.5-1.5% | 1-5 sessions | Spread moves the other way on day 1-2 with volume |
| 6. Policy feedback | Persistent INR weakness + imported inflation → RBI more hawkish → G-sec yields ↑ | Only if link 4 exceeds ~1% over two weeks | Weeks | RBI commentary dovish; reserves stable |

Rules for chains: each link carries a probability; multiply them (a 5-link chain of 0.8s is 0.33); state the weakest link; the horizon of the chain is the sum of link horizons, not the first one; define what evidence closes the chain early (the falsifier at any link kills everything downstream).

## 6. Quick cross-reference — first-order sign table (Hot/hawkish print)

| Print | S&P | Nasdaq | 10y yield | DXY | Gold | WTI | USD/INR | Nifty (next open) | BTC |
|---|---|---|---|---|---|---|---|---|---|
| US CPI hot | ↓ | ↓↓ | ↑ | ↑ | ↓ | ↔/↓ | ↑ (INR weaker) | ↓ | ↓ |
| NFP hot (inflation regime) | ↓ | ↓ | ↑ | ↑ | ↓ | ↑ | ↑ | ↓ | ↓ |
| NFP hot (growth-scare regime) | ↑ | ↑ | ↑ | ↑ | ↓ | ↑ | ↔ | ↑ | ↑ |
| FOMC hawkish | ↓ | ↓↓ | ↑ (2y more) | ↑ | ↓ | ↓ | ↑ | ↓ | ↓ |
| ISM hot | ↑ cyclicals | ↔ | ↑ | ↑ | ↓ | ↑ | ↔ | ↑ | ↔ |
| EIA large crude build | ↔ | ↔ | ↔ | ↔ | ↔ | ↓ | ↓ (INR better) | ↑ OMCs/aviation | ↔ |
| OPEC+ surprise cut | ↓ | ↓ | ↑ (breakevens) | ↑ | ↔ | ↑↑ | ↑ | ↓ | ↓ |
| RBI hawkish | ↔ | ↔ | ↔ | ↔ | ↔ | ↔ | ↓ | ↓ (banks, realty) | ↔ |
| India CPI hot | ↔ | ↔ | ↔ | ↔ | ↔ | ↔ | ↓ (mild) | ↓ | ↔ |
| China PMI hot | ↑ | ↔ | ↑ | ↓ | ↔ | ↑ | ↓ | ↑ metals | ↑ |
| BoJ hawkish surprise | ↓ | ↓↓ | ↑ | ↓ (JPY up) | ↑ | ↓ | ↔/↑ | ↓ | ↓↓ |

## 7. Release-day protocol

| Phase | Time | Actions | Output |
|---|---|---|---|
| T−24h | Day before | Record consensus (median, range, whisper if any), prior print and revisions, current regime label, positioning (COT, OI, funding, FII net), FedWatch path, and the sign table row expected | Pre-release note with expected reaction by asset |
| T−1h | | Confirm release time in UTC and DST state (02 §1); confirm venues open; note overlapping releases (e.g., CPI + claims on the same 08:30 ET) | Checklist |
| T+0 to T+5 min | Print | Capture headline and components vs consensus; surprise in σ units; first prints of 2y/10y, DXY, ES/NQ, gold, WTI, BTC | Reaction log (numbers, not adjectives) |
| T+30 min | | Check whether the move held or reversed; identify which component the market keyed on; note liquidity (spreads) | Updated reaction log |
| T+1 session | Next close | Persistence check: did yields/USD retain > 50% of the move? Did the sign match the regime prior? | Regime confirmation or re-label |
| Post-mortem | Within 2 sessions | Compare to the tables in §2-3; if the sign or magnitude was off by more than the stated range, record why (positioning, composition, competing news) and update the regime label | Ledger entry used for future base rates |

## 8. Common misreads

| Misread | Correct handling |
|---|---|
| Treating the headline as the surprise when the market keyed on a component (core vs headline CPI; unemployment vs payrolls; ISM prices paid vs headline) | Log all components; identify the one that moved the 2y |
| Ignoring revisions (NFP prior two months; GDP second/third estimates; EIA monthly revisions of weekly production) | Compute net-of-revision surprise |
| Seasonal-adjustment artefacts (January residual seasonality in CPI/NFP; weather in payrolls and housing; strikes) | Read the release notes; discount the print's signal when the agency flags distortions |
| Government shutdowns or agency delays shifting release dates | Check the agency schedule on the day; do not assume the calendar |
| Averaging two conflicting inflation gauges (CPI vs PCE) into one story | They differ by construction (weights, OER, medical); use the one the Fed targets for policy inference (PCE) and the one markets trade on (CPI) |
| Reading India CPI without the food/core split | Food (~46% weight) drives headline volatility; RBI reacts to persistence in core and to second-round effects, not to a single vegetable spike |
| Reading OPEC+ quota changes as barrels | Compare to actual production and compliance; several members cannot produce their quota |
| Assuming Fed presser tone equals statement tone | The two often diverge; the 14:00-14:30 move can reverse fully; wait for both before writing the reaction |
| Treating EIA weekly crude production as a hard datapoint | It is a model estimate revised monthly (PSM); use trends and monthly data for levels |
| Attributing a move to the release when a competing headline landed in the same window | Check the news timeline to the minute before attributing causality |

## 9. Political and policy-regime outcomes (elections, coalitions, leadership changes)

An election is a scheduled release whose "print" is a change in who sets fiscal, regulatory, trade and foreign policy. Read it with the same discipline as §7: record what was priced (polls, prediction markets, futures into the count), then the outcome, then the sign table row — and separate the **index** reaction from the **rotation**, because the durable move is almost always in sectors, rates and the dollar, while the first session's index move often reverses as positioning unwinds.

Method: outcome → expected policy path (fiscal impulse, taxes, regulation, tariffs/trade, defense and foreign policy, energy policy) → rates and USD → sectors and regions. Each link carries a probability and a falsifier (09). The horizon of the policy repricing is days to weeks; the horizon of the positioning unwind is one to two sessions.

| US outcome | Index (first session) | Durable sector/asset reads | Rates / USD | India / EM second order |
|---|---|---|---|---|
| Divided government / gridlock (an opposition chamber or two) | Often up on "clarity"; fade risk next session | Lower fiscal impulse: Treasuries ↑; policy-dependent names reprice (defense, fossil energy, Musk complex ↓ when the losing side backed them; renewables, hospitals ↑ when the winning side does) | Yields ↓, USD ↓ (less deficit, less tariff risk) | Tariff-relief trade: India IT, EM ↑; USD/INR ↓ |
| Unified government, right-leaning | Up on deregulation / tax hopes | Banks, small caps, fossil energy, defense ↑; renewables, managed care policy risk ↔/↓; crypto ↑ | Yields ↑ (deficits), USD ↑ (tariffs) | USD/INR ↑, FII outflow risk, India IT ↓ on visa/tariff rhetoric |
| Unified government, left-leaning | Mixed; tax and regulation fears vs spending | Renewables, infrastructure, hospitals ↑; defense, fossil energy, big-tech antitrust targets, pharma pricing ↓ | Yields ↑ on spending, USD ↔ | Trade relief ↑, climate-linked commodity demand ↑ |
| Contested / delayed result | Down, VIX ↑ | Gold ↑, Treasuries ↑, cyclicals ↓ until resolution | USD ↑ (haven) | EM ↓, USD/INR ↑ |
| Leadership change in a G20 economy (coalition collapse, resignation) | Local index ↓ on uncertainty | Local banks and bonds first; the policy read follows the successor's platform | Local currency ↓ | Through USD and risk appetite only |

Rules: (1) the sign table is a prior, not a forecast — write what was priced before applying it; (2) a sector call needs a named policy mechanism with a date (a committee, a budget vote, an executive order), not a party label; (3) the first-session index move is the least reliable row in the table; (4) attribute only what passes through the outcome — a coincident selloff (an AI-capex washout, an earnings miss) is not the election's doing even if it shares the day; (5) express the view with the instrument that scores the thesis (sector ETF, TLT/IEF, UUP, GLD, ITA) and name the leveraged leg only as the owner's execution instrument, one session at a time.

Protocol: **T−1** scenario map (two or three outcomes, the sector map for each, the instruments bull and bear, the futures reaction expected); **T+0** confirm the outcome at count time and log the futures/USD/Treasury first prints; **T+open** check which side of the map the cash tape chose and whether the index move is reversing; **T+1 to T+5** persistence check per sector call; post-mortem within two sessions into the ledger (what was priced, what moved, which link failed).

## How an agent uses this

- On every scheduled print, record: consensus, actual, surprise in σ units, the 2y/10y move at +5 and +30 minutes, and the regime label in force (Section 4); only then write the reaction narrative.
- Use the sign table (Section 6) as a prior and report divergences from it explicitly — a print that "should" have moved yields but did not is itself evidence about positioning and regime.
- Always extend a US print to India through the six-link template (Section 5) with per-link probabilities and falsifiers; never jump from "US CPI hot" to "buy Nifty IT" in one step.
- Cap persistence claims: data prints → hours to 2 sessions; central-bank decisions → days to weeks; OPEC+/geopolitical supply shocks → depends on physical follow-through (see 05).
- Re-estimate the "good news is bad news" regime after each NFP and CPI; the sign of the equity reaction is not stable across quarters.
- Where a release time or date is marked (verify) in 02, confirm before scheduling a monitoring task around it.
- For an election, referendum or leadership outcome use §9: write what was priced first, call sectors/rates/USD before the index, and attribute only what passes through the outcome.

Last reviewed: 2026-11-06 (§9 political and policy-regime outcomes added after the 2026-11-04 US midterms)

## Sources

- BLS release calendars (CPI, Employment Situation): https://www.bls.gov/schedule/news_release/
- BEA release schedule (GDP, PCE): https://www.bea.gov/news/schedule
- Federal Reserve — FOMC calendars, statements, SEP: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
- CME FedWatch tool: https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html
- Cleveland Fed Inflation Nowcasting: https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting
- Atlanta Fed GDPNow: https://www.atlantafed.org/cqer/research/gdpnow
- ISM Report on Business: https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/
- EIA Weekly Petroleum Status Report: https://www.eia.gov/petroleum/supply/weekly/
- ECB monetary policy decisions and calendar: https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html
- Bank of Japan MPM schedule: https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm
- Bank of England MPC dates: https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates
- RBI monetary policy statements: https://www.rbi.org.in/Scripts/BS_ViewMonetaryPolicy.aspx
- MoSPI press releases (CPI, IIP): https://www.mospi.gov.in/press-release
- OPEC press releases and meeting outcomes: https://www.opec.org/opec_web/en/press_room/28.htm
- National Bureau of Statistics of China (PMI): http://www.stats.gov.cn/english/
- ICE US Dollar Index methodology (weights): https://www.ice.com/products/194/US-Dollar-Index-Futures
