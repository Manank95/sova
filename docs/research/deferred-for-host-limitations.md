# Items parked because of the dev host, and how to unpark them (2026-10-11)

The dev host is Amazon Linux 2 userland: **glibc 2.26, GCC 7.3.1, no Rust toolchain**.
Modern Python wheels target `manylinux_2_28`–`2_35`, so anything with a compiled core
either needs a pinned older wheel or a container. Everything below runs fine in a
`python:3.12-slim` (Debian 13, glibc 2.41) container on this same machine — Docker is
already installed and the database already runs in it. **Recommendation: do not
replace the host; move the ML/forecast workloads into a compose sidecar now and move
the whole stack into containers when it is deployed (Phase 6).** Upgrading the host OS
only helps if it also brings glibc ≥ 2.34 and a Rust toolchain.

| Item | Why it matters | What blocked it here | Status | Unpark path |
|---|---|---|---|---|
| **TimesFM 2.5** (Google, 200M, Apache-2.0) | Zero-shot probabilistic forecasts (quantile bands) for daily bars — the `ForecastProvider` port; calibration-gated input to swarms/strategies and a null baseline for the scorer | needs current `torch`; the last torch wheel that installs on glibc 2.26 is 2.6.0 from the CPU index; `timesfm==2.0.2` wants newer; 925 MB weights | **DONE via sidecar (2026-10-31)**: compose profile `ml` (`docker/ml.Dockerfile`, `docker/ml/app.py`, `make ml-up`), `sova/providers/forecast/` (`TimesFMHTTPProvider`, `PersistenceProvider`), `intelligence/forecast_agent.py`, job `forecast.daily` 22:40 UTC Mon–Fri registering `forecast.timesfm` and `forecast.persistence` predictions that the scorer grades (docs/operations.md "Forecast sidecar") | Measured here: image 970 MB (`torch 2.14.1+cpu`, `timesfm 2.0.2`); weights 925 MB fetched in 4.4 s (hf-xet) into the `timesfm_weights` volume; cold load 10.7 s + 0.7 s warm-up; 9 daily series × 5 steps in 1.5 s (≈170 ms/series, 4 threads, batch 8), 2 series 0.85 s; RSS ≈1.3 GiB idle and after inference (limit 4 GiB); $0. Live 2026-10-31: SPY up 0.56, BTC-USD down 0.56 vs the null's neutral 0.27 / 0.09. Still **do not** use timesfm 3.x. |
| **Kronos** (MIT, K-line foundation model) | Candle-sequence model, Chinese-market trained; the plan listed it with TimesFM | not the host: 208 open issues, unmaintained since 2025, two reproducibility reports show mini/small below naive baselines after costs | DEFERRED on evidence, not limits | Same sidecar can host it for an A/B against TimesFM and persistence; adopt only if it beats the null on our retrodiction set. |
| **nautilus_trader** | Event-driven backtester with realistic fills, bracket/trailing orders, L2 books; live adapters (IB, crypto) | wheels are `manylinux_2_34/2_35`; sdist needs Rust and pyarrow ≥ 25 (also no wheel); plus no Alpaca/India adapters and 12–52 breaking changes per release | FALLBACK (docs/research/nautilus-spike-2026-09.md) | Docker cross-check runner already designed (`sova backtest --engine nautilus`); re-evaluate when 2.0 is GA + two minors and an adapter we would use exists. |
| **Ollama (local LLM)** | $0 local fallback provider | native binary needs GLIBC 2.27 | DONE via Docker (`make ollama-up`) | Nothing — already the pattern. |
| **numpy ≥ 2.3 / pandas ≥ 2.4** | Current scientific stack | no `manylinux_2_26` wheels | pinned (`[tool.uv] constraint-dependencies`) | Pins drop automatically inside containers; keep them for the host venv. |
| **pyarrow ≥ 25** (parquet, nautilus dep) | Columnar bars/features store, faster backtests | no glibc-2.26 wheel, source build needs cmake/Rust toolchain | avoided (Postgres holds bars) | Container only; not needed until a features store exists. |
| **vectorbt** (fast vectorised screening) | Parameter sweeps in seconds | licence (Commons Clause), not the host | not adopted | Thin loop sweeps are fine at our scale; revisit if sweeps exceed minutes. |
| **QuantConnect Lean, OpenBB, IBKR TWS** | Heavy frameworks / provider catalogues / live broker | cost, AGPL isolation, account friction — not the host | LATER | Sidecar/containers if ever needed. |
| **Playwright-driven browsing** | Owner-approved "internet use" for agents beyond APIs | host MCP timeouts; also a scraping-policy question | not used | Prefer official APIs/RSS; if browsing is ever needed, run a headless browser in a container with an allowlist. |

## Concrete next step (when you want TimesFM)

**Done 2026-10-31** exactly along these lines (kept below as the record). Two host wrinkles
worth knowing: `docker compose up --build` needs buildx ≥ 0.17 and this Docker 25 install has an
older one, so `make ml-up` runs a plain `docker build` first and then `compose up --no-build`;
and the sidecar is published on `127.0.0.1:8100` only — the compose worker must reach it as
`http://ml:8000`, not the loopback URL in `.env`. Kronos can reuse the same sidecar when (if)
its evidence improves.

1. `compose.yaml`: add service `ml` (profile `ml`): image built from `docker/ml.Dockerfile`
   (`python:3.12-slim`, `torch` CPU wheel, `timesfm==2.0.2`, FastAPI), weights in a named
   volume, `restart: unless-stopped`, port 8100 on localhost only.
2. `sova/providers/forecast/base.py` (`ForecastProvider.forecast(series, horizon) ->
   quantiles`) with `timesfm_http.py` and a `persistence.py` null; settings
   `SOVA_FORECAST_URL`.
3. Scorer/retrodiction: register TimesFM's median direction as its own agent so it earns
   (or loses) weight exactly like the LLM roles. Only then let strategies read it.
Estimated effort: one workstream, ~1 day; no host changes.
