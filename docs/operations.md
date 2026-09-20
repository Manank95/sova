# Operating Sova (owner runbook)

Everything here assumes the dev host. Times are UTC unless marked ET/IST.
Only one thing must be up for any command to work: the Postgres container
(`make db-up`; it now restarts itself after a host reboot). The API and the
dashboard are optional viewers. All CLIs talk to the database directly.

## What runs when (only if `make worker` is running)

| UTC | Job | Manual equivalent |
|---|---|---|
| every 15 min | news/OSINT ingest | `make ingest` (`sova ingest --hours N`) |
| :10 / :40 | LLM triage of new events (≤60/run) | `sova triage --limit N` |
| :20 / :50 | embeddings, duplicate collapse, history links | `make embed` |
| :25 hourly | research swarms, ≤3 per tick | `make swarm-smoke` / `sova swarm --max N` |
| 05 past every 4 h | crypto + forex hourly bars | `sova bars <symbol> --timeframe 1h` |
| 10:15 Mon–Fri | India daily bars (after NSE close) | `sova bars <symbol>` |
| 14:35 Mon–Fri | `paper.fill`: reconcile broker fills, submit deferred orders at the open | `sova paper fill` |
| 21:15 Mon–Fri | US daily bars | `sova bars <symbol>` (paper run/score also backfill on demand) |
| 21:30 Mon–Fri | `paper.run`: one strategy tick for every strategy in `paper` status | `make paper-run STRATEGY=<key>` |
| 23:00 daily | score matured predictions, calibration | `make score` |

Nothing is installed in the OS crontab. If the worker is not running, nothing
happens until you run a command.

## Start, stop, pause

- Start the worker in the background: `nohup make worker > worker.log 2>&1 &`
  (or in tmux, or `docker compose up -d worker`).
- Stop it: `pkill -f sova.worker.main` (or `docker compose stop worker`). Pausing
  for days = just this. Leave the database running; nothing else is scheduled.
- Stop everything: `make down` (data persists in the Docker volume).
- Check what is running: `ps -ef | grep sova.worker`, `docker ps`.

## A manual day (if you do not run the worker)

Weekday, US pre-market (≈ 12:00–13:00 UTC / 08:00–09:00 ET):
1. `make ingest` (last 24 h by default; use `sova ingest --hours 72` after a gap)
2. `sova triage --limit 100` (≈ $0.25) → `make embed` → `make swarm-smoke` once or
   twice (≈ $0.14 each; the queue keeps the rest for later)
3. After the open (13:35 UTC): `sova paper fill` (submits yesterday's deferred orders)

Weekday, after the US close (≥ 21:15 UTC / 17:15 ET):
1. `make ingest`, triage, embed as above (news is latency-tolerant; once a day is fine)
2. `make paper-run STRATEGY=<key>` for each strategy in `paper` status
3. `make score`, then `make paper-status` and `make allocate-show`

India strategies (Phase 4): run their `paper-run` after 10:15 UTC.

Weekend: one ingest/triage/embed/swarm pass, `sova allocate review`, backtests
for anything you changed, and a look at docs/blockers-and-open-items.md.

## If the system is down for a week

- **Bars**: fully recoverable; yfinance history backfills on the next run.
- **Predictions**: nothing lost. Matured predictions are scored on the next `score`
  (bars are backfilled first); the 60 h grace only matters when bars are missing.
- **Swarm queue**: persists in the database; drains on resume.
- **News**: partially lost. RSS feeds only serve their latest 20–100 items; GDELT
  only its latest 15-minute file (backfill by timestamp is possible but not built);
  yfinance ticker news is latest-only. EDGAR, Massive, AlphaVantage and Marketaux
  honour a start time and recover within their quotas: run `sova ingest --hours 200`
  after the gap.
- **Paper orders**: deferred orders would execute at resume-time prices. Until
  order expiry lands (ledger B18), run `sova paper status` first and cancel stale
  decisions by hand before `paper fill`.

## Space

Today: database 32 MB (events with 1024-dim embeddings are the largest table),
about 1,000 documents+events per day of ingestion ≈ 10 MB/day ≈ 3–4 GB/year.
Intraday 5-minute bars for a handful of symbols add a few MB/month. Docker
images are the real consumer (20 GB, 8 GB reclaimable: `docker image prune`).
Alarm points: database above 5 GB or root disk above 85 % → apply a retention
rule (drop `documents.text` older than 6 months; keep claims/events/predictions).
Check: `docker exec fin-claude-db-1 psql -U sova -c "select pg_size_pretty(pg_database_size('sova'))"` and `df -h /`.
