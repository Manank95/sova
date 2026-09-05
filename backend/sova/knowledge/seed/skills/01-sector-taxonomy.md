# 01 — Sector Taxonomy and Cross-Asset Sensitivities

**Purpose:** Give agents a shared map from "thing that happened" to "which sectors, ETFs and Indian names are exposed, in which direction". Covers the 11 GICS sectors with drivers, cyclicality and beta, US ETF proxies and Indian equivalents, and a who-benefits/who-suffers matrix for six canonical shocks. Betas and sensitivities are heuristics for hypothesis generation, not measured facts about the current tape.

## 1. GICS sectors — drivers, character, proxies

Beta figures are rough 3-5 year ranges versus the S&P 500 (or Nifty 50 for Indian indices) and drift with regime; treat ±0.2 as noise. "Cyclical" = earnings track GDP; "Defensive" = earnings insensitive to GDP; "Rate-sensitive" = valuation dominated by discount rate or funding costs.

| GICS sector | Notable sub-industries | Primary drivers | Character / beta | US ETF proxies | India equivalents (index; key names) |
|---|---|---|---|---|---|
| Energy | Integrated oil & gas, E&P, refining & marketing, oilfield services, midstream/pipelines, coal | Crude and natgas prices, OPEC+ policy, refining cracks, capex discipline, USD (inverse) | Cyclical, commodity-driven; beta ~0.8-1.1 but high idiosyncratic vol; low correlation to tech | XLE, XOP (E&P equal-weight, higher beta), OIH (services), AMLP (midstream) | Nifty Energy, Nifty Oil & Gas; Reliance, ONGC, Oil India, IOC, BPCL, HPCL, GAIL, Petronet LNG, Coal India, Adani Total Gas |
| Materials | Chemicals, metals & mining, steel, construction materials (cement), paper, gold miners | China demand, global PMIs, USD (inverse), energy input costs, infrastructure capex | Cyclical; beta ~1.0-1.2; gold miners behave as levered gold | XLB, XME (metals & mining), GDX/GDXJ (gold miners), SLX (steel), LIT (lithium) | Nifty Metal, Nifty Commodities; Tata Steel, JSW Steel, Hindalco, Vedanta, NMDC, Hindustan Zinc; cement: UltraTech, Ambuja, Shree; chemicals: Pidilite, SRF, PI Industries, Deepak Nitrite; paints: Asian Paints, Berger |
| Industrials | Capital goods, aerospace & defence, airlines, rail/logistics, construction & engineering, electrical equipment, staffing | Capex cycles, PMIs, government infrastructure/defence budgets, freight volumes, fuel costs (airlines) | Cyclical; beta ~1.0-1.1 | XLI, ITA (defence), IYT (transports), PAVE (infrastructure), JETS (airlines) | Nifty Infrastructure, Nifty India Defence, Nifty Capital Markets (adjacent); L&T, Siemens India, ABB India, BHEL, HAL, BEL, Bharat Dynamics, Cummins India, Adani Ports, Container Corp, InterGlobe Aviation (IndiGo) |
| Consumer Discretionary | Autos & parts, retail, e-commerce, hotels/restaurants/leisure, apparel, consumer durables, homebuilders | Real incomes, employment, consumer credit, rates (autos/housing), fuel prices, sentiment | Cyclical; beta ~1.1-1.3 (US index is dominated by AMZN/TSLA — check concentration) | XLY, XRT (retail equal-weight), XHB/ITB (homebuilders), CARZ | Nifty Auto, Nifty Consumer Durables, Nifty India Consumption; Maruti, M&M, Tata Motors, Bajaj Auto, Eicher, Hero; Titan, Trent, Avenue Supermarts (DMart), Zomato/Eternal, Indian Hotels, Havells, Voltas |
| Consumer Staples | Food & beverage, household/personal products, tobacco, food retail | Volume growth, input costs (agri, packaging, crude derivatives), pricing power, rural demand (India: monsoon) | Defensive; beta ~0.5-0.7; long-duration valuations in India (40-70x P/E) | XLP, VDC, KXI (global) | Nifty FMCG; HUL, ITC, Nestle India, Britannia, Dabur, Marico, Godrej Consumer, Tata Consumer, Colgate India, Varun Beverages |
| Health Care | Pharma, biotech, medical devices, health insurers/managed care, hospitals, life-sciences tools | Product pipelines/approvals, drug pricing policy, demographics, USD (Indian exporters), US FDA inspections (India) | Defensive; beta ~0.6-0.8; biotech is high-beta idiosyncratic | XLV, IBB/XBI (biotech), IHI (devices) | Nifty Pharma, Nifty Healthcare; Sun Pharma, Dr Reddy's, Cipla, Divi's, Lupin, Aurobindo, Torrent; hospitals: Apollo, Max Healthcare, Fortis; diagnostics: Dr Lal, Metropolis |
| Financials | Banks, diversified financials (brokers, exchanges, asset managers), insurance, consumer finance, fintech | Yield-curve slope (NIM), credit growth, credit costs/NPAs, capital-markets activity, regulation | Cyclical / rate-sensitive; beta ~1.0-1.2; banks gain from steeper curves, lose from credit stress | XLF, KBE/KRE (banks/regionals), IAI (brokers), KIE (insurance) | Nifty Bank, Nifty Financial Services, Nifty PSU Bank, Nifty Private Bank; HDFC Bank, ICICI, SBI, Axis, Kotak, IndusInd, BoB, PNB; NBFCs: Bajaj Finance, Shriram, Cholamandalam; insurers: HDFC Life, SBI Life, ICICI Lombard; capital markets: BSE, MCX, CDSL, Angel One, HDFC AMC |
| Information Technology | Semiconductors & equipment, software, IT services, hardware | AI/data-centre capex, enterprise IT budgets, rates (long-duration growth), USD (Indian IT exporters), export controls | Growth-cyclical; beta ~1.1-1.3; semis ~1.4-1.7 and deeply cyclical (inventory) | XLK, VGT; semis: SMH (VanEck, 25-26 names, TSM-heavy), SOXX (iShares, NYSE Semiconductor Index, 30 names); software IGV; SOXL/SOXS (3x/-3x on same index as SOXX) | Nifty IT; TCS, Infosys, HCLTech, Wipro, Tech Mahindra, LTIMindtree, Persistent, Coforge, Mphasis; no meaningful listed Indian semis (Tata Elxsi, Dixon as electronics-manufacturing proxies) |
| Communication Services | Telecom, media & entertainment, interactive media (GOOGL/META), gaming | Ad spend (cyclical), subscriber growth, spectrum/regulation, content costs | Mixed: telecom defensive, interactive media growth; index beta ~1.0 | XLC, VOX | Nifty Media (small, volatile); Bharti Airtel, Vodafone Idea, Indus Towers, Zee, Sun TV, PVR Inox, Nazara; Jio via Reliance |
| Utilities | Electric, gas, water, renewables/IPPs | Rates (bond proxies), regulated returns, power demand (data centres), fuel costs, policy | Defensive / rate-sensitive; beta ~0.4-0.7 | XLU, VPU, ICLN (clean energy, high beta) | Nifty Energy (mixed); NTPC, Power Grid, Tata Power, Adani Power, Adani Green, JSW Energy, NHPC, SJVN, Torrent Power, CESC |
| Real Estate | REITs (office, retail, industrial, data centre, residential), developers | Rates (funding and cap rates), occupancy/rents, housing cycle; India: launches, collections, RERA, home-loan rates | Rate-sensitive; beta ~0.9-1.1; Indian developers are high-beta cyclicals | XLRE, VNQ, IYR | Nifty Realty; DLF, Godrej Properties, Macrotech (Lodha), Oberoi, Prestige, Phoenix Mills, Brigade; REITs: Embassy, Mindspace, Brookfield India, Nexus Select |

Coverage notes:
- The S&P 500 is ~30%+ Information Technology and ~40%+ "tech-like" if you add AMZN, GOOGL, META, TSLA; sector-neutral analysis must account for this concentration.
- Nifty 50 is ~30-35% financials; Indian sector indices are narrow (Nifty Media, Nifty Realty have 10 constituents) and can gap on single names.
- SMH vs SOXX: SMH is more concentrated in NVDA/TSM/AVGO; SOXX caps single-name weights and is the reference for SOXL/SOXS. Divergences of 1-2% on a day are normal.

## 2. Cycle positioning (heuristic, not a timing tool)

| Phase | Typical leaders | Typical laggards | Rate/curve backdrop |
|---|---|---|---|
| Early cycle (post-recession) | Consumer discretionary, financials, small caps, industrials, real estate | Utilities, staples, health care | Steep curve, policy easing, credit spreads tightening |
| Mid cycle | Tech, industrials, communication services | Materials, utilities | Flat-ish, moderate growth |
| Late cycle | Energy, materials, health care, staples begin | Consumer discretionary, tech (multiple compression) | Flattening/inverting, tightening, commodities firm |
| Recession | Utilities, staples, health care, quality/low-vol; long bonds and gold | Energy, financials, industrials, small caps, cyclicals, high-yield credit | Bull steepening as cuts arrive; USD initially bid |

Failure modes: 2020-2024 broke the classic sequence (tech led out of a recession under zero rates; energy led during a tightening cycle with a war shock). Use the table to generate hypotheses, then check the actual relative-strength tape.

## 3. Cross-asset shock matrix — who benefits / who suffers

Direction shown is the first-order expected effect; magnitude and persistence depend on why the shock happened (demand-driven vs supply-driven) and what was priced in. Each cell is a hypothesis to test against price action within 1-3 sessions.

### 3a. Oil +20% (supply-driven, e.g., Middle-East disruption)

| Benefits | Suffers | Mixed / conditional |
|---|---|---|
| E&P and integrateds (XOP, XLE; ONGC, Oil India), oilfield services (OIH), midstream volumes, Gulf and US shale exporters, tanker owners (freight spikes), Canadian and Norwegian equities/currencies (CAD, NOK), Reliance if cracks widen, coal as substitute (Coal India) | Airlines (JETS; IndiGo), autos and discretionary, chemicals and paints (Asian Paints, Pidilite, SRF — crude-derivative inputs), tyres, cement (fuel), FMCG margins, Indian OMCs if retail prices frozen (IOC/BPCL/HPCL under-recoveries), oil importers' currencies (INR, JPY, KRW, TRY), EM equities broadly, long-duration equities as inflation expectations and yields rise | US equities overall slightly negative; Indian equities negative via INR/CAD/inflation → RBI hawkish; gold ambiguous (inflation hedge vs stronger USD/higher yields); BTC typically trades as risk asset → down; 10y: breakevens up, real yields mixed |

### 3b. USD +5% (DXY, broad dollar strength)

| Benefits | Suffers | Mixed / conditional |
|---|---|---|
| US domestic small caps relative to multinationals, US importers/retailers (input costs), Indian IT services and pharma exporters (revenue in USD, cost in INR: TCS, Infosys, Sun Pharma), Japanese and European exporters via weaker home currency | US multinationals with large foreign revenue (tech, staples, industrials — FX translation), commodities priced in USD (oil, gold, copper), EM equities and EM FX (INR, IDR, ZAR, BRL), EM dollar-debt issuers, gold (usually), crypto (liquidity tightening proxy) | Reason matters: USD up on US growth outperformance is benign for US equities; USD up on risk-off is hostile to all risk assets. India: Nifty IT up, Nifty Bank/Realty down, RBI sells USD to smooth INR |

### 3c. US 10y yield +100bp (bear steepening / higher-for-longer)

| Benefits | Suffers | Mixed / conditional |
|---|---|---|
| Banks with asset-sensitive books and steeper curves (KRE/XLF initially; Indian banks less so — Indian rates are RBI-driven), insurers, brokers (higher NII on cash), short-duration/value factor, USD | Long-duration equities: unprofitable tech, small caps (IWM/TNA), REITs (XLRE), utilities (XLU), homebuilders (XHB), gold (real-yield driven), EM equities and EM FX via outflows (INR weaker, FII selling of Nifty), Indian NBFCs (funding cost), Indian real estate (home-loan rates) | Broad equities: multiple compression of ~5-10% per 100bp is a common rule of thumb but is offset if the move is growth-driven; crypto negative (liquidity); if yields rise on stronger growth, cyclicals hold; if on term-premium/fiscal fears, everything sells |

### 3d. INR −5% vs USD (depreciation)

| Benefits | Suffers | Mixed / conditional |
|---|---|---|
| Nifty IT (TCS, Infosys, HCLTech: each 1% INR fall ≈ 25-40bp EBIT margin tailwind — heuristic), pharma exporters, textiles/apparel exporters, chemical exporters, auto-component exporters (Bharat Forge), gems and jewellery exporters, Indian companies with USD-linked realisations (ONGC, Vedanta, Hindalco), remittance-receiving households | Oil importers/OMCs, airlines (IndiGo: USD leases and fuel), companies with unhedged USD debt (some infra, telecom — Vodafone Idea), importers of electronics/components (Dixon), consumer durables (imported inputs), FMCG (palm oil, crude derivatives), fertiliser importers, government fiscal (subsidies); FIIs suffer translation losses → often more selling (reflexive) | RBI intervention (sells USD) tightens INR liquidity → short rates up → banks/NBFCs mildly negative; gold in INR rises (positive for Titan sales sentiment ambiguous); Nifty overall usually negative because the driver is typically outflows |

### 3e. Semis demand shock (negative: e.g., AI capex pause, export-control tightening, inventory correction)

| Benefits | Suffers | Mixed / conditional |
|---|---|---|
| SOXS (short-dated only), defensive sectors by rotation (XLP, XLV, XLU), long bonds if growth fears | SOXX/SMH/SOXL, NVDA/AVGO/AMD/MU, equipment (ASML, AMAT, LRCX, KLAC), TSMC and Taiwan (EWT, TWD), Korea (Samsung, SK Hynix; EWY, KRW), Japan equipment (Tokyo Electron), Nasdaq-100 broadly (QQQ), memory-heavy names, data-centre power/utilities trade (VST, CEG), Indian electronics assemblers weakly (Dixon, Kaynes), Indian IT only via sentiment | Hyperscalers (MSFT, GOOGL, AMZN, META) mixed: lower capex is FCF-positive but read as AI-demand negative; Indian market largely insulated fundamentally, but high-beta correlation to Nasdaq on the day |

### 3f. Recession (US-led, demand destruction)

| Benefits | Suffers | Mixed / conditional |
|---|---|---|
| Long-duration Treasuries (TLT), utilities, staples, health care, low-vol/quality factor, gold (after initial liquidation), USD and JPY/CHF (initially), Indian defensives: FMCG, pharma, IT only if INR falls faster than demand | Energy (demand-driven oil fall: XLE, ONGC), materials/metals (copper, Tata Steel, Hindalco), industrials, consumer discretionary, financials (credit costs), small caps (IWM/TNA), high-yield credit, EM broadly (FII outflows from India), crypto (liquidity), Indian metals/autos/real estate | Fed cuts → bull steepening → eventually helps rate-sensitives; INR: outflows weaken it but lower oil supports it — net usually weaker; Indian banks: NPA cycle lags by 2-4 quarters |

## 4. Quick sensitivity ranking (which sector reacts to which macro variable most)

| Variable | Most sensitive (positive) | Most sensitive (negative) |
|---|---|---|
| Crude price | XLE, XOP, ONGC/Oil India | JETS/IndiGo, Asian Paints, OMCs (if frozen pricing), chemicals |
| US 10y real yield | KRE/XLF, USD | Gold/GDX, XLRE, XLU, TNA/IWM, unprofitable tech |
| DXY | Nifty IT, US small caps (relative) | Gold, EM (EEM, INDA), commodities |
| Copper / China PMI | XME, Hindalco, Vedanta, AUD | — |
| Credit spreads widening | TLT, USD | KRE, XLF, HYG, small caps, Indian NBFCs |
| AI capex sentiment | SOXX/SMH, VST/CEG, TSM | SOXS |
| Monsoon (India) | FMCG rural (HUL, Dabur), two-wheelers (Hero, Bajaj), tractors (M&M, Escorts), agrochem (PI, UPL) | Food-CPI-sensitive rate expectations → banks negative if RBI turns hawkish |
| Government capex (India) | L&T, BHEL, Siemens, cement, PSU banks, railways (RVNL, IRCON) | — |

## 5. Sector indicators — what to watch per sector

| Sector | Leading / coincident indicators | Cadence | Company-level tells |
|---|---|---|---|
| Energy | Brent/WTI curve, cracks, EIA WPSR, rig count, OPEC+ statements | Weekly / monthly | Capex guidance, hedge books, buyback pace; India: GRM, marketing margin, under-recovery commentary |
| Materials | China PMI, LME/SHFE inventories, iron ore and coking coal, cement dispatches (India monthly), chemical spreads | Monthly | Realisation per tonne, volume growth, energy cost per tonne |
| Industrials | ISM/PMI new orders, durable goods orders, defence budgets, railway/road award data (India), order inflow | Monthly / quarterly | Order book/bill ratio, execution, working capital days |
| Consumer Discretionary | Retail sales control group, auto SAAR (US) and monthly wholesale dispatches (India, 1st of month), consumer confidence, credit-card data, fuel prices | Monthly | Same-store sales, inventory days, discounting commentary |
| Consumer Staples | CPI food and input indices (palm oil, wheat, packaging), rural wage growth, monsoon | Monthly | Volume vs price growth split, gross margin, rural/urban commentary |
| Health Care | FDA approvals/inspections (US FDA 483s for Indian plants), drug-pricing policy, Medicare rates; India: US generics price erosion | Event-driven | Pipeline milestones, ANDA approvals, plant observations |
| Financials | Yield-curve slope, credit growth (RBI fortnightly), deposit rates, delinquencies, NIM guidance, credit-card charge-offs | Fortnightly / quarterly | GNPA/slippages, CASA, loan mix, provisioning, capital ratios |
| Information Technology | Hyperscaler capex guidance, semiconductor billings (SIA/WSTS), memory spot prices (DRAMeXchange), TSMC monthly sales (~10th), enterprise IT budget surveys; India IT: deal TCV, USD revenue guidance, attrition | Monthly / quarterly | Book-to-bill, inventory days (semis), net revenue retention (software), deal wins (IT services) |
| Communication Services | Ad-spend surveys, subscriber adds, ARPU, spectrum auctions (India: tariff hikes) | Quarterly | ARPU, churn, content cost ratios |
| Utilities | Power demand (India: daily peak demand, coal stocks at plants), gas prices, rate-case outcomes, data-centre interconnection queues | Daily / monthly | Regulated ROE, PLF, receivables from discoms (India) |
| Real Estate | Home-loan rates, housing starts/permits (US), registrations and launches (India: Knight Frank/PropEquity monthly), office vacancy, REIT cap rates | Monthly | Pre-sales, collections, net debt, inventory months |

## 6. Relative-value templates (hypothesis generators)

| Pair / spread | Expresses | When it tends to work | Failure mode |
|---|---|---|---|
| XLE vs XLU | Inflation/commodity vs duration | Supply-driven oil rises, rising yields | Demand-driven oil fall with falling yields helps both legs unevenly |
| SOXX vs QQQ | Semis cycle vs broad growth | Export-control or inventory shocks | Mega-cap concentration in QQQ dominates |
| IWM vs SPY (or TNA/TZA intraday) | Rates and domestic growth sensitivity | Front-end rate moves, regional-bank stress | Idiosyncratic mega-cap earnings move SPY alone |
| XLF vs XLRE | Steepener vs rate-sensitive | Bear steepening | Credit stress hits both |
| Nifty IT vs Nifty Bank | INR/US-growth vs domestic rates/flows | USD strength, FII outflows, hawkish RBI | US recession fear hits IT harder than banks |
| Nifty Oil & Gas vs Nifty 50 | OMC under-recovery / upstream mix | Supply-driven crude spikes with frozen pump prices | Upstream gain offsets OMC loss; policy relief announced |
| Nifty FMCG vs Nifty Auto | Defensive rural vs cyclical discretionary | Monsoon failure, rate hikes | Both driven by the same rural demand shock in opposite directions only if pricing power differs |
| GDX vs GLD | Operating leverage to gold, cost inflation | Falling energy costs with rising gold | Miner-specific issues; equity beta in risk-off |
| EWT/EWY vs SOXX | Country concentration vs global semis | Geopolitical Taiwan/Korea risk | FX moves dominate |

## How an agent uses this

- When an event arrives, first classify the shock type (supply vs demand; growth vs inflation; USD reason), then read the matching matrix row; list 3-5 exposed instruments on each side with the mechanism written out, not just the ticker.
- Prefer the ETF proxy for sector-level claims and a specific name only when the mechanism is company-specific (e.g., IndiGo for jet fuel, Asian Paints for crude derivatives, TCS for INR).
- Always give the India-side translation: USD/INR channel, FII flow channel, RBI reaction channel, and the direct fundamental channel; state which dominates over the chain's horizon.
- Treat betas and cycle tables as priors; if relative strength over the last 5-20 sessions contradicts the prior, report the contradiction rather than the prior.
- Check concentration before citing an index/ETF: SOXX vs SMH weights, XLY's AMZN/TSLA share, Nifty 50's financials share; a single-name move can masquerade as a sector signal.
- Never output "sector X benefits" without a falsifier (what price behaviour within N sessions would show the mechanism is not operating).

Last reviewed: 2026-09-05

## Sources

- MSCI/S&P GICS structure: https://www.msci.com/our-solutions/indexes/gics
- Select Sector SPDR ETFs (XLE, XLF, XLK, XLV, XLU, XLI, XLB, XLP, XLY, XLRE, XLC): https://www.ssga.com/us/en/intermediary/etfs/fund-finder?tab=overview&asset_class=equity&strategy=sector
- iShares Semiconductor ETF (SOXX; NYSE Semiconductor Index): https://www.ishares.com/us/products/239705/ishares-phlx-semiconductor-etf
- VanEck Semiconductor ETF (SMH): https://www.vaneck.com/us/en/investments/semiconductor-etf-smh/
- Direxion SOXL/SOXS (3x NYSE Semiconductor Index) and TNA/TZA (3x Russell 2000): https://www.direxion.com/
- NSE Indices (sectoral/thematic index methodology and constituents): https://www.niftyindices.com/indices/equity/sectoral-indices
- NSE Indices factsheets: https://www.niftyindices.com/reports/index-factsheet
- Fidelity sector business-cycle framework (reference for Section 2): https://institutional.fidelity.com/app/item/RD_13569_40890.html
