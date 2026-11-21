# sova developer entrypoints. Requires: docker, uv, node 22 + corepack(pnpm).

.PHONY: up down db-up migrate api worker dash test lint ollama-up ollama-pull check-sources check-llm seed ingest triage-smoke

up:            ## build and start db + api + worker
	docker compose up -d --build db api worker

down:
	docker compose down

db-up:         ## start only Postgres (pgvector) on :5433
	docker compose up -d db

migrate:
	cd backend && uv run alembic upgrade head

api:           ## dev API with reload, bound to SOVA_API_HOST:SOVA_API_PORT (default 127.0.0.1:8000)
	cd backend && uv run sova api --reload

worker:
	cd backend && uv run python -m sova.worker.main

dash:          ## dashboard dev server on :5173 (proxies to :8000)
	cd dashboard && pnpm dev

test:          ## requires the DB (integration tests fail loudly if it's down)
	cd backend && SOVA_REQUIRE_DB=1 uv run pytest -q

lint:           ## ruff + alembic check (every ORM model must be registered on Base.metadata)
	cd backend && uv run ruff check sova tests && uv run alembic check

ollama-up:     ## local LLM via Docker (native binary breaks on old glibc)
	docker compose --profile llm up -d ollama

ollama-pull:   ## pull default chat + embedding models into the ollama container
	docker compose exec ollama ollama pull qwen3:8b
	docker compose exec ollama ollama pull mxbai-embed-large

# --- Sova CLI shortcuts (run from anywhere; .env is read from the repo root) ---
check-sources: ## probe every configured data/news source (OK / SKIP / FAIL)
	cd backend && uv run sova check-sources

check-llm:     ## one tiny Bedrock (or configured LLM) chat + embedding call
	cd backend && uv run sova check-llm

seed:          ## load/refresh the domain seed pack (sources, instruments, entities, skills)
	cd backend && uv run sova seed

ingest:        ## pull news from all configured sources into the graph
	cd backend && uv run sova ingest --hours 48

triage-smoke:  ## LLM-triage 10 untriaged events with the configured provider (costs cents)
	cd backend && uv run sova triage --limit 10

swarm-smoke:   ## run ONE queued research swarm (event.triaged) on the configured LLM (~$0.14 w/ caching)
	cd backend && uv run sova swarm --max 1

embed:         ## embed pending events (Titan), collapse near-duplicates, surface history
	cd backend && uv run sova embed --limit 2000

score:         ## mature + score predictions past their horizon; print calibration
	cd backend && uv run sova score

research:      ## force a swarm on one event: make research EVENT=<uuid>
	cd backend && uv run sova research $(EVENT)

broker-check:  ## probe the paper broker (Alpaca paper when keys set, else sim); read-only
	cd backend && uv run sova broker check

# --- P3 execution layer (paper only) ---
.PHONY: paper-init paper-status paper-run paper-fill backtest

paper-init:    ## create the default paper portfolio (100k, 20k reserve) + strategy rows
	cd backend && uv run sova paper init

paper-status:  ## equity, cash, positions, last decisions of the paper portfolio
	cd backend && uv run sova paper status

.PHONY: calls-report
calls-report:  ## call follower (paper learning mode): per-agent outcomes and P&L; SINCE=YYYY-MM-DD CALLS=1
	cd backend && uv run sova calls report $(if $(SINCE),--since $(SINCE),) $(if $(CALLS),--calls,)

paper-run:     ## reconcile + submit deferred, then one on_schedule tick: make paper-run STRATEGY=baseline_momentum [BROKER=alpaca_paper]
	cd backend && uv run sova paper run $(STRATEGY) --broker $(or $(BROKER),sim)

paper-fill:    ## reconcile in-flight (Alpaca) orders and submit deferred ones, no strategy tick: make paper-fill [BROKER=alpaca_paper]
	cd backend && uv run sova paper fill --broker $(or $(BROKER),sim)

backtest:      ## make backtest STRATEGY=baseline_momentum START=2025-01-01 END=2026-09-01 [UNIVERSE=SPY,QQQ]
	cd backend && uv run sova backtest $(STRATEGY) --start $(START) --end $(END) $(if $(UNIVERSE),--universe $(UNIVERSE),) $(if $(PERSIST),--persist,)

.PHONY: allocate-show allocate-review
allocate-show:   ## allocator: base/tilt/effective targets, buckets and exposure per strategy
	cd backend && uv run sova allocate show

allocate-review: ## allocator: dry-run rebalance proposal (APPLY=1 writes system allocation rows)
	cd backend && uv run sova allocate review $(if $(APPLY),--apply,)

# --- P4 owner intake + intraday (paper only) ---
.PHONY: elicit list-intake intraday-run intraday-flatten

elicit:        ## owner intake -> spec + draft row: make elicit FILE=docs/strategies/intake/x.md [PROVIDER=echo] [KEY=k]
	cd backend && uv run sova strategy elicit $(abspath $(FILE)) $(if $(PROVIDER),--provider $(PROVIDER),) $(if $(KEY),--key $(KEY),)

list-intake:   ## intake files under docs/strategies/intake/ and whether a spec exists
	cd backend && uv run sova strategy list-intake

# --- Ops / cost visibility ---
.PHONY: cost
cost:          ## LLM spend at list prices: make cost [PERIOD=today|month] [BY=agent|model|day]
	cd backend && uv run sova cost $(or $(PERIOD),today) --by $(or $(BY),agent)

promote:       ## promote a strategy to paper: make promote STRATEGY=<key> [FORCE=1] [TO=paper|paused|retired|backtest]
	cd backend && uv run sova paper promote $(STRATEGY) --to $(or $(TO),paper) $(if $(FORCE),--force,)

# --- Jev (TypeSafe) decision-model shadow trial (docs/research/jev-typesafe-2026-10.md) ---
.PHONY: decision-compare decision-shadow decision-probe

decision-compare: ## agreement + Brier-by-band between Jev shadow answers and Haiku triage: make decision-compare [DAYS=14] [BAND=0.6]
	cd backend && uv run sova decision compare --days $(or $(DAYS),14) --band $(or $(BAND),0.6)

decision-shadow: ## shadow-score triaged events with Jev now (the worker does this at :35 after each triage pass): make decision-shadow [LIMIT=20]
	cd backend && uv run sova decision shadow --limit $(or $(LIMIT),20)

decision-probe: ## one text through Jev AND the LLM adapter: make decision-probe TEXT="..." | EVENT=<uuid>
	cd backend && uv run sova decision probe $(if $(TEXT),"$(TEXT)",) $(if $(EVENT),--event $(EVENT),)

# --- Worker supervision (docs/operations.md "Start, stop, pause"): compose is primary ---
.PHONY: worker-up worker-down worker-restart worker-pause worker-resume worker-logs worker-status worker-watchdog-install worker-watchdog-remove

# The compose worker runs as YOUR uid:gid (compose.yaml `user:`), so files it writes into
# ./data are yours, not root's. Exported for every docker compose call made through make.
export SOVA_UID ?= $(shell id -u)
export SOVA_GID ?= $(shell id -g)

# data/worker.paused tells the cron watchdog (scripts/worker-watchdog.sh) to start/restart
# nothing. worker-down creates it (a stop is deliberate); worker-up removes it.
WORKER_PAUSE_FILE := data/worker.paused

worker-up:      ## build + start the worker container as $$(id -u):$$(id -g) (restart: unless-stopped; .env + ~/.aws:ro mounted); clears the pause sentinel
	@rm -f $(WORKER_PAUSE_FILE)
	docker compose up -d --build worker

worker-down:    ## stop the worker container (stays stopped across reboots until worker-up) and pause the watchdog
	docker compose stop worker
	@mkdir -p data && touch $(WORKER_PAUSE_FILE) && echo "watchdog paused ($(WORKER_PAUSE_FILE)); make worker-up resumes"

worker-pause:   ## create data/worker.paused: the cron watchdog starts/restarts nothing until worker-resume (does not stop a running worker)
	@mkdir -p data && touch $(WORKER_PAUSE_FILE) && echo "watchdog paused ($(WORKER_PAUSE_FILE))"

worker-resume:  ## remove data/worker.paused so the cron watchdog supervises again
	@rm -f $(WORKER_PAUSE_FILE) && echo "watchdog resumed"

worker-restart: ## pick up .env changes (cadence, budget, model id) without a rebuild
	docker compose up -d --force-recreate worker

worker-logs:    ## follow the worker container log (json-file, 5 x 20 MB rotation)
	docker compose logs -f --tail 200 worker

worker-status:  ## heartbeat age, next scheduled jobs, last run per job (works for container or host worker)
	cd backend && uv run sova worker status

worker-watchdog-install: ## cron */5 + @reboot: restarts an `unhealthy` compose worker, else starts `make worker` (host venv) if nothing is alive; honours data/worker.paused; log data/worker.log
	@( crontab -l 2>/dev/null | grep -v 'scripts/worker-watchdog.sh' ; \
	   echo "*/5 * * * * $(CURDIR)/scripts/worker-watchdog.sh" ; \
	   echo "@reboot $(CURDIR)/scripts/worker-watchdog.sh" ) | crontab -
	@echo "installed; crontab now:" && crontab -l | grep 'worker-watchdog.sh'

worker-watchdog-remove: ## remove the cron watchdog entries (does not stop a running worker)
	@crontab -l 2>/dev/null | grep -v 'scripts/worker-watchdog.sh' | crontab - || true
	@echo "removed; stop a host worker with: pkill -f sova.worker.main"

# This host's buildx (0.12) is older than Compose v5 requires (0.17); the classic builder
# works. Override with `make DOCKER_BUILDKIT=1 ...` on a host with a current buildx.
DOCKER_BUILDKIT ?= 0
export DOCKER_BUILDKIT

# --- Forecast sidecar: TimesFM 3.0 in Docker (non-commercial licence; 2.5 until 2026-11-02) (docs/research/deferred-for-host-limitations.md) ---
.PHONY: ml-up ml-down ml-logs ml-health forecast-run forecast-show forecast-compare

ml-up:         ## build + start the TimesFM sidecar on 127.0.0.1:8100 (first start downloads ~925 MB of weights; wait for `make ml-health`)
	# plain `docker build` first: `compose up --build` needs buildx >= 0.17 and this host's Docker 25 ships an older one
	docker build -t fin-claude-ml -f docker/ml.Dockerfile docker
	docker compose --profile ml up -d --no-build ml

ml-down:       ## stop the sidecar (weights stay in the timesfm_weights volume)
	docker compose --profile ml stop ml

ml-logs:       ## follow the sidecar log (load time, per-request timings)
	docker compose --profile ml logs -f --tail 100 ml

ml-health:     ## sidecar /health (exit 1 while loading or down)
	cd backend && uv run sova forecast health

forecast-run:  ## register TimesFM + persistence forecasts as predictions: make forecast-run [SYMBOLS=SPY,QQQ] [HORIZON=5] [PROVIDER=timesfm|persistence|both] [REFRESH=1] [DRY=1]
	cd backend && uv run sova forecast run $(if $(SYMBOLS),--symbols $(SYMBOLS),) $(if $(HORIZON),--horizon $(HORIZON),) $(if $(PROVIDER),--provider $(PROVIDER),) $(if $(REFRESH),--refresh,) $(if $(DRY),--dry-run,)

forecast-show: ## recent forecast predictions and outcomes for one symbol: make forecast-show SYMBOL=SPY
	cd backend && uv run sova forecast show $(SYMBOL)

forecast-compare: ## TimesFM vs persistence null like for like (3-way Brier, CRPS, coverage, paired diff, gate) + open rows labelled unscored: make forecast-compare [DAYS=30] [SYMBOLS=SPY,QQQ]
	cd backend && uv run sova forecast compare $(if $(DAYS),--days $(DAYS),) $(if $(SYMBOLS),--symbols $(SYMBOLS),)

# --- Model routing (docs/operations.md "Changing the model per agent") ---
agents-list:    ## which model each agent calls right now, where it comes from, runs + spend 30d: make agents-list [ALL=1] [DAYS=30]
	cd backend && uv run sova agents list $(if $(ALL),--all,) $(if $(DAYS),--days $(DAYS),)

# --- Operator entrypoints: one terminal runs everything (docs/operations.md "Two ways to run") ---
.PHONY: install-cli dash-build gateway setup doctor

install-cli:    ## symlink scripts/sova into ~/.local/bin so `sova <cmd>` works from any directory
	@mkdir -p "$(HOME)/.local/bin" && ln -sfn "$(CURDIR)/scripts/sova" "$(HOME)/.local/bin/sova" \
	  && echo "installed $(HOME)/.local/bin/sova -> $(CURDIR)/scripts/sova"
	@case ":$$PATH:" in *":$(HOME)/.local/bin:"*) echo "ok: ~/.local/bin is on PATH; try: cd /tmp && sova doctor" ;; \
	  *) echo "NOTE: $(HOME)/.local/bin is not on PATH. Add to your shell rc:  export PATH=\"\$$HOME/.local/bin:\$$PATH\"" ;; esac

dash-build:     ## build the dashboard bundle (dashboard/dist) that `sova gateway` serves on its port
	cd dashboard && pnpm install --frozen-lockfile && pnpm build

gateway:        ## API + built dashboard on http://127.0.0.1:8000 in this terminal (Ctrl-C stops it; the compose worker runs the schedule)
	cd backend && uv run sova gateway $(if $(PORT),--port $(PORT),) $(if $(DEV),--dev,)

setup:          ## first run, idempotent: tools, .env, db up, alembic, seed, check-llm, dashboard build
	cd backend && uv run sova setup $(if $(NON_INTERACTIVE),--non-interactive,)

doctor:         ## verify the install (OK/WARN/FAIL table, exit 1 on FAIL): make doctor [LLM=1]
	cd backend && uv run sova doctor $(if $(LLM),--llm,)

.PHONY: deps-outdated
deps-outdated:  ## list outdated Python (uv) and dashboard (pnpm) packages + pinned container versions to review by hand
	@echo "== python (backend) =="; cd backend && uv pip list --outdated 2>/dev/null || echo "(uv pip list --outdated unavailable)"
	@echo "== dashboard =="; cd dashboard && (pnpm outdated || true)
	@echo "== pinned containers (edit by hand) =="; grep -nE '^FROM|timesfm\[torch\]==' docker/*.Dockerfile; grep -nE 'image:' compose.yaml

macro-event:   ## on-demand macro-event SOP: make macro-event EVENT="what happened" [SYMBOLS=A,B] [TERMS=t1,t2] [DRY=1] [MAX_CALLS=4]
	cd backend && uv run sova macro-event run --event "$(EVENT)" $(if $(SYMBOLS),--symbols $(SYMBOLS),) $(if $(TERMS),--terms $(TERMS),) $(if $(MAX_CALLS),--max-calls $(MAX_CALLS),) $(if $(DRY),--dry-run,)

macro-event-list: ## stored macro-event reports, newest first
	cd backend && uv run sova macro-event list

bars-audit:    ## close-to-close jumps that look like unadjusted splits: make bars-audit [DAYS=150]
	cd backend && uv run sova bars-audit $(if $(DAYS),--days $(DAYS),)
