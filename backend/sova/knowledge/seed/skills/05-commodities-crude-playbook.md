# 05 — Commodities and Crude Oil Playbook

**Purpose:** Give agents a working model of the crude oil market (the commodity with the tightest link to Sova's India thesis), the data and signals that move it, the physical chokepoints and shipping intelligence that OSINT can observe, and India's specific exposure through import dependence, fuel pricing and listed companies; plus compact driver notes for gold, silver, copper and natural gas, and seasonality with its caveats. Includes two chain templates with per-link horizons.

## 1. Crude supply and demand — the balance sheet mindset

- Global liquids demand is ~103-104 mb/d (2025-26 estimates; IEA, OPEC and EIA differ by 1-2 mb/d on methodology) (verify current). Annual growth swings between ~0.7 and 1.5 mb/d in normal years; the demand *growth* estimate revisions are what move prices, not the level.
- Supply blocs: OPEC+ ~40% of global crude and effective price-setter via spare capacity; US ~13.5 mb/d crude (record highs 2024-25) (verify) plus ~6-7 mb/d NGLs; other non-OPEC growth from Brazil, Guyana, Canada, Norway. Spare capacity (mostly Saudi Arabia, UAE, Kuwait) of ~4-6 mb/d (verify) is the buffer that caps geopolitical spikes when OPEC+ chooses to use it.
- Price forms at the margin: **inventories** are the residual that tells you whether supply exceeded demand. A market "in deficit" draws stocks and backwardates the curve; "in surplus" builds stocks and flattens/contangos it. Read the curve (Section 4) before reading headlines.
- Elasticities are low in the short run (weeks): a 1% supply loss can move price 5-15% until demand destruction, SPR releases, or spare capacity respond. Over 6-18 months, high prices bring supply (shale, OPEC+ unwind) and demand substitution.

## 2. OPEC+ mechanics

- Structure: OPEC (12 members) plus ~10 non-OPEC partners led by Russia. Decisions: full ministerial (~June and ~late Nov/early Dec), Joint Ministerial Monitoring Committee roughly every two months (recommends, does not decide), and since 2023-24 a subgroup of eight countries making **voluntary cuts** that meets monthly, often on a Sunday, to set the next month's increment (verify current cadence).
- Levers: group quotas (reference production baselines are politically contested — UAE, Nigeria, Angola which left in 2024), voluntary cuts layered on top, **compensation cuts** for past over-production (Iraq, Kazakhstan, UAE chronic over-producers), and Saudi OSPs (official selling prices to Asia, published ~5th of month) which signal how tight Aramco sees the Asian market.
- Reading a decision: (1) headline barrels vs leaks in the prior week (Reuters/Bloomberg delegate sourcing is usually accurate); (2) whether the change is to *quotas* or to *actual* output (a quota hike by members already at capacity adds no barrels); (3) compliance track record; (4) statement language on "market conditions" and "flexibility to pause or reverse".
- Saudi strategy regimes alternate between price defence (cuts, 2023-24) and market-share defence (unwinding cuts into rising non-OPEC supply, 2025-26). The regime determines whether a demand scare is met with a cut (floor) or ignored (no floor).

## 3. US shale response and inventory data

- Shale reacts to price with a lag: price signal → rig additions (~2-4 months) → production (~4-6 months after rigs). Total lag ~6-9 months; the Baker Hughes rig count (Fridays 13:00 ET) and Permian DUC inventory are the leading indicators. Public producers now prioritise capital returns over growth, so the response is slower and less elastic than 2014-19. Rough WTI breakevens: $40-45 for core Permian, $55-65 for marginal acreage (verify).
- **EIA Weekly Petroleum Status Report** (Wed 10:30 ET): commercial crude stocks (ex-SPR), Cushing stocks, gasoline and distillate stocks, refinery utilisation, crude production (weekly estimate, revised monthly), imports/exports, product supplied (implied demand). Market focus: crude headline vs consensus, Cushing, and product draws/builds; the **adjustment factor** ("unaccounted-for crude") can swamp the signal in a single week — use 4-week trends and deviation from the 5-year seasonal average.
- **API** (Tue 16:30 ET) previews the EIA numbers with a different sample; divergences of several mb are common.
- **Cushing, Oklahoma** is the WTI delivery point; working storage ~75-80 mb, operational minimum ("tank bottoms") ~20 mb (verify). Approaching either bound distorts the WTI prompt spread independent of global balances (the April 2020 negative print was a Cushing capacity event).
- **SPR**: drawn from ~640 mb (2020) to ~350 mb (mid-2023); refilled slowly to ~400 mb by 2025 (verify). Emergency releases (1 mb/d in 2022) can cap spikes for months; refill purchases add a small bid at low prices. Policy-driven, so watch DOE announcements.

## 4. Spreads as signals

| Spread | Definition | Normal range (heuristic) | Signal |
|---|---|---|---|
| Brent−WTI | ICE Brent − NYMEX WTI, same month | Brent premium $2-5 | Widening → US oversupply/export bottleneck or seaborne (Brent) disruption; narrowing → US export pull or Cushing tightness. Below $2, US exports become uneconomic to Europe |
| Prompt time spread (M1−M2) | Front month − second month | −$0.50 to +$1.50 | Backwardation > $1 = tight physical market; contango deepening = surplus, storage filling; the spread often leads the flat price by days |
| 6-month / 12-month spread | M1 − M7 / M1 − M13 | | Curve shape encodes the market's balance view; producers hedge in backwardation which caps the back end |
| 3-2-1 crack | 2×gasoline + 1×distillate − 3×crude, per bbl | $20-35 (US Gulf); spikes to $50+ in product shortages (2022) | Refiner margin; high cracks = product tightness (refinery outages, distillate demand) → benefits refiners (Reliance, IOC's refining segment; Valero, Marathon), and pulls crude demand |
| Singapore GRM | Asian complex refining margin | $3-10/bbl | Benchmark for Indian refiner earnings (Reliance, IOC, BPCL, HPCL); above $8 is a very good quarter |
| Dubai/Oman vs Brent (EFS) | Medium-sour Asian benchmark vs light-sweet Brent | Dubai discount $1-4 | Narrowing/flip = tightness in sour crude (OPEC+ cuts are mostly sour barrels; sanctions); India's refineries are configured for sour, so a Dubai premium is a direct margin hit |
| Urals discount | Russian Urals vs Brent | −$10 to −$20 post-2022 (verify current) | Narrowing = sanctions leakage / strong Indian and Chinese demand; widening = enforcement or buyer caution. Directly sets Indian refiners' feedstock advantage |

## 5. Chokepoints

| Chokepoint | Flow (crude + products) | Share | Bypass / notes |
|---|---|---|---|
| Strait of Hormuz | ~20 mb/d (2024; EIA) | ~20% of global petroleum liquids consumption; >25% of seaborne oil trade; ~20% of global LNG (Qatar) | Saudi East-West pipeline to Yanbu (5 mb/d, ~7 mb/d surge) and UAE Habshan-Fujairah (1.8 mb/d) give ~2.6 mb/d spare bypass. 84% of Hormuz crude goes to Asia; China, India, Japan, Korea = 69% (2024). Saudi = 38% of flows (5.5 mb/d). Hormuz has never been fully closed; tanker war (1980s) and 2019 attacks raised freight/insurance, not volumes |
| Strait of Malacca | ~23-24 mb/d (2023) (verify) | Largest by volume; Middle East → China/Japan/Korea | Alternatives (Sunda, Lombok) add days; risk is piracy/collision, not state closure |
| Suez Canal + SUMED pipeline | ~8-9 mb/d (2023) (verify); sharply lower in 2024-25 due to Red Sea attacks | ~10-12% of seaborne oil pre-2024 | Cape of Good Hope reroute adds ~10-14 days Europe-Asia; raises freight, tightens tanker supply, lengthens inventories-in-transit |
| Bab el-Mandeb (Red Sea) | ~8-9 mb/d (2023) (verify); roughly halved in 2024 | Gateway to Suez | Houthi attacks 2023-25 shifted flows to the Cape; Saudi crude can bypass via Yanbu |
| Turkish Straits (Bosporus/Dardanelles) | ~3 mb/d (verify) | Russian and Kazakh (CPC) exports from the Black Sea | Weather/insurance closures; Ukraine-war-related risk |
| Danish Straits | ~3 mb/d (verify) | Russian Baltic exports (Primorsk, Ust-Luga) | Shadow-fleet inspections/sanctions enforcement point |
| Cape of Good Hope | ~6 mb/d (2023), rising with Red Sea diversions (verify) | Not a chokepoint but the reroute | Longer voyages = more tonne-miles = higher freight |
| Panama Canal | ~1 mb/d (verify) | US Gulf products/LPG to Asia | Drought restrictions (2023-24) are a recurring risk |

## 6. Tanker and AIS-based signals

| Signal | How observed | Implication |
|---|---|---|
| Floating storage | Laden VLCC/Suezmax stationary > 7-14 days (Kpler, Vortexa, TankerTrackers public summaries; MarineTraffic) | Rising floating storage = onshore full or contango arbitrage = bearish flat price; falling = destocking, tightness |
| Shadow/dark fleet activity | AIS gaps, spoofed positions, ship-to-ship transfers off Malaysia (Iranian → "Malaysian blend" to China teapots), Kalamata/Ceuta (Russian), Fujairah anchorages; aged tankers with opaque ownership | Sanctions leakage supports supply; enforcement actions (OFAC/EU designations of vessels) tighten sour supply and lift Dubai/Urals differentials, hurting Indian refiners' feedstock discounts |
| Iranian exports | ~1.5-1.8 mb/d 2024-25, almost all to China (verify) | Iran-related tension is a supply-risk premium; actual barrels lost are only material if China's imports fall or Hormuz transit is affected |
| Russian seaborne exports | ~3.3-3.6 mb/d crude (verify); Baltic/Black Sea loadings weekly | India takes ~1.6-2.0 mb/d (verify) — the largest buyer since 2022; price-cap changes (G7 $60; EU lowered its cap in 2025 (verify)) alter Indian refiner discounts |
| Freight rates | VLCC TD3C (MEG→China) and Baltic dirty tanker index; $/day earnings | Spiking freight with flat crude = disruption or sanctions-related fleet shortage; raises delivered cost to India (CIF) even when Brent is stable |
| Insurance / war-risk premia | Lloyd's Joint War Committee listed areas; premium quotes as % of hull | Red Sea/Gulf escalation shows here first |
| Saudi/UAE pipeline flows and Yanbu loadings | AIS at Yanbu/Fujairah | Bypass being used = expectation of Hormuz risk |
| Refinery outages | Fires, maintenance, strikes (IIR/Reuters) | Product cracks, not crude, react first |

Rules: AIS signals are noisy (spoofing, transponder gaps); corroborate with at least one commercial tracker summary or official loading data before treating as a claim; label as INFERRED until then (see 10).

## 7. India's exposure

- **Import dependence ~87-88% of crude consumption** (PPAC; verify latest FY figure). Crude imports ~4.8-5.0 mb/d (~235-245 MMT/yr) (verify); largest suppliers 2023-25: Russia (~35-40% share), Iraq, Saudi Arabia, UAE, US (verify shares).
- Macro arithmetic (heuristics): every sustained +$10/bbl adds roughly $13-16 bn to the annual import bill, widens the current-account deficit by ~0.3-0.4% of GDP, adds ~0.3-0.5pp to headline CPI over two quarters (direct fuel + indirect transport/food), and pressures INR by ~1-2% absent RBI intervention. Reverse for falls. India is the most oil-sensitive large equity market after Turkey and Korea.
- **Fuel pricing pass-through**: petrol/diesel are nominally deregulated but OMCs (IOC, BPCL, HPCL) have held retail prices unchanged for long stretches around elections and inflation scares, absorbing under-recoveries when crude rises and earning outsized marketing margins when it falls. Government adjusts **excise duty** as the shock absorber (raised when crude falls, cut when it spikes). LPG is subsidised with periodic compensation to OMCs. Implication: OMC earnings are inversely related to crude *with a policy lag*, and the first-order market reaction to a crude spike is to sell OMCs on under-recovery fear.
- **Upstream** (ONGC, Oil India): realised price tracks Brent with a lag; the July 2022 windfall tax (SAED) capped upside until it was scrapped in Dec 2024 (verify); a fresh spike revives windfall-tax risk, so upstream beta to crude is asymmetric.
- **Reliance**: complex refiner (Jamnagar) benefiting from wide light-heavy differentials, cheap Russian barrels, and high cracks; O2C segment is a crack-spread play, but consolidated earnings are diversified (Jio, Retail), so its crude beta is modest.
- **Gas chain**: GAIL, Petronet LNG, city-gas distributors (IGL, MGL, Gujarat Gas) are LNG-price sensitive (JKM/TTF and Brent-linked contracts).
- **Losers on crude spikes**: aviation (IndiGo: ATF ~35-45% of costs), paints (Asian Paints, Berger: crude-derivative inputs ~50-60% of raw material), tyres, chemicals/petrochem users, FMCG packaging, cement (fuel/freight), logistics; consumers via transport fares. **Winners**: ONGC, Oil India, oilfield services, Reliance (conditionally), coal (Coal India) as substitution narrative.

## 8. Chain templates

### 8a. Hormuz disruption (credible threat or partial closure)

| Link | Effect | Horizon | Confidence driver / falsifier |
|---|---|---|---|
| 1 | Brent gaps +5-15% at the first open (Sunday 23:00 UK if weekend); Dubai/Oman premium widens more than Brent; time spreads backwardate sharply; freight and war-risk premia jump | Minutes-hours | Falsifier: transit data show normal traffic within 48h → premium fades 50%+ within a week |
| 2 | Saudi/UAE bypass loadings rise (Yanbu, Fujairah); SPR release talk; US shale cannot respond for months | Days-weeks | Watch AIS at Yanbu and DOE statements |
| 3 | Asia bears the brunt (84% of Hormuz crude): India, Japan, Korea, China currencies weaken; INR −0.5-1.5% with RBI leaning against; FII outflows from Nifty | 1-5 sessions | Falsifier: INR NDF stable at next 09:00 IST open |
| 4 | Indian equities: OMCs, aviation, paints, tyres ↓ 3-10%; ONGC/Oil India ↑ 3-8%; Nifty ↓ 1-3%; G-sec yields ↑ on inflation/CAD | 1-10 sessions | Under-recovery announcements and excise-duty cuts confirm the policy channel |
| 5 | If sustained > 2-4 weeks: fuel price hikes or excise cuts; LPG subsidy; RBI hawkish tilt; CPI +0.3-0.5pp with a 1-2 month lag; downgrade to India growth | Weeks-months | Falsifier: OPEC+ spare capacity redeploys via pipeline and Brent returns below pre-event within a month |
| 6 | Second-order: EV/two-wheeler EV demand narrative ↑ (Ola Electric, Ather, TVS, Bajaj Auto EV lines); CNG vehicles ↑ (Maruti); renewables sentiment ↑; airlines raise fares → demand ↓ | Weeks-months; weak link (narrative more than earnings) | Falsifier: EV registrations (VAHAN) show no acceleration within 2 months |

### 8b. OPEC+ surprise cut (e.g., −1 mb/d additional voluntary cut)

| Link | Effect | Horizon | Falsifier |
|---|---|---|---|
| 1 | Brent +3-6% at open; backwardation steepens; OSPs raised next month | Hours-days | Cut is to quotas already under-delivered → real barrels unchanged → gap faded within 5 sessions |
| 2 | US breakevens ↑, 10y ↑ 3-8bp, USD mixed, energy equities (XLE, XOP) ↑ 2-5%, airlines ↓ | 1-3 sessions | Demand data weak (PMIs, China imports) → price gives back gains as "cut confirms weak demand" |
| 3 | India: OMCs ↓, aviation ↓, upstream ↑; INR −0.2-0.5%; FII flows mildly negative | 1-5 sessions | Same as above |
| 4 | Sustained higher prices → US shale rigs ↑ within 2-4 months → production response 6-9 months → OPEC+ market-share dilemma | Months | Rig count fails to rise (capital discipline) → cut is more durable |

## 9. Other commodities in brief

| Commodity | Primary drivers | Key data | India linkage |
|---|---|---|---|
| Gold | Real yields (inverse), USD (inverse), central-bank purchases (~1,000 t/yr 2022-24; the dominant marginal buyer), ETF flows, geopolitical/fiscal hedging, Indian and Chinese physical demand; sanctions on reserves accelerated official buying | 10y TIPS yield, DXY, GLD/IAU holdings, World Gold Council quarterly, COMEX positioning, Shanghai premium, Indian import duty (cut to 6% in Jul 2024 (verify)) | Second-largest consumer; import bill ~$40-50 bn/yr (verify) → CAD and INR; jewellers (Titan, Kalyan), gold-loan NBFCs (Muthoot, Manappuram) benefit from higher prices; RBI is itself a large buyer |
| Silver | Gold beta (~1.5x) plus industrial demand (solar PV ~15-20% of demand, electronics), mine supply mostly by-product (inelastic) | COMEX/LBMA stocks, gold/silver ratio (60-90 range heuristic) | Large importer; industrial and jewellery demand |
| Copper | China (~50-55% of demand): property, grid, EVs; global grid/data-centre capex; supply shocks (Chile, Peru, Panama/Cobre Panama, DRC); inventories at LME/SHFE/COMEX; USD | China PMI, credit data, LME/SHFE stocks, Comex-LME arbitrage (tariff-driven 2025), Yangshan premium | Hindalco (Novelis), Vedanta, Hindustan Copper; power-equipment makers face input costs |
| Natural gas (Henry Hub) | Weather (HDD/CDD), storage vs 5-yr average, production (Appalachia, Permian associated gas), LNG feedgas (~15-17 bcf/d 2025-26 as new trains start (verify)), power burn, pipeline outages | EIA storage (Thu 10:30 ET), NOAA 6-10/8-14 day forecasts, LNG feedgas nominations | Indirect: US HH sets long-run LNG cost; India's imports price off JKM/Brent; GAIL, Petronet, CGDs |
| European/Asian gas (TTF/JKM) | Norway/Russia pipeline flows, LNG competition with Asia, storage, weather, Qatar/Hormuz risk (~20% of LNG) | EU storage (AGSI), JKM assessments | Spot LNG > $12-15/MMBtu makes Indian gas-fired power and some industrial demand uneconomic |

## 10. Seasonality (use with caution)

- Crude/products: US driving season lifts gasoline cracks Mar-Jul; refinery maintenance (Mar-Apr, Sep-Oct) lowers crude demand and raises product tightness; hurricane season (Aug-Oct) is a Gulf Coast supply/refining risk; year-end inventory destocking in Q4.
- Natural gas: injection season Apr-Oct, withdrawal Nov-Mar; the Mar/Apr calendar spread ("widowmaker") and Jan-Feb cold snaps are where blow-ups happen.
- Gold: Indian wedding/festival demand (Sep-Nov, Jan-Feb) and Chinese New Year support physical premiums; effect on the global price is small relative to real-yield moves.
- Caveat: seasonal averages hide huge dispersion; in the last decade macro/geopolitical shocks have dominated seasonality in most years. Treat seasonality as a tie-breaker (prior of ~55/45), never as a driver, and never as a reason to fade a physical-market signal (curve, inventories, freight).

## 11. Reading a WPSR print in five steps

1. Headline commercial crude change vs consensus and vs API; note the adjustment factor and whether exports/imports explain the surprise (an export-driven draw is bullish for WTI spreads, an import-driven build is noise).
2. Cushing change and level vs operational floor/ceiling; a Cushing draw with a total build tightens the WTI prompt spread anyway.
3. Products: gasoline and distillate changes vs seasonal norms; implied demand (product supplied) 4-week average vs last year; refinery utilisation (maintenance season?).
4. Production and the weekly SPR change; SPR releases flatter commercial figures.
5. Combine: total petroleum stocks (crude + products, ex-SPR) vs 5-year average is the single best summary; write the inference as `INFERRED` with the components as `EXTRACTED` claims.

## 12. Crude regimes (which driver dominates)

| Regime | Signature | Dominant driver | What moves price |
|---|---|---|---|
| Supply-managed (OPEC+ defending price) | Backwardated curve, quota discipline, Saudi OSP hikes | OPEC+ communications | Meeting outcomes, compliance data, Saudi comments |
| Market-share (OPEC+ unwinding cuts) | Flattening curve, rising OPEC output, inventory builds | Non-OPEC supply vs demand growth | US production data, demand revisions, China imports |
| Geopolitical premium | Flat price up with backwardation and freight up but inventories unchanged | Risk pricing | Headlines, transit data, insurance; premium decays without physical loss |
| Demand shock (recession/pandemic) | Contango deepens, cracks collapse, floating storage rises | Macro | PMIs, mobility, refinery run cuts |
| Sanctions/enforcement | Sour differentials widen, shadow-fleet disruptions, Urals discount widens | Enforcement actions | OFAC/EU designations, Indian/Chinese import data |

## How an agent uses this

- Start every crude assessment with the curve (M1−M2, Brent−WTI, Dubai EFS) and the latest inventory print vs 5-year average; only then read headlines. If the curve disagrees with the headline narrative, trust the curve and flag the divergence.
- Classify oil moves as supply-driven or demand-driven (Section 4 of 04) before mapping to India: supply spikes are stagflationary for India; demand-driven rises are tolerable.
- For any geopolitical event, run the Section 8a template link by link with explicit falsifiers; do not skip from "Hormuz headline" to "buy ONGC" without stating links 2-4 and their horizons.
- Treat AIS/shadow-fleet observations as INFERRED evidence until corroborated by a second tracker or official loading data; never assert vessel counts as fact from a single social post.
- Translate every $/bbl change into India numbers (import bill, CAD, CPI, INR) with the heuristics in Section 7 and state that they are heuristics.
- Re-verify all (verify) items — dependence %, import volumes, supplier shares, SPR/Cushing levels, chokepoint volumes other than Hormuz — from PPAC/EIA/IEA before using them numerically.

Last reviewed: 2026-09-05

## Sources

- EIA Today in Energy — "Amid regional conflict, the Strait of Hormuz remains critical oil chokepoint" (16 Jun 2025): https://www.eia.gov/todayinenergy/detail.php?id=65504
- EIA World Oil Transit Chokepoints: https://www.eia.gov/international/analysis/special-topics/World_Oil_Transit_Chokepoints
- EIA Weekly Petroleum Status Report: https://www.eia.gov/petroleum/supply/weekly/
- EIA Short-Term Energy Outlook: https://www.eia.gov/outlooks/steo/
- IEA Oil Market Report: https://www.iea.org/topics/oil-market-report
- OPEC Monthly Oil Market Report and press releases: https://www.opec.org/opec_web/en/publications/338.htm
- US DOE Strategic Petroleum Reserve inventory: https://www.energy.gov/ceser/strategic-petroleum-reserve
- Baker Hughes rig count: https://rigcount.bakerhughes.com/
- PPAC (Petroleum Planning & Analysis Cell, India) — import/export and consumption data: https://ppac.gov.in/
- Ministry of Petroleum & Natural Gas (India): https://mopng.gov.in/
- ICE Brent futures specs: https://www.ice.com/products/219/Brent-Crude-Futures
- CME WTI futures specs: https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude.contractSpecs.html
- World Gold Council — Gold Demand Trends: https://www.gold.org/goldhub/research/gold-demand-trends
- LME market data (copper stocks): https://www.lme.com/en/market-data
- EIA Weekly Natural Gas Storage Report: https://ir.eia.gov/ngs/ngs.html
- Lloyd's Joint War Committee listed areas: https://www.lmalloyds.com/LMA/Underwriting/Marine/Joint_War_Committee/
