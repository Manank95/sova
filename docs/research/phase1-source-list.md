# Phase 1 source list — FINALIZED v1 (2026-08-24)

Jointly finalized with the owner. Keys live in `.env` only; blank key = source
skipped, never fatal. Latency tolerance is high by design: strategies act on
hours-to-months derived effects, so delayed data and daily API quotas are fine.

## Market data (MarketDataSource adapters)

| Market | Primary | Backup | Last resort (paper phase) |
|---|---|---|---|
| US equities | Alpaca Basic (realtime IEX) | Tiingo (30y EOD) | **yfinance** |
| India equities | yfinance `.NS`/`.BO` + official NSE/BSE EOD files | — | **yfinance** |
| Crypto | Twelve Data (realtime) | Tiingo crypto | **yfinance** |
| Forex | Twelve Data (realtime) | — | **yfinance** |
| Commodities/crude/futures | yfinance futures (`CL=F`, `BZ=F`, `GC=F`) | FRED (`DCOILWTICO`) / EIA | **yfinance** |

Owner decision: yfinance (official ranaroussi/yfinance) is the universal
fallback for every market until paper trading graduates. Throttling plan:
cache aggressively + back off + shift symbols to Massive/Alpaca first; Webshare
proxies (10 free; `SOVA_WEBSHARE_PROXIES`) are the owner-directed last resort —
noted honestly that proxy rotation deliberately circumvents Yahoo throttling
(yfinance is already unofficial). Real-money phase switches primaries to
DhanHQ (India/most assets) and Binance (crypto).

## News / OSINT (event ingestion)

| Source | Role | Key needed |
|---|---|---|
| RSS: Bloomberg, CNBC, Motley Fool, Yahoo Finance | owner-trusted general news | no |
| GDELT 2.0 | global events firehose (15-min) | no |
| SEC EDGAR | filings full-text, 13F, Form 4 | no (User-Agent only) |
| Senate/House disclosures | politician trades (30–45d lag = slow feature) | no |
| FRED | macro official | yes (have) |
| EIA | energy official | yes (have) |
| Tiingo News | finance news backbone | yes (have) |
| Marketaux | quota supplement (free: 100 req/day, 3 articles/req — verified 2026-08) | yes (have) |
| Alpha Vantage news | quota supplement (25 req/day) | yes (have) |
| Massive (ex-Polygon) news | supplement + sentiment (free on all plans, 5 calls/min, 2y history — verified 2026-08) | free key |
| yfinance ticker news | ticker-specific news (owner-verified reliable) | no |

Quota strategy: the news adapters form one NewsSource pool with per-provider
budgets; the scheduler rotates across Tiingo/Marketaux/AlphaVantage/Massive so
daily caps aggregate instead of binding.

## Social signals

X watchlist: @faststocknewss, @OracleNYSE. Verified 2026-08: X API tiers are
gone — pricing is pay-per-use credits (~$0.005 per post read, no free grant).
Polling ~10 accounts with since_id ≈ $15–30/mo, which fits the real-trading
budget. DEFER until then, with a hard spending cap when adopted; no scraper
bridges. Interim: headline flow via RSS + GDELT + marketaux + Massive.

## Paper brokers (Phase 3)

1. Alpaca paper (primary; US equities+crypto; keys in hand)
2. Tradier sandbox (adds US options; open at P3)
3. Internal SimulatedBroker (India EOD, forex, commodities)

## Real-money path (Phase 7, gated)

DhanHQ (India + most assets; owner-selected, cheap/reliable), Binance (crypto),
per-asset brokers elsewhere. ~$20–30/mo per service category budget.

Verified 2026-08: DhanHQ v2 covers NSE/BSE (equity, F&O, currency) + MCX
(commodities/crude), free trading APIs with an integrated sandbox, live
WebSocket feed (5 conns × 5,000 instruments), healthy MIT Python SDK
(`dhanhq` v2.2+, note v2.x auth breaking changes); one open item — confirm the
Data-API fee (₹0 advertised, historically ~₹499/mo) at Developer Portal signup.
Recommended integration: **OpenAlgo as a sidecar** (AGPL-3.0, very active,
36 Indian broker plugins incl. Dhan live+sandbox, unified REST/WebSocket) —
talk to it over its REST API so AGPL stays outside Sova, keep a thin direct
`dhanhq` fallback. Tickerbot.io evaluated and skipped (closed SaaS, US-only,
duplicates our data layer).
