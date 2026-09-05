# 08 — India Markets

**Purpose:** Operational knowledge of the Indian equity market for Sova agents: exchange and index structure, where flow data lives, the disclosure regime that makes India unusually observable (SEBI LODR, PIT, SAST, bulk/block deals), promoter behaviour as the dominant small/mid-cap signal, IPO/SME risks, the red-flag and quality-signal checklists for stock screening, and the macro linkages (crude, INR, rates, monsoon, government capex) that drive the index. Complements 03 (constraints), 05 (crude), 06 (INR).

## 1. Structure

| Element | Facts | Notes |
|---|---|---|
| Exchanges | NSE (dominant: ~90%+ of cash volume and nearly all index-derivatives volume) and BSE (Sensex; growing derivatives share since 2023) (verify shares) | Same stocks trade on both; arbitrage keeps prices aligned; NSE symbols (e.g., RELIANCE) map to Yahoo `RELIANCE.NS`, BSE `.BO` |
| Regulator | SEBI (markets), RBI (banks, FX, NBFCs), IRDAI (insurers), MCA (company law) | SEBI circulars are the primary source for every rule in this file |
| Clearing / depositories | NSE Clearing, ICCL; NSDL and CDSL hold demat securities | Depositories publish FPI data |
| Settlement | T+1 (default); optional T+0 for select scrips (see 02) | |
| Market segments | Cash (EQ series; BE = trade-for-trade; SM/ST = SME), F&O, currency derivatives, commodity derivatives (also MCX/NCDEX), debt | Series letters flag surveillance status |
| Participants | FPIs/FIIs (~17-20% of NSE-listed market cap, verify), DIIs (mutual funds via SIPs ~₹25,000+ crore/month (verify), insurers, LIC), promoters (~50% aggregate holding, verify), retail (record demat accounts, ~19-20 crore (verify)) | Since 2022 DII inflows have repeatedly absorbed FII selling — the single biggest structural change in Indian flows |
| Trading costs | STT, exchange fees, stamp duty, GST, SEBI fee; delivery round trip ~0.25-0.30% | Higher than US; relevant for turnover-heavy strategies |

## 2. Indices

| Index | Coverage | Use |
|---|---|---|
| Nifty 50 | 50 large caps, free-float market cap weighted; rebalanced semi-annually (effective end-March and end-September, announced ~4 weeks earlier) (verify cadence) | Benchmark; India VIX is derived from its options |
| Nifty Next 50 | Ranks 51-100 | Large-cap candidates; higher beta |
| Nifty Midcap 150 / Nifty Smallcap 250 | Ranks 101-250 / 251-500 by full market cap | Mid/small-cap cycles; DII SIP flows disproportionately hit these |
| Nifty 500 / Nifty Total Market | Broad | Breadth |
| Nifty Bank | 12 large banks; the most traded index derivative after Nifty 50 (monthly expiry only since Nov 2024) | Rate and credit-cycle proxy |
| Nifty Financial Services, Nifty Midcap Select | Derivative indices | Monthly expiries only |
| Sensex 30 / BSE 500 | BSE benchmarks | Sensex weekly options on BSE |
| Sector indices | Nifty IT, Auto, Pharma, FMCG, Metal, Realty, Energy, Oil & Gas, PSU Bank, Private Bank, Media, Infra, Consumer Durables, Healthcare, India Defence | See 01 for constituents/drivers |
| India VIX | 30-day implied vol of Nifty options | 10-14 calm; > 20 stressed; > 30 crisis (2020 peak ~86) |

Index-inclusion effects: Nifty/MSCI/FTSE inclusions bring passive buying on the effective date's closing session; announcements are pre-scheduled and largely anticipated by active funds.

## 3. Flow data — where to get it

| Data | Source | Timing | Notes |
|---|---|---|---|
| FII/FPI and DII provisional cash-market activity (buy, sell, net ₹ crore) | NSE: https://www.nseindia.com/reports/fii-dii | Daily, ~18:00 IST | Provisional; includes both exchanges; the number quoted in evening news |
| FPI investment (equity/debt/hybrid; daily, fortnightly, monthly; sector-wise AUC) | NSDL FPI Monitor: https://www.fpi.nsdl.co.in/ (verify reachability; site is frequently slow) | Daily (T+1 morning), fortnightly | Definitive FPI numbers; differs from provisional |
| FPI fortnightly | CDSL: https://www.cdslindia.com/Publications/FPIFortnightly.aspx (verify) | Fortnightly | |
| FPI derivatives positions (index futures/options net) | NSE F&O participant-wise OI report (daily) | Daily after close | FII net index-futures long/short is the most-watched positioning metric |
| Mutual fund flows (SIP, category-wise) | AMFI monthly data: https://www.amfiindia.com/research-information/amfi-monthly | ~10th of month | SIP inflows = structural DII bid |
| Bulk and block deals | NSE/BSE daily reports (https://www.nseindia.com/report-detail/display-bulk-and-block-deals) | Same day after close | Names, quantity, price, buyer/seller |
| Shareholding pattern | Exchange filings quarterly (within 21 days of quarter end) | Quarterly | Promoter %, pledge %, FII/DII/MF/retail split |
| Insider trades (PIT Reg 7) | NSE/BSE "Insider Trading" disclosure pages | Within 2 trading days of trade | Promoter/KMP buying and selling |
| Promoter pledge (SAST Reg 31) | Exchange disclosures | Within 7 working days of creation/invocation/release | Also quarterly in shareholding pattern |
| Corporate announcements | BSE corporate announcements feed; NSE corporate filings | Continuous | Board meetings, results, orders, ratings |

## 4. Results seasons and disclosure rules (SEBI LODR)

| Rule | Requirement | Signal value |
|---|---|---|
| Quarterly results (Reg 33) | Within 45 days of quarter end; audited annual results within 60 days of FY end (31 Mar) → seasons: mid-Jul to 14 Aug; mid-Oct to 14 Nov; mid-Jan to 14 Feb; mid-Apr to 30 May | Companies reporting in the last days of the window are, on average, weaker (heuristic); large caps report early |
| Board-meeting intimation (Reg 29) | Advance notice to exchanges of board meetings considering results, buybacks, fund raising, dividends — at least 2 working days (verify; historically 5 days for results) | The date is public; the result can drop any time that day, often mid-session |
| Material events (Reg 30) | Disclosure within 24 hours of the event; 12 hours if emanating from within the company; 30 minutes after a board meeting for decisions taken there (2023 amendments; verify tiers); quantitative materiality thresholds (2% of turnover / 2% of net worth / 5% of 3-yr average PAT) | Late or vague Reg 30 filings are themselves a governance signal |
| Shareholding pattern (Reg 31) | Quarterly within 21 days | Promoter and pledge trends |
| Related-party transactions (Reg 23) | Audit-committee approval; shareholder approval for material RPTs (> ₹1,000 crore or 10% of consolidated turnover, whichever lower) | RPT growth outpacing revenue is a red flag |
| Auditor resignation (SEBI circular Oct 2019) | Auditor must complete the limited review/audit of the current quarter before resigning; detailed reasons disclosed | Mid-tenure auditor exit = highest-severity red flag |
| Trading-window closure (PIT) | Closed from quarter end until 48 hours after results | Insider trades cannot occur in this window; trades just before closure are informative |
| Rumour verification (Reg 30(11)) | Top-100/250 companies must confirm/deny material market rumours reported in mainstream media within 24 hours | Denials/confirmations are tradable, timestamped facts |

## 5. Promoter holding and pledging

- Promoters (controlling shareholders) hold ~50% of Indian market cap in aggregate and 60-75% of many mid/small caps. Their disclosed actions are the highest-signal information in this market.
- **Pledging**: promoters borrow against shares; lenders hold the pledge and can **invoke** (sell) if collateral value falls below covenant. Pledge > 20-25% of promoter holding is a warning; > 50% is a leveraged equity position on the company by its own controller — a falling price triggers invocations, which push the price down further (reflexive). Disclosures: SAST Reg 31 within 7 working days; quarterly shareholding pattern shows the level.
- **Promoter selling**: OFS (offer for sale) via exchange window, block deals, or open-market sales; SEBI requires disclosure; repeated selling "for personal reasons" or "to fund other ventures" precedes underperformance more often than not (heuristic). Exception: selling to meet the 25% minimum public shareholding norm is mechanical.
- **Promoter buying** (creeping acquisition up to 5%/yr under SAST; open-market purchases; preferential allotment to promoters at market-linked price) is the strongest positive insider signal, especially in a falling market. Warrants issued to promoters at a low price with 25% upfront are weaker (optionality without commitment).
- **Promoter group changes**: reclassification of promoters to public, inter-se transfers, family disputes (disclosed via Reg 30 or court filings) are governance events.

## 6. Bulk/block deals, insider disclosures

- **Bulk deal**: total quantity bought/sold by a single client in a scrip in a day > 0.5% of listed shares → broker reports to the exchange the same day; disseminated by evening with counterparty names. Reveals FII/DII/promoter/HNI activity by name.
- **Block deal**: negotiated trade executed in the exchange block window (08:45-09:00 IST with reference = previous close; 14:05-14:20 IST with reference = VWAP of 13:45-14:00), minimum ₹10 crore, price within ±1% of reference; disclosed same day. Large PE/promoter exits are done here, often at a 5-10% discount announced the previous evening via a "term sheet" leak — expect a gap down and then a decision point: clean exit (positive) vs distress (negative).
- **Insider trading (SEBI PIT Regulations 2015)**: promoters, directors, KMPs and designated persons must disclose trades aggregating ≥ ₹10 lakh in a calendar quarter within 2 trading days to the company, which passes them to the exchange within 2 trading days; trading only when the window is open and without UPSI; a "trading plan" allows pre-scheduled trades. System-driven disclosures automate promoter/director trade reporting. Read Form C filings for who bought/sold, quantity, price, mode (market/off-market/gift/pledge).

## 7. IPO and SME segment risks

- **Mainboard IPOs** (SEBI ICDR): price band, anchor book (lock-in 50% for 30 days, 50% for 90 days), QIB/NII/retail quotas; promoter lock-in 18 months on minimum promoter contribution and 6 months on the rest (verify post-2021 amendments); listing on T+3 since Dec 2023 (verify). Signals: OFS-heavy issues (promoters/PE selling) vs fresh issue (growth capital); valuation vs listed peers; grey-market premium (GMP) is unofficial and manipulable; subscription multiples reflect leverage-funded HNI bids more than demand.
- **Post-listing pattern**: anchor lock-in expiry (30 and 90 days) and promoter lock-in expiry (6 months) are supply events; many 2021-24 listings fell below issue price after the 6-month unlock.
- **SME platforms (NSE Emerge, BSE SME)**: minimum lot values of lakhs, tiny floats, mandatory market makers, migration to mainboard after 2-3 years. Historically rife with price-volume manipulation, circular trading and promoter-driven pumps; SEBI tightened norms in 2024-25 (profitability requirement, OFS caps, promoter lock-in phasing, application size floors) (verify details). For Sova: out of scope for automated proposals; treat SME price action as noise unless a governance event is being tracked.
- **Preferential issues / QIPs / rights**: frequent capital raises at deep discounts dilute and signal that operating cash flow cannot fund growth.

## 8. Red flags — small/mid-cap screening

| Red flag | Why it matters | Where to see it |
|---|---|---|
| Auditor resignation or change (especially mid-year), qualified opinions, going-concern notes | Most reliable single fraud/stress indicator | Reg 30 filings, annual report |
| Related-party transactions growing faster than revenue; loans/advances to promoter entities | Value leakage | Notes to accounts, Reg 23 disclosures |
| Promoter pledge rising, invocation notices | Reflexive selling pressure | SAST Reg 31, shareholding pattern |
| Promoter selling on the open market or via OFS/block while talking up prospects | Information asymmetry | Bulk/block deals, PIT filings |
| Receivables growth > revenue growth; rising receivable days; inventory build | Aggressive revenue recognition or channel stuffing | Balance sheet vs P&L |
| Cash-flow from operations persistently below reported profit (CFO/PAT < 0.7 for years) | Earnings quality | Cash-flow statement |
| Frequent capital raises (QIP, preferential, warrants) despite "strong" profits | Cash-hungry or promoter enrichment | Reg 30, EGM notices |
| Price-volume patterns: upper-circuit streaks on tiny delivery volume, synchronised bulk deals among related entities, price rising on falling promoter stake, ASM/GSM inclusion | Manipulation footprint | Exchange surveillance lists, bulk deals, delivery % |
| Sudden pivot to a hot theme (EV, AI, defence, semis) with name change | Narrative arbitrage | Announcements |
| Large contingent liabilities, tax disputes, ED/CBI/SEBI probes | Binary legal risk | Annual report, Reg 30 |
| Subsidiary complexity, unlisted group entities with cross-holdings, high promoter-level debt | Leverage hidden off the listed entity | Group structure, credit-rating reports |
| Credit-rating downgrades or withdrawals ("issuer not cooperating") | Debt stress | CRISIL/ICRA/CARE/India Ratings releases |
| Delayed results, adjourned board meetings, resignations of CFO/company secretary/independent directors | Governance breakdown | Reg 30 |

Two or more flags = exclude from long proposals; note that many flags are also public shorts' theses (India has few shorts; the price reaction to a well-documented flag can be slow, then a circuit-locked collapse).

## 9. Quality signals

- Consistent ROCE > 15-20% across a cycle with low leverage; margins stable or rising through a downturn.
- Cash conversion: CFO/EBITDA > 0.7 and FCF positive over rolling 3-5 years; dividends and buybacks funded from FCF, not debt.
- Promoter buying in weakness; promoter stake stable or rising; zero or minimal pledge; clean succession.
- Capex cycles funded internally, with disclosed utilisation levels and payback; capacity additions ahead of demand in industries with visible order books (defence, power equipment, railways) vs speculative capacity in commoditised sectors.
- Long auditor tenure with a reputable firm, unqualified opinions, conservative accounting (no aggressive capitalisation).
- Market-share gains in a growing category; pricing power evidenced by gross margin stability when inputs rise.
- Institutional ownership rising gradually (MF + FII) rather than a single HNI/bulk-deal-driven spike.

## 10. Macro linkages

| Driver | Transmission to Indian equities | What to watch |
|---|---|---|
| Crude oil | Import bill/CAD/INR/inflation → RBI; sector effects (OMCs, aviation, paints vs ONGC) — see 05 | Brent in INR terms; PPAC monthly imports |
| USD/INR | FII returns in USD; IT/pharma exporters gain; importers lose; RBI liquidity effects — see 06 | NDF gap; NSE FII data; RBI reserves |
| Rates (RBI, G-sec 10y) | Banks/NBFCs/realty/autos most sensitive; valuations of long-duration consumer names; liquidity (CRR, OMOs, VRRR) | MPC decisions, CPI (12th), core liquidity, credit growth (~11-14% is the normal band, verify) |
| Monsoon | ~45% of CPI is food; rural incomes (two-wheelers, tractors, FMCG rural volumes, agrochemicals); reservoir levels feed rabi season; IMD forecasts (first in mid-April, update late May), onset over Kerala ~1 June, withdrawal Sep-Oct; rainfall as % of long-period average (LPA) with spatial distribution mattering more than the national total | IMD weekly bulletins, kharif sowing data (Fridays), reservoir storage (CWC weekly) |
| Government capex and fiscal | Union Budget (1 Feb) sets capex (~₹11 lakh crore FY26, verify) — L&T, cement, steel, railways, defence, PSU banks; fiscal deficit path (~4.4% FY26 target, verify) drives G-sec supply; election cycles shift spending timing | Budget documents, monthly CGA fiscal data, PSU order announcements |
| US policy and tariffs | Tariff shocks (2025) hit exporters (textiles, gems, auto parts, chemicals, shrimp) and sentiment; US rates via FII flows | USTR/White House actions; INR |
| Global risk / EM allocation | India's weight in MSCI EM (~18-20%, verify) makes it a funding source when other EMs (China) rally | MSCI EM flows; China policy announcements |
| Domestic flows | SIPs (~₹25-28k crore/month, verify), EPFO/insurance allocations provide a steady bid that has damped FII-driven drawdowns since 2022 | AMFI monthly; SIP stoppage ratio |
| Earnings cycle | Nifty EPS growth expectations (~10-15%/yr consensus) vs delivery; downgrade cycles start in mid/small caps | Broker consensus revisions post-results |

## How an agent uses this

- For any Indian stock, pull in this order: surveillance status (ASM/GSM/ESM/T2T), promoter holding and pledge trend, latest bulk/block/insider filings, last two Reg 30 filings, results date, and CFO/PAT — and attach them to the proposal as a governance block.
- Treat promoter actions as primary evidence: promoter buying beats broker upgrades; promoter selling or pledge increases veto long proposals in small/mid caps regardless of narrative.
- Use NSE provisional FII/DII data (evening) and the NSDL/CDSL definitive numbers (next day) to close or continue macro chains that predict flows; cite the ₹ crore figure and the date.
- Anchor timing to the disclosure calendar: board-meeting dates, results windows, index rebalance effective dates, lock-in expiries, MPC dates, CPI on the 12th, budget on 1 Feb.
- Score red flags (Section 8) and quality signals (Section 9) explicitly; two red flags exclude a long; state which flags were checked and found absent.
- Refresh all (verify) items (participation shares, SIP run-rate, MSCI weight, capex/fiscal numbers, lock-in rules) from SEBI/AMFI/NSE/Budget documents before quantitative use.

Last reviewed: 2026-09-05

## Sources

- SEBI (LODR) Regulations 2015 (consolidated): https://www.sebi.gov.in/legal/regulations/feb-2025/securities-and-exchange-board-of-india-listing-obligations-and-disclosure-requirements-regulations-2015-last-amended-on-february-28-2025-_92634.html
- SEBI (Prohibition of Insider Trading) Regulations 2015: https://www.sebi.gov.in/legal/regulations/jan-2015/sebi-prohibition-of-insider-trading-regulations-2015_28884.html
- SEBI (Substantial Acquisition of Shares and Takeovers) Regulations 2011 (pledge disclosure Reg 31): https://www.sebi.gov.in/legal/regulations/sep-2011/sebi-substantial-acquisition-of-shares-and-takeovers-regulations-2011_31468.html
- SEBI circular on resignation of statutory auditors (Oct 2019): https://www.sebi.gov.in/legal/circulars/oct-2019/resignation-of-statutory-auditors-from-listed-entities-and-their-material-subsidiaries_44647.html
- SEBI block-deal window framework (Oct 2017): https://www.sebi.gov.in/legal/circulars/oct-2017/review-of-block-deal-window-mechanism_36220.html
- NSE FII/DII provisional data: https://www.nseindia.com/reports/fii-dii
- NSDL FPI Monitor: https://www.fpi.nsdl.co.in/
- NSE bulk and block deals: https://www.nseindia.com/report-detail/display-bulk-and-block-deals
- NSE surveillance actions (ASM/GSM/ESM): https://www.nseindia.com/regulations/member-sebi-surveillance-actions
- NSE Indices methodology and factsheets: https://www.niftyindices.com/
- AMFI monthly industry data (SIP flows): https://www.amfiindia.com/research-information/amfi-monthly
- India Meteorological Department (monsoon): https://mausam.imd.gov.in/
- Union Budget documents: https://www.indiabudget.gov.in/
- RBI monetary policy: https://www.rbi.org.in/Scripts/BS_ViewMonetaryPolicy.aspx
- MoSPI CPI releases: https://www.mospi.gov.in/press-release
