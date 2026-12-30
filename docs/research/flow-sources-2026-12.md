# Measured capital-flow sources for the world map (2026-12-20)

The world map (`docs/design/p5-dashboard-plan.md` §9) draws no money-flow arrows because Sova
stores no measured flows. This note checks three candidates against primary, official sources.
Only the US Treasury TIC data can be fetched by an honest client and reused freely. SLT Table 1
is a tab-delimited file and returned HTTP 200 to plain `curl`. For each country and month it
gives foreign holdings of, and net purchases of, US long-term securities by type. October 2026
data was published on 2026-12-15, about 45 days after month end. India's daily FPI/DII numbers
could not be fetched: NSE reset or stalled every plain request, NSDL dropped the connection
after the request line, SEBI's own FPI page has been frozen since 2014-06-02, and CDSL's
robots.txt disallows AI agents, so this agent did not fetch it. ETF implied flows can be
measured: SSGA's SPY NAV-history workbook answered plain `curl` with 23 years of daily NAV and
shares outstanding. The issuers' terms block an adapter, though, and they forbid reproducing
the data, so this note describes those files' layout and reproduces none of their values. BlackRock, which runs the country
funds (EWJ, FXI, INDA, EWZ), bans any "robot, spider ... or other automatic device" without
permission. The SSGA workbook bans reproducing it or disclosing it to third parties. The
regulatory alternative, SEC N-PORT, answered 403 to an undeclared client. Recommendation: build
a TIC adapter, and add nothing for India or ETFs until the owner decides.

## How this was checked

`curl 8.3.0` with its default headers (`User-Agent: curl/8.3.0`, `Accept: */*`). One read-only
GET at a time, robots.txt first. No cookies, no browser, no header changes. One host was tried
more than once without ever answering (NSDL, below); no host that answered with a refusal was
asked again. Downloads went to `/tmp/flowsrc/<source>/` and were parsed with `python3 -I` from a
separate scripts directory. Every fetch was on 2026-12-20, between 16:21 and 16:35 UTC.

| Host | Requests | What came back |
|---|---|---|
| www.nseindia.com | 4 | `/robots.txt` 301 → `www.nseindia.in/robots.txt` 200 (`User-agent: *` / `Allow: /`); `/api/fiidiiTradeReact` (HTTP/2): `stream 1 was not closed cleanly: INTERNAL_ERROR (err 2)`, no status, 0 bytes; `/reports/fii-dii` (HTTP/1.1): timed out after 25 s, 0 bytes. **Stopped.** |
| www.fpi.nsdl.co.in | 4 | Four connection attempts, all `GET /robots.txt`, on `www.fpi.nsdl.co.in` and `fpi.nsdl.co.in`. Each time the TLS 1.2 handshake completed (cert CN `fpi.nsdl.co.in`, NSDL Mumbai) and the connection was reset right after the request line (`Recv failure: Connection reset by peer`), before any HTTP status. The host was tried again after the first reset, so "one try" did not hold here; the order of the four attempts was not recorded. **Stopped** after the fourth. |
| www.sebi.gov.in | 5 | robots.txt 200 (only `/js`, `/css` disallowed); one guessed URL 404; statistics index and FPI "Latest" page 200 |
| www.cdslindia.com | 1 | robots.txt 200: `User-agent: *` `Allow: /`, but a Cloudflare-managed block lists `User-agent: Claude-User` `Disallow: /`. **Not fetched further.** |
| home.treasury.gov | 4 | 200 (robots `Allow: /`) |
| ticdata.treasury.gov | 4 | robots.txt 404 (none); three data files 200 |
| www.ishares.com | 3 | 200 (robots disallows only `*.dl`, sign-on, search). All three fetches came before reading BlackRock's terms (below). |
| www.blackrock.com | 2 | robots 200; terms 200 |
| www.ssga.com | 4 | robots 200; SPY page 301 → 200; HTML sitemap 200; NAV workbook 200 |
| www.sec.gov | 1 | `/robots.txt` **403**, page title `SEC.gov \| Request Rate Threshold Exceeded`, body "Automated access to our sites must comply with SEC.gov's Privacy and Security Policy. Please visit www.sec.gov/developer ...". **Stopped.** |

## 1. India FII/FPI and DII daily net (NSE, NSDL, SEBI, CDSL)

**What.** FPI (foreign portfolio investor) and DII (domestic institutional) gross buy, gross sell
and net, in INR crore, per day. The custodian-reported series (NSDL, formerly SEBI) splits
equity and debt by route ("Stock Exchange", "Primary market & others") and adds net in USD
million with the day's conversion rate. That layout is confirmed from SEBI's frozen page
(sample below). NSE's page reports provisional exchange-trade figures (combined NSE, BSE and
MSEI cash market) in the same buy/sell/net form. That comes from working knowledge and was not
seen this round. **There is no country breakdown**: FPI is one category of all foreign origins.
SEBI's index links NSDL's fortnightly sector-wise FPI data, which is split by sector, not origin.

**Cadence and lag.** Daily. NSE provisional: same evening IST (working knowledge). NSDL:
next business day (working knowledge). SEBI's page says: "Since June 01, 2014, the data on FPI
investments is being disseminated on a daily basis on the websites of NSDL and CDSL".

**Terms.** Not read. NSE and NSDL never served a page, and SEBI's terms link is not in its
static HTML. CDSL's robots.txt sets `Content-Signal: search=yes,ai-train=yes,use=reference` for
all agents and is silent on `ai-input`. Under its own legend, that "neither grants nor
restricts" feeding the data to Sova's LLM agents.

**How to fetch.** No honest automated path was found. NSE closes the HTTP/2 stream on the JSON
API and gives an HTTP/1.1 request no response at all. Both are typical of an edge bot filter
that wants a browser session. NSDL resets the TCP connection as soon as the request arrives.
Sova's other NSE use (the `nsearchives.nseindia.com` announcements
RSS) answers plain requests, but the FII/DII cash
figures are not there. Not tried: CDSL's FPI page. CDSL's robots.txt excludes AI agents by name
(`Claude-User`), and although Sova's own fetcher is not that agent, what it fetches is read by
Sova's LLM agents, which is what the exclusion is about. Reading CDSL's terms is the step before
any test, and that is the owner's to do.

**Sample (layout only, 2014 data).**
<https://www.sebi.gov.in/statistics/fpi-investment/latest.html>, HTTP 200, fetched 2026-12-20.
The page still shows its last day, 02-Jun-2014:

| Reporting date | Type | Route | Gross purchases (₹ cr) | Gross sales (₹ cr) | Net (₹ cr) | Net (US$ m) |
|---|---|---|---|---|---|---|
| 02-Jun-2014 | Equity | Stock Exchange | 17358.20 | 14257.10 | 3101.20 | 525.32 |
| 02-Jun-2014 | Equity | Primary market & others | 12.70 | 28.40 | (15.70) | (2.65) |
| 02-Jun-2014 | Debt | Stock Exchange | 3609.70 | 767.20 | 2842.50 | 481.51 |
| 02-Jun-2014 | Total | | 21209.60 | 17229.70 | 3979.80 | 674.15 |

**What the map could draw honestly.** One number per day for India only. India's tile would be
shaded by FPI net (₹ crore, with US$ m and a 20-session sum) and DII shown as a domestic
counter-bar. Never an arc from a named country, because the data has no origin.

## 2. US Treasury TIC (Treasury International Capital)

**What.** Since February 2023 the monthly flows come from Form SLT. The S-form files (`s1_globl`
and the others) are discontinued, with data ending January 2023. There is a series break at
2023-02.
- **SLT Table 1**, "U.S. Long-Term Securities Held by Foreign Residents". Each row is a country
  (136 country and aggregate rows, including Euro area, EU and Grand Total, each with a TIC
  country code) and a month. For each of total, Treasuries, agency bonds, corporate and other
  bonds, and corporate equity, it gives holdings, net US sales and valuation change, in USD
  millions. "A positive number for net U.S. sales to foreigners denotes an increase in a foreign
  position", which means net foreign buying. The file has rows from 2020-01, but net and
  valuation columns read `n.a.` before 2023-02. A machine-name header row
  (`country, country_code, date, for_lt_total_pos, for_lt_total_net, ...`) and column
  definitions in the footer make it easy to parse.
- **SLT Table 2**: the reverse direction, US residents' holdings and net purchases of foreign
  long-term securities by country. It is linked on the same page and was not fetched.
- **SLT Table 5**, "Major Foreign Holders of Treasury Securities": holdings only, in USD
  billions, 13 months. This replaced `mfh.txt`. The old file still returns 200, and its
  `last-modified` is 2026-02-10, but its data stops at January 2023. An adapter must not use it.

**Cadence and lag.** Monthly. The Table 1 and Table 5 files have `last-modified: Tue, 15 Dec
2026 21:01 GMT` (4 pm ET) and hold data through 2026-10, so the lag is about 45 days. The
release calendar is linked from the TIC home page and was not fetched. Treasury revises recent
months and re-benchmarks to the annual surveys (working knowledge, not checked). An adapter
should re-read the latest 12 months at every release.

**Terms.** These are works of the US federal government, which carry no US copyright
(17 U.S.C. §105). Treasury's [site policies page](https://home.treasury.gov/subfooter/site-policies-and-notices)
has no copyright or automated-access clause. home.treasury.gov robots is `Allow: /`, and
ticdata has no robots.txt. The data has no redistribution limit, which also suits a hosted plan.

**How to fetch.** A plain GET returns HTTP/2 200 to `curl/8.3.0`. There is no API and no key.
- <https://ticdata.treasury.gov/resource-center/data-chart-center/tic/Documents/slt_table1.txt>:
  tab-delimited, CRLF, 996 KB, about nine header rows, footnotes at the end. An `.html` twin
  exists.
- `slt_table2.txt` and `slt_table5.html` / `.txt` sit in the same directory.
- Index page:
  [Securities (A)](https://home.treasury.gov/data/treasury-international-capital-tic-system-home-page/tic-forms-instructions/securities-a-us-transactions-with-foreign-residents-in-long-term-securities).

That is two requests a month.

**Sample.** `slt_table1.txt`, HTTP 200, fetched 2026-12-20. USD millions; net is net US sales
to foreigners, so negative means foreigners net sold:

| Country | Code | Month | Holdings, total | Net, total | Net, Treasuries | Net, equity |
|---|---|---|---|---|---|---|
| Japan | 42609 | 2026-10 | 3,057,940 | 13,870 | 14,817 | 8,316 |
| United Kingdom | 13005 | 2026-10 | 4,101,616 | −49,216 | −24,514 | −28,386 |
| China, Mainland | 41408 | 2026-10 | 1,074,986 | −11,015 | −10,871 | 214 |
| India | 42102 | 2026-10 | 242,353 | −8,804 | −8,786 | −20 |
| Cayman Islands | 36137 | 2026-10 | 3,586,295 | 7,598 | 2,060 | −1,659 |
| Grand Total | 99996 | 2026-10 | 39,485,942 | −29,078 | −22,782 | −3,924 |

`slt_table5.html`, HTTP 200, fetched 2026-12-20. Treasury holdings in USD billions, 2026-10:
Japan 1094.0, United Kingdom 944.9, China Mainland 558.7, India 222.6, Grand Total 9326.0.

**What the map could draw honestly.** A monthly layer only, never daily. It could be a
choropleth or arcs between the US and each country, labelled with the month and instrument,
for example "Oct 2026 · net foreign purchases of US long-term securities · −$49.2bn". Table 2
adds the other direction: US investors into country X's securities. Treasury's own Table 5 note
warns that "U.S. securities held in overseas custody accounts may not be attributed to the
actual owners". So the UK, Cayman, Luxembourg, Belgium, Ireland and Switzerland rows need a
"financial / custody centre" tag. The UK's −$49.2bn is not "British money".

## 3. ETF shares outstanding × NAV (iShares, State Street SPDR, SEC N-PORT)

**What.** Per fund per day: NAV per share, shares outstanding (SO) and total net assets.
Implied net creations (+) or redemptions (−) ≈ (SO_t − SO_t−1) × NAV_t. This measures
authorised-participant creations and redemptions. Investors trading with each other on the
exchange do not show up. Two caveats, neither verified for these funds: many issuers report SO
one session after the order, so the date can be off by one, and the cash part of a creation is
ignored. Country funds map to one country each: EWJ Japan, FXI China (Hong Kong-listed large
caps), INDA India, EWZ Brazil. SPY and the XL* funds are US sectors and have no place on a map.

**iShares (BlackRock).** The EWJ page
(<https://www.ishares.com/us/products/239665/ishares-msci-japan-etf>, HTTP 200) embeds, as JSON,
the fund's shares outstanding, NAV per share and net assets as of the previous trading day
(shares × NAV matched net assets). Its `latest-holdings.csv` (HTTP 200, about 33 KB, fetched
2026-12-20) opens with a short preamble (fund name, the holdings date, shares outstanding) and
then one row per holding: ticker, name, sector, asset class, market value, weight, notional
value, quantity, price, location and a few more. No values are reproduced here (terms below).
That is one date with no history, so a daily snapshot would be needed. No history download was
found in the page (no further search). **Terms.**
[BlackRock terms](https://www.blackrock.com/corporate/compliance/terms-and-conditions), which
the iShares page links, say you may not "Use any robot, spider, intelligent agent, other
automatic device, or manual process to search, monitor or copy this Website or the reports,
data, information ... without BlackRock's permission, provided that generally available
third-party web browsers may be used without such permission". The CSV footer adds: "Such
content is solely for your personal, non-commercial use. Accordingly, you may not copy,
distribute, modify, post, frame or deep link this content." An adapter needs BlackRock's
written permission. This note's three fetches were a one-off evaluation and are not repeated.

**State Street SPDR.** The SPY page
(`/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy`, 301 → 200) links three
per-ticker workbooks: `navhist-us-en-spy.xlsx`, `holdings-daily-us-en-spy.xlsx` and
`pdhist-us-en-spy.xlsx`. <https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-spy.xlsx>
returned HTTP 200: 280 KB, `last-modified: Fri, 18 Dec 2026 06:00 GMT`, one sheet with the
columns Date, NAV, Shares Outstanding and Total Net Assets, one row per trading day from
December 2003 to the day before the fetch. The day-to-day change in shares outstanding times
NAV gives a daily implied creation or redemption figure; no values are reproduced here (the
workbook's own terms, below).

**Terms.** The workbook's footer says: "The whole or any part of this work may not be
reproduced, copied or transmitted or any of its contents disclosed to third parties without
SSGA's express written consent." The site's terms link is injected by JavaScript and missing
from the HTML sitemap. robots.txt disallows `/disclaimers/`, so the terms were not read. The
same URL pattern for the XL* sector funds was not checked.

**SEC N-PORT (regulatory source).** Blocked here: `www.sec.gov/robots.txt` returned 403 to
`curl/8.3.0`. Everything below is working knowledge, not verified this round:
- Form N-PORT Part B Item B.6 reports, for each of the three months in a filing, the dollar
  totals of shares sold, shares issued for reinvested distributions, and shares redeemed. For
  an ETF those are creations and redemptions at NAV, from the regulator.
- SEC's DERA publishes the public parts as quarterly bulk "Form N-PORT data sets".
- Only the third month of each fiscal quarter becomes public, 60 days after month end, so the
  flows are 2–5 months old. The 2024 amendment for monthly public filing has had its compliance
  date moved.
- SEC content is US government work.

Sova already sends a declared EDGAR User-Agent (`edgar_user_agent` in `backend/sova/config.py`,
lesson 0005). An N-PORT adapter would reuse it, so the owner would not need to decide anything
new about contact details. This agent did not use it.

**What the map could draw honestly.** Issuer data would allow daily arcs "US-listed ETF →
country" for each country fund, labelled with ticker and date ("EWJ · net creations ·
2026-12-18 · $m"), with a 20-session sum. They would be a small, labelled slice of
cross-border flows. N-PORT would allow the same arcs monthly, labelled with the month and how
old the data is. Sector funds belong in a sector-rotation panel, not on the map.

## Recommendation

1. **TIC: build it.** It is the smallest and cleanest of the three: public domain, plain HTTP
   200, two text files a month with stable machine column names, and no redistribution limit.
   It gives the map a monthly "US ↔ country" layer with custody centres tagged. Effort S: one
   adapter plus the `flows` table §9 already plans. Check it against Treasury's press release
   (Grand Total and five countries) for two consecutive releases before the layer is shown.
2. **ETF implied flows: no adapter on issuer sites.** iShares, which runs the country funds,
   bans automated access. SSGA's consent clause covers showing the data to family viewers (P6)
   and any hosted plan. If the owner wants ETF flows, the clean route is N-PORT. It needs a
   verification pass first: the fields, the lag, and a check of the declared User-Agent.
   Written permission from BlackRock or SSGA is the other route, and only the owner can ask.
3. **India FPI/DII: no adapter now.** NSE and NSDL both refused an honest client, and SEBI's
   page is frozen. CDSL is the only official daily host left, and its robots.txt excludes AI
   agents by name. Sova's fetcher is not one, but it feeds Sova's LLM agents, so a test there
   is only for the owner to decide after reading CDSL's terms; this note does not recommend
   it. The other option is a manual import of a CSV the owner downloads in a browser. Either
   way it is an India-only daily layer with no origin countries.

Which, if any, should get an adapter: (a) TIC SLT Tables 1 and 2, monthly by country
(recommended); (b) SEC N-PORT fund flows for the country ETFs, after a verification pass
(quarterly, 2–5 months old); (c) after reading CDSL's terms (its robots.txt excludes AI
agents, and Sova's fetcher feeds LLM agents), a one-off owner-run test of CDSL's daily FPI page,
becoming a daily India-only layer if the terms allow it and the page answers; or (d) none?

## Not verified

- **NSE:** the page's exact fields and publication time.
- **NSDL:**
  - its daily and fortnightly report layouts;
  - whether it publishes FPI assets under custody by country of domicile;
  - its terms, and NSE's.
- **CDSL:** whether its FPI page answers a non-AI plain client.
- **TIC:** the release calendar and how revisions work; Table 2's columns.
- **iShares and SSGA:**
  - whether iShares offers a daily SO/NAV history file;
  - SSGA's website terms;
  - the XL* workbook URLs;
  - whether reported SO lags orders by one session for these funds.
- **N-PORT:** every claim in §3.
