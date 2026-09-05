# 02 — Market Calendars, Sessions and Scheduled Events

**Purpose:** The authoritative time reference for Sova agents: when each venue is open (local and UTC, with daylight-saving rules), when settlement happens, which 2026 days are holidays, when recurring macro releases hit, and a UTC hour-by-hour grid of what is trading. Wrong time assumptions produce wrong causality ("X moved on Y" when Y's market was closed) and unfillable orders; consult this before asserting any intraday causality or scheduling an action.

## 1. Daylight-saving rules that matter (2026)

| Zone | Standard offset | DST offset | 2026 DST start | 2026 DST end |
|---|---|---|---|---|
| US Eastern (ET) | UTC−5 (EST) | UTC−4 (EDT) | Sun 8 Mar 2026 | Sun 1 Nov 2026 |
| US Central (CT, CME) | UTC−6 (CST) | UTC−5 (CDT) | Sun 8 Mar 2026 | Sun 1 Nov 2026 |
| UK (London, ICE) | UTC+0 (GMT) | UTC+1 (BST) | Sun 29 Mar 2026 | Sun 25 Oct 2026 |
| Central Europe (ECB) | UTC+1 (CET) | UTC+2 (CEST) | Sun 29 Mar 2026 | Sun 25 Oct 2026 |
| India (IST) | UTC+5:30 | none | — | — |
| Japan (JST) | UTC+9 | none | — | — |
| China (CST) | UTC+8 | none | — | — |
| Sydney (AEST/AEDT) | UTC+10 | UTC+11 | Sun 4 Oct 2026 | Sun 5 Apr 2026 (ends) |

Between 8 Mar and 29 Mar, and between 25 Oct and 1 Nov, the US is on DST while Europe is not: the London-New York overlap shifts by an hour. MCX's late close also toggles with US DST (below).

## 2. Trading sessions (local and UTC)

### 2a. US equities — NYSE / NASDAQ / NYSE Arca

| Session | ET | UTC (EST, Nov-Mar) | UTC (EDT, Mar-Nov) | Notes |
|---|---|---|---|---|
| Pre-market | 04:00-09:30 | 09:00-14:30 | 08:00-13:30 | NYSE Arca opens 04:00; most ETFs quote from 04:00; thin until ~08:00 ET when macro data (08:30) and earnings hit |
| Opening auction | 09:30 | 14:30 | 13:30 | Highest-volume minute of the day with the close |
| Regular | 09:30-16:00 | 14:30-21:00 | 13:30-20:00 | Closing imbalance published from 15:50 ET |
| Closing auction | 16:00 | 21:00 | 20:00 | Official close; index/ETF NAVs; MOC/LOC |
| Post-market | 16:00-20:00 | 21:00-01:00 | 20:00-00:00 | Most US earnings release 16:00-16:30 ET; wide spreads |
| Early-close days | close 13:00 ET | 18:00 | 17:00 | Fri 27 Nov 2026, Thu 24 Dec 2026 |

### 2b. India — NSE / BSE (IST, no DST; UTC = IST − 5:30)

| Session | IST | UTC | Notes |
|---|---|---|---|
| Pre-open order entry | 09:00-09:07/09:08 | 03:30-03:37/03:38 | Random close between 09:07 and 09:08; orders can be entered, modified, cancelled |
| Pre-open matching + buffer | 09:08-09:15 | 03:38-03:45 | Equilibrium (opening) price discovered; no order changes |
| Regular (continuous) | 09:15-15:30 | 03:45-10:00 | F&O-underlying stocks: continuous trading to 15:15 with a Closing Auction Session 15:15-15:30 since 3 Aug 2026 per broker documentation (verify against NSE circular); non-F&O stocks close at 15:30 with close = VWAP of 15:00-15:30 |
| Closing / post-close | 15:40-16:00 historically; broker docs now state 15:50-16:00 (verify) | 10:10/10:20-10:30 | Trades at the closing price only |
| Block-deal windows | 08:45-09:00 and 14:05-14:20 | 03:15-03:30 and 08:35-08:50 | Min ₹10 crore order; ±1% of reference price |
| Equity F&O | 09:15-15:30 (derivatives on CAS stocks trade to 15:40 per broker docs (verify)) | 03:45-10:00 | Nifty/Bank Nifty/stock F&O |
| Currency derivatives | 09:00-17:00 | 03:30-11:30 | Underlying-exposure requirement for USD/INR pairs |
| IPO listing day | trading from 10:00 | 04:30 | Special pre-open 09:00-10:00 for price discovery |
| Muhurat trading | ~1 hour, evening of Diwali Laxmi Pujan (Sun 8 Nov 2026; exact window announced by exchanges) | — | Symbolic session; thin |

### 2c. India — MCX commodities (IST)

| Segment | IST | UTC | Notes |
|---|---|---|---|
| Morning session (all) | 09:00 open | 03:30 | |
| Agri (domestic) | 09:00-17:00 | 03:30-11:30 | e.g., Mentha oil |
| Agri (internationally referenced: cotton, kapas) | 09:00-21:00 | 03:30-15:30 | |
| Non-agri (bullion, base metals, energy) | 09:00-23:30 during US DST (Mar-Nov); 09:00-23:55 outside US DST (Nov-Mar) | 03:30-18:00 / 03:30-18:25 | The "evening session" after 17:00 IST is where crude/gold contracts track NYMEX/COMEX; the late close aligns with US settlement |

### 2d. CME Globex — equity index (ES, NQ, MES, MNQ), energy (CL, NG), metals (GC, SI, HG)

| Item | CT | UTC (CST, Nov-Mar) | UTC (CDT, Mar-Nov) |
|---|---|---|---|
| Weekly open | Sunday 17:00 | Sun 23:00 | Sun 22:00 |
| Daily session | 17:00 (prev day) - 16:00 | 23:00-22:00 | 22:00-21:00 |
| Daily maintenance break (all three groups) | 16:00-17:00 | 22:00-23:00 | 21:00-22:00 |
| Equity-index intraday halt | 15:15-15:30 | 21:15-21:30 | 20:15-20:30 |
| Weekly close | Friday 16:00 | Fri 22:00 | Fri 21:00 |
| US cash-equity overlap ("RTH" for ES) | 08:30-15:15 | 14:30-21:15 | 13:30-20:15 |
| Daily settlement windows | CL 14:28-14:30 ET (13:30 CT); GC 13:29-13:30 ET (12:30 CT) | CL 19:30; GC 18:30 | CL 18:30; GC 17:30 |

### 2e. ICE Futures Europe — Brent (B)

| Item | London local | UTC (GMT, Oct-Mar) | UTC (BST, Mar-Oct) |
|---|---|---|---|
| Pre-open | 00:45 | 00:45 | 23:45 (prev day) |
| Session | 01:00-23:00 | 01:00-23:00 | 00:00-22:00 |
| Sunday open | 23:00 (pre-open 22:00) | Sun 23:00 | Sun 22:00 |
| Daily settlement window | 19:28-19:30 (2-minute weighted average) | 19:28-19:30 | 18:28-18:30 |

### 2f. Forex (OTC, 24x5)

| Centre | Local open-close | UTC (northern winter) | UTC (northern summer) | Character |
|---|---|---|---|---|
| Sydney | 07:00-16:00 | Sun 20:00 (AEDT) - 05:00 | 21:00 (AEST) - 06:00 | Weekly open; gap risk vs Friday close |
| Tokyo | 09:00-18:00 | 00:00-09:00 | 00:00-09:00 | JPY, AUD, CNY fix at 01:15 UTC; thin USD/INR onshore |
| London | 08:00-17:00 | 08:00-17:00 | 07:00-16:00 | Largest centre; EUR, GBP, CHF; 4pm London fix (16:00 local) |
| New York | 08:00-17:00 | 13:00-22:00 | 12:00-21:00 | US data at 08:30 ET; London-NY overlap (13:00-17:00 / 12:00-16:00 UTC) is peak liquidity |
| Weekly close | Friday 17:00 ET | Fri 22:00 | Fri 21:00 | Weekend gap: no pricing until Sunday ~21:00-22:00 UTC; weekend news reprices in the Sunday open |
| Rollover / swap | 17:00 ET | 22:00 | 21:00 | Wednesday rollover carries 3 days of interest |
| USD/INR onshore | Interbank ~09:00-17:00 IST | 03:30-11:30 | — | Offshore NDF trades 24h; NDF-onshore gap at 09:00 IST shows overnight pressure |

### 2g. Crypto (24/7)

- Spot and perps trade continuously; **daily candle close is 00:00 UTC** (most analytics), Binance funding settles 00:00 / 08:00 / 16:00 UTC (some contracts 4h or 1h).
- CME BTC/ETH futures follow CME hours (2d) — a weekend spot move creates a Sunday-open gap in CME futures that is often "filled".
- US spot BTC/ETH ETFs trade only in NYSE hours; ETF flow data prints once daily after the close (issuer/aggregator reports).
- Weekend liquidity is 30-60% of weekday levels (heuristic); Saturday/Sunday moves are more often reversed by Monday 14:30 UTC than weekday moves. Asian session (00:00-08:00 UTC) and US afternoon are the most active windows.

## 3. Settlement cycles

| Market | Cycle | Since / notes |
|---|---|---|
| US equities, ETFs, corporate/municipal bonds | T+1 | 28 May 2024 (SEC rule); options already T+1; Treasuries T+1 |
| India equities (NSE/BSE cash) | T+1 default | Fully T+1 since 27 Jan 2023 |
| India optional T+0 | Same-day settlement, optional, limited scrips | Beta launched 28 Mar 2024 with 25 scrips; expanded in phases to the top-500 market-cap scrips from 31 Jan 2025 (verify); T+0 trades accepted until an early-afternoon cutoff (~13:30 IST) (verify) |
| Futures (CME, ICE, NSE, MCX) | Daily mark-to-market; final cash or physical settlement at expiry | Stock F&O in India physically settled since 2019 |
| Options | Premium T+1 (US) / T+1 (India); exercise/assignment at expiry | India index options cash-settled; stock options physically settled |
| FX spot | T+2 (USD/CAD, USD/TRY T+1) | Forwards per tenor |
| Crypto spot | Blockchain finality: BTC ~10-60 min, ETH ~15 min; exchange-internal instant | Withdrawal delays are an exchange-stress signal |

## 4. 2026 exchange holidays

### 4a. NYSE / NASDAQ 2026 (verified against NYSE calendar)

| Date | Holiday |
|---|---|
| Thu 1 Jan | New Year's Day |
| Mon 19 Jan | Martin Luther King Jr. Day |
| Mon 16 Feb | Washington's Birthday |
| Fri 3 Apr | Good Friday |
| Mon 25 May | Memorial Day |
| Fri 19 Jun | Juneteenth |
| Fri 3 Jul | Independence Day (observed) |
| Mon 7 Sep | Labor Day |
| Thu 26 Nov | Thanksgiving |
| Fri 25 Dec | Christmas |

Early closes (13:00 ET equities; 13:15 options): Fri 27 Nov, Thu 24 Dec. Bond market (SIFMA) has additional early closes/holidays (e.g., Columbus Day 12 Oct, Veterans Day 11 Nov bonds closed, equities open) (verify SIFMA calendar). CME equity-index futures trade shortened sessions on US holidays; check CME holiday calendar per product.

### 4b. NSE / BSE 2026 (16 weekday holidays; consistent across two broker calendars — verify against the NSE holiday circular)

| Date | Holiday |
|---|---|
| Thu 15 Jan | Maharashtra municipal corporation elections (Mumbai) |
| Mon 26 Jan | Republic Day |
| Tue 3 Mar | Holi |
| Thu 26 Mar | Ram Navami |
| Tue 31 Mar | Mahavir Jayanti |
| Fri 3 Apr | Good Friday |
| Tue 14 Apr | Dr. B. R. Ambedkar Jayanti |
| Fri 1 May | Maharashtra Day |
| Thu 28 May | Bakri Eid |
| Fri 26 Jun | Muharram |
| Mon 14 Sep | Ganesh Chaturthi |
| Fri 2 Oct | Gandhi Jayanti |
| Tue 20 Oct | Dussehra |
| Tue 10 Nov | Diwali Balipratipada |
| Tue 24 Nov | Guru Nanak Jayanti |
| Fri 25 Dec | Christmas |

Weekend-falling holidays (no extra closure): Maha Shivaratri Sun 15 Feb; Eid-ul-Fitr Sat 21 Mar; Independence Day Sat 15 Aug; Diwali Laxmi Pujan Sun 8 Nov (Muhurat session expected). Settlement-only holidays (trading open, no settlement): 19 Feb, 19 Mar, 1 Apr, 26 Aug (verify). MCX observes a shorter list (26 Jan, 3 Apr, 15 Aug, 2 Oct, 25 Dec, Muhurat) and typically closes only the morning session on other equity holidays (verify per MCX circular). Union Budget day (1 Feb 2026, a Sunday) may have a special live session (verify).

## 5. Recurring scheduled events

### 5a. Central banks

| Bank | Cadence | 2026 decision dates | Announcement time |
|---|---|---|---|
| Federal Reserve (FOMC) | 8/yr | 27-28 Jan; 17-18 Mar*; 28-29 Apr; 16-17 Jun*; 28-29 Jul; 15-16 Sep*; 27-28 Oct; 8-9 Dec* (* = with Summary of Economic Projections / dot plot) | Statement 14:00 ET; press conference 14:30 ET; minutes 3 weeks later 14:00 ET |
| ECB | 8/yr | Verified: 23 Jul (presser), 10 Sep, 29 Oct, 17 Dec; earlier 2026 dates (verify) | Decision 14:15 CET; press conference 14:45 CET |
| Bank of England | 8/yr | 5 Feb*, 19 Mar, 30 Apr*, 18 Jun, 30 Jul*, 17 Sep, 5 Nov*, 17 Dec (* = with Monetary Policy Report) | 12:00 UK |
| Bank of Japan | 8/yr | 22-23 Jan*, 18-19 Mar, 27-28 Apr*, 15-16 Jun, 30-31 Jul*, 17-18 Sep, 29-30 Oct*, 17-18 Dec (* = Outlook Report) | No fixed time; typically ~11:30-13:00 JST on day 2 (02:30-04:00 UTC); Governor presser 15:30 JST |
| RBI MPC | 6/yr (bi-monthly) | FY2026-27 schedule published by RBI ~Apr 2026 (verify dates); typical pattern: early Apr, early Jun, early Aug, early Oct, early Dec, early Feb | Governor statement 10:00 IST (04:30 UTC); post-policy presser ~12:00 IST |
| PBoC | Monthly LPR fix (20th, 09:00 CST); MLF; daily CNY fix 09:15 CST | — | 01:15 UTC fix |

### 5b. Data releases (US unless stated)

| Release | Cadence / timing | 2026 notes | Consensus source |
|---|---|---|---|
| CPI (BLS) | Monthly, 08:30 ET, ~10th-14th | 13 Jan, 13 Feb, 11 Mar, 10 Apr, 12 May, 10 Jun, 14 Jul, 12 Aug, 11 Sep, 14 Oct, 10 Nov, 10 Dec | Bloomberg/Reuters polls; Cleveland Fed nowcast |
| Employment Situation / NFP (BLS) | Monthly, 08:30 ET, usually first Friday | 9 Jan, 11 Feb, 6 Mar, 3 Apr, 8 May, 5 Jun, 2 Jul, 7 Aug, 4 Sep, 2 Oct, 6 Nov, 4 Dec | Same; ADP (Wed before) |
| PCE / core PCE (BEA) | Monthly, 08:30 ET, last week of month | with Personal Income & Outlays | Same |
| GDP (BEA) | Quarterly: advance ~4 weeks after quarter end, then 2nd and 3rd estimates monthly, 08:30 ET | | Atlanta Fed GDPNow |
| ISM Manufacturing PMI | 1st business day, 10:00 ET | | S&P Global flash PMI ~1 week earlier |
| ISM Services PMI | 3rd business day, 10:00 ET | | |
| Retail sales (Census) | Mid-month (~15th-17th), 08:30 ET | | |
| Initial jobless claims (DOL) | Every Thursday 08:30 ET | | |
| EIA Weekly Petroleum Status Report | Wednesday 10:30 ET (summary); delayed to Thursday 12:00 ET in most holiday weeks | | Reuters/Bloomberg analyst poll; API preview |
| API weekly inventory (members) | Tuesday 16:30 ET (Wed if Monday holiday) | | — |
| EIA Weekly Natural Gas Storage | Thursday 10:30 ET | | |
| CFTC COT | Friday 15:30 ET (Tuesday positions) | | — |
| FOMC minutes | 3 weeks after meeting, 14:00 ET | | — |
| US earnings seasons | ~2nd week of Jan/Apr/Jul/Oct through ~mid Feb/May/Aug/Nov; big banks open | Most releases 16:00-16:30 ET or 06:00-08:00 ET | Company IR; consensus via broker aggregators |
| Quad witching / index rebalances | 3rd Friday of Mar/Jun/Sep/Dec; S&P quarterly rebalance same day; Russell reconstitution late June (semi-annual from 2026 — verify); MSCI reviews end Feb/May/Aug/Nov | | — |
| Treasury refunding | Quarterly (early Feb/May/Aug/Nov) | Term-premium catalyst | — |

### 5c. India and China data

| Release | Timing | Notes |
|---|---|---|
| India CPI (MoSPI) | 12th of month (next working day if holiday); 16:00 IST per recent practice (verify; historically 17:30 IST) | Food weight ~46% of CPI basket; RBI target 4% ±2 |
| India IIP (MoSPI) | Now released on the 28th of the month for the prior month, 16:00 IST (verify; historically 12th with CPI) | |
| India WPI | ~14th, 12:00 IST | Input-cost gauge |
| India GST collections | Published around the 1st of the month on the GST portal (formal press release discontinued 2024) (verify) | Demand/compliance proxy |
| India trade data | ~15th, 15:00-16:00 IST | Oil and gold import bill |
| India forex reserves (RBI WSS) | Friday 17:00 IST (week ended prior Friday) | Intervention footprint |
| India FII/DII provisional flows | NSE publishes daily after ~18:00 IST; NSDL FPI data next morning | See 08 |
| India quarterly results | Within 45 days of quarter end (60 days for Q4/annual): Jul-14 Aug, Oct-14 Nov, Jan-14 Feb, Apr-30 May | Board-meeting intimation ≥2 working days prior (verify) |
| China NBS PMI | Last day of month, 09:30 CST (01:30 UTC) | Official; large-firm bias |
| China Caixin/RatingDog PMI | Mfg 1st business day 09:45 CST; services 3rd business day | Private-sector bias |
| China trade data | ~7th-10th, ~11:00 CST | Commodity import volumes (crude, copper, iron ore) |
| China CPI/PPI | ~9th-10th, 09:30 CST | |
| China credit (TSF) | 10th-15th, no fixed time | Liquidity impulse |
| OPEC+ | Full ministerial ~1 Jun and ~30 Nov/early Dec; JMMC ~every 2 months; the eight voluntary-cut countries hold monthly calls (usually first Sunday) since 2024 (verify schedule) | Weekend decisions → Sunday-night CME open gap |
| Saudi Aramco OSPs | ~5th of month | Signal of Saudi read on Asian demand |

## 6. What is open at hour H (UTC) — weekday grid

Legend: ● regular/continuous, ◐ pre/post or thin, − closed. US columns show winter (EST/CST) first, summer (EDT/CDT) second when they differ. FX is ● from Sun ~21:00 to Fri ~21:00/22:00 UTC. Crypto ● always.

| UTC | NYSE/NASDAQ cash | NSE/BSE cash | MCX non-agri | CME Globex (ES/CL/GC) | ICE Brent | FX (majors) | USD/INR onshore |
|---|---|---|---|---|---|---|---|
| 00 | ◐ post to 01:00 (winter) / − | − | − | ● | − (winter; opens 01:00) / ● (summer, open from 00:00) | ● Tokyo | − |
| 01 | − | − | − | ● | ● | ● (CNY fix 01:15) | − |
| 02 | − | − | − | ● | ● | ● | − |
| 03 | − | ◐ pre-open 03:30 | ◐ opens 03:30 | ● | ● | ● | ◐ opens 03:30 |
| 04 | − | ● (from 03:45) | ● | ● | ● | ● | ● |
| 05 | − | ● | ● | ● | ● | ● | ● |
| 06 | − | ● | ● | ● | ● | ● | ● |
| 07 | − | ● | ● | ● | ● | ● London (summer) | ● |
| 08 | ◐ pre (summer) | ● | ● | ● | ● | ● London | ● |
| 09 | ◐ pre (winter) / ◐ | ● (close 10:00) | ● | ● | ● | ● | ● |
| 10 | ◐ / ◐ | ◐ post-close to 10:30 | ● | ● | ● | ● | ● |
| 11 | ◐ / ◐ | − | ● | ● | ● | ● | ● (close 11:30) |
| 12 | ◐ / ◐ (US data 12:30 summer) | − | ● | ● | ● | ● NY opens (summer) | − |
| 13 | ◐ (US data 13:30 winter) / ● from 13:30 | − | ● | ● | ● | ● London-NY overlap | − |
| 14 | ● from 14:30 / ● | − | ● | ● | ● | ● peak | − |
| 15 | ● | − | ● | ● | ● | ● peak | − |
| 16 | ● | − | ● | ● | ● | ● (London fix 16:00 winter) | − |
| 17 | ● | − | ● | ● | ● | ● | − |
| 18 | ● | − | ● (closes 18:00 summer / 18:25 winter) | ● (GC settle 18:30 winter; CL settle 18:30 summer) | ● (settle 18:28 summer) | ● | − |
| 19 | ● | − | − | ● (CL settle 19:30 winter) | ● (settle 19:28 winter) | ● | − |
| 20 | ● (close 21:00 winter) / ◐ post from 20:00 | − | − | ● / ◐ halt 20:15-20:30 then break 21:00 | ● | ● | − |
| 21 | ◐ post / ◐ | − | − | ◐ halt 21:15-21:30 (winter) / − break 21:00-22:00 (summer) | ● / − (close 22:00 summer) | ● / ◐ NY close 21:00 (summer) | − |
| 22 | ◐ / ◐ | − | − | − break 22:00-23:00 (winter) / ● reopen 22:00 (summer) | ● / ◐ | ◐ NY close 22:00 (winter) / ● Sydney | − |
| 23 | ◐ post to 01:00 (winter) / ◐ | − | − | ● reopen 23:00 (winter) / ● | ● close 23:00 (winter) / − | ● | − |

Reading the grid: the only hours when no major cash equity market is open are roughly 10:30-13:30 UTC (between NSE close and US open in summer) and 21:00/22:00-03:30 UTC; futures and FX cover those windows, which is where geopolitical and Asian-session shocks first print (ES, CL, Brent, USD/JPY, BTC).

## How an agent uses this

- Before attributing a move to an event, confirm the venue was open at the event time in UTC; if it was closed, the move belongs to the next open (gap) and the first tradable instrument was probably a future, FX pair or crypto.
- Convert every timestamp to UTC and store both; note the DST state for US/UK/EU on that date (Section 1) because the same "08:30 ET" is 13:30 or 12:30 UTC.
- Never schedule an order or expect a fill in a maintenance break (CME 16:00-17:00 CT), an Indian pre-open buffer (09:08-09:15 IST), a Closing Auction Session, or on a listed holiday; use the settlement table when computing cash availability (T+1) and India T+0 eligibility.
- Treat weekends and the CME/Brent Sunday open as gap risk for any position held over Friday; crypto and NDF USD/INR are the only continuous signals of weekend repricing.
- For scheduled releases, load the exact date from Section 5 and the consensus ahead of time; the analysis object is the surprise, and the window for first-order reaction is minutes (US data), hours (central banks, pressers), or the next open (weekend OPEC+).
- Items marked (verify) must be re-checked against the primary source (NSE/MCX/RBI/MoSPI circulars) before being used as constraints in automated scheduling.

Last reviewed: 2026-09-05

## Sources

- NYSE hours and 2026 holidays: https://www.nyse.com/markets/hours-calendars
- NASDAQ trading hours/holidays: https://www.nasdaq.com/market-activity/stock-market-holiday-schedule
- NSE holidays (primary; JS-rendered): https://www.nseindia.com/resources/exchange-communication-holidays
- NSE trading hours (primary): https://www.nseindia.com/resources/exchange-communication-trading-hours
- Broker holiday calendars used for cross-check: https://zerodha.com/marketintel/holiday-calendar/ and https://www.5paisa.com/stock-market-holidays
- Zerodha support — market timings incl. CAS and MCX sessions: https://support.zerodha.com/category/trading-and-markets/trading-faqs/general/articles/what-are-the-market-timings
- MCX market timings (primary): https://www.mcxindia.com/market-data/market-timings
- CME Globex trading hours: https://www.cmegroup.com/trading-hours.html
- ICE Brent futures specs and hours: https://www.ice.com/products/219/Brent-Crude-Futures
- SEC T+1 settlement: https://www.sec.gov/newsroom/press-releases/2023-29
- SEBI T+1 and optional T+0 (circulars index): https://www.sebi.gov.in/legal/circulars
- FOMC calendar: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
- ECB Governing Council calendar: https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html
- Bank of England MPC dates: https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates
- Bank of Japan MPM schedule: https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm
- RBI press releases (MPC schedule): https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx
- BLS release schedules — CPI: https://www.bls.gov/schedule/news_release/cpi.htm ; Employment Situation: https://www.bls.gov/schedule/news_release/empsit.htm
- BEA release schedule: https://www.bea.gov/news/schedule
- EIA WPSR schedule: https://www.eia.gov/petroleum/supply/weekly/schedule.php
- ISM release calendar: https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/
- MoSPI press releases (CPI/IIP): https://www.mospi.gov.in/press-release
- Binance funding-rate mechanics (00/08/16 UTC): https://www.binance.com/en/support/faq/detail/360033525031
