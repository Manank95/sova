# Phase 1 source list — DRAFT for joint finalization

Status: proposed by research pass 2026-08-15. The owner adds their own
findings; we finalize together before Phase 1 ingestion build. $0 constraint
applies to every row.

## Market data (MarketDataSource adapters)

| Market | Primary | Backup |
|---|---|---|
| US equities | Alpaca Basic (free realtime IEX, 200 hist calls/min) | Tiingo (30y EOD + news), yfinance |
| India equities | yfinance `.NS`/`.BO` (delayed/EOD-grade) + official NSE/BSE EOD files | none free found — broker API decision deferred per plan |
| Crypto | Twelve Data (realtime, 800 credits/day) | Tiingo crypto, CCXT public endpoints, yfinance |
| Forex | Twelve Data (realtime) | yfinance `=X` pairs |
| Commodities/crude | yfinance futures (`CL=F`, `BZ=F`, `GC=F`) | FRED official series (`DCOILWTICO`, …) |

## News / OSINT (event ingestion)

| Source | Kind | Notes |
|---|---|---|
| GDELT 2.0 | global events DB | free, 15-min updates; likely highest-value OSINT feed |
| Curated RSS set | news | Reuters/AP/agency feeds where officially offered; finance + geopolitics + tech |
| SEC EDGAR | filings | official free API: full-text, 13F (45-day lag), Form 4 insider trades |
| Senate/House financial disclosures | politician trades | 30–45 day STOCK Act lag — slow feature, not a pillar |
| Tiingo News API | finance news | free tier, 3 months back |
| FRED | macro | rates, CPI, oil spot — official |
| EIA | energy | weekly petroleum reports — official, free API |
| Shadowbroker feed catalog | geospatial OSINT | AIS tanker flows, jet tracking; evaluate as sidecar (AGPL) |

## Paper brokers (Phase 3, listed now for completeness)
1. Alpaca paper (primary; US equities + crypto, free, no funding)
2. Tradier sandbox (adds US options)
3. Internal SimulatedBroker (India/forex/commodities — no free paper broker exists)

## Open questions for the owner
- Which RSS sources do you already trust/read daily?
- Any India data source you've found beyond NSE/BSE official files?
- Social signals (X/Reddit): free API access is limited — how important early?
