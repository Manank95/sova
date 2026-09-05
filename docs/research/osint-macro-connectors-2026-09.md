# OSINT, macro, and broker connector evaluation — 2026-09-05

Scope: the owner asked whether FinceptTerminal's connector catalogue (IMF, World
Bank, DBnomics, AkShare, maritime/satellite, geopolitical feeds) adds value, and
whether Public.com's API belongs in the broker plan. Items marked **(agent)**
were verified live by the research agent this round; items marked **(verify)**
are from working knowledge and need a check at adoption time. A dedicated agent
report on the remaining items was still running at write time; if
`fincept-connectors-public-osint-2026-09.md` appears alongside this file it
supersedes the (verify) rows.

## A. Macro data connectors (Fincept catalogue)

| Source | What | Key? | Verdict |
|---|---|---|---|
| IMF Data (DataMapper / SDMX) | WEO forecasts, BoP, fiscal, IFS | none (verify) | ADOPT-P2 as a MarketDataSource for slow macro series (`IMF:` prefix); quarterly/annual, so P2 context not P1 ingestion |
| World Bank API | WDI indicators, commodity price "Pink Sheet" | none (verify) | ADOPT-P2 — Pink Sheet monthly commodity prices are a clean crude/metals/agri baseline |
| DBnomics | aggregator of 80+ statistical providers (ECB, Eurostat, BIS, OECD, national stats) | none (verify) | ADOPT-P2 — one adapter covers Eurostat/OECD/BIS; prefer it over writing per-agency adapters |
| AkShare | Chinese-market data library (A-shares, futures, macro), scraping-based | none | SKIP for now — MIT but scraping-based and China-centric; revisit only if a China strategy is added (LATER) |
| FRED / EIA | already adopted P1 | have | — |

## B. Maritime and satellite (crude/commodity thesis)

| Source | What | Key? | Verdict |
|---|---|---|---|
| AISStream.io | free AIS websocket (vessel positions) | free key (verify) | ADOPT-P2 experiment: tanker counts in Hormuz/Malacca/Bab-el-Mandeb bounding boxes as a derived signal; hobby-grade coverage (terrestrial receivers), so treat as directional |
| Global Fishing Watch API | vessel tracks/events, research licence | free key (verify) | LATER — fishing-oriented; some tanker "loitering" events, marginal |
| MarineTraffic / Kpler / Vortexa | commercial tanker analytics | paid ($$$) | SKIP at this budget; this is what the pros pay for |
| NASA FIRMS | active fires (refinery/pipeline incidents, wildfires) | free key (verify) | LATER-P2 — cheap corroboration for energy-infrastructure events |
| Copernicus / Sentinel Hub | satellite imagery | free tier (verify) | LATER — floating-storage estimation is a research project, not a P2 feature |
| Shadowbroker (AGPL) | aggregates many of the above on a map | self-host | MINE catalogue / optional sidecar (unchanged from prior round) |

## C. Geopolitical and policy feeds beyond GDELT

| Source | What | Key? | Verdict |
|---|---|---|---|
| ACLED | curated conflict events | free non-commercial key (verify) | ADOPT-P2 — higher precision than GDELT for conflict; weekly cadence fits our horizons |
| UCDP | conflict datasets/API | none (verify) | LATER — annual/monthly; background context |
| ReliefWeb API | humanitarian reports | none (verify) | LATER — low market relevance |
| Polymarket (Gamma/CLOB read APIs) | event probabilities | none for reads (verify) | ADOPT-P2 as a **calibration reference**: market-implied probabilities to compare against our pre-registered confidences |
| Kalshi | regulated event contracts | account + RSA-signed API key **(agent)**: token-bucket limits, Basic tier 200 read/100 write per second; official `kalshi_python_sync` SDK | LATER — same calibration use; needs an account, US-only |
| OpenSanctions | 460+ sanctions/PEP lists aggregated **(agent)**: CC BY-NC data, €0.10/query API, self-host option | none for bulk data (non-commercial) | ADOPT-P2 for sanctions-event entity resolution; bulk dataset, not the paid API |
| OFAC SDN list | US sanctions | none | covered by OpenSanctions |
| UN Comtrade | trade flows | free tier key (verify) | LATER — monthly/annual, chain-validation use |

## D. Public.com API (owner holds keys)

Verified from public docs **(agent)**: real brokerage API at `https://api.public.com`
— secret key exchanged for a short-lived JWT (`POST /userapiauthservice/personal/access-tokens`,
`validityInMinutes`), then `Authorization: Bearer`; endpoints for accounts,
portfolio, history, **tax lots**, instruments incl. bonds/treasuries, quotes,
option chains + greeks, bars (`/userapigateway/historicdata/{EQUITY|CRYPTO|OPTION|INDEX}/{symbol}/{period}`
— period buckets, no start/end), preflight/place/replace/cancel incl. multi-leg.
Official Python SDK `publicdotcom-py` (Apache-2.0, v0.1.x, sync + async, polling
not websockets). **No sandbox/paper environment is documented**, no published
rate limits.

Verdict: **LATER (P7 live broker candidate for US equities/options/crypto/treasuries)**, not a
P3 paper broker — without a sandbox every call would be real-money, which the
live gate forbids. Alpaca stays the P3 paper broker (its paper environment also
supports options, levels 0–3, verified **(agent)**). The market-data stub stays
unwired because period-bucket bars can't honour `get_bars(start, end)`.

## Accounts/keys to add, ranked by value

1. ACLED (free non-commercial) — best precision upgrade for conflict events. (verify terms)
2. AISStream.io (free) — the only cheap live maritime signal.
3. NASA FIRMS (free) — infrastructure-incident corroboration.
4. UN Comtrade (free tier) — later, chain validation.
None of IMF / World Bank / DBnomics / OpenSanctions bulk / Polymarket reads need a key (verify).

## Top 3

1. DBnomics + World Bank Pink Sheet as one macro adapter family in P2.
2. Polymarket probabilities as an external calibration reference for the prediction ledger.
3. AISStream chokepoint tanker counts as the first genuinely OSINT-derived crude signal.
