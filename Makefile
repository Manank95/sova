# sova developer entrypoints. Requires: docker, uv, node 22 + corepack(pnpm).

.PHONY: up down db-up migrate api worker dash test lint ollama-up ollama-pull check-sources check-llm seed ingest triage-smoke

up:            ## build and start db + api + worker
	@mkdir -p data private/strategies  # docker would make a missing mount root's own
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

intraday-run:  ## one on_bar dispatch over today's intraday bars: make intraday-run STRATEGY=<key> [NOW=ISO] [DRY=1]
	cd backend && uv run sova intraday run $(STRATEGY) $(if $(NOW),--now $(NOW),) $(if $(DRY),--dry-run,)

intraday-flatten: ## force flat-by / leveraged max-holding closes: make intraday-flatten [STRATEGY=<key>] [NOW=ISO]
	cd backend && uv run sova intraday flatten $(STRATEGY) $(if $(NOW),--now $(NOW),)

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
# Two terminals running worker-up or dash-build take turns instead of writing over each other.
ONE_AT_A_TIME := flock data/build.lock

worker-up:      ## build + start the worker container as $$(id -u):$$(id -g) (restart: unless-stopped; .env + ~/.aws:ro mounted); clears the pause sentinel
	@rm -f $(WORKER_PAUSE_FILE)
	@mkdir -p data private/strategies  # docker would make a missing mount root's own
	$(ONE_AT_A_TIME) docker compose up -d --build worker

worker-down:    ## stop the worker container (stays stopped across reboots until worker-up) and pause the watchdog
	docker compose stop worker
	@mkdir -p data && touch $(WORKER_PAUSE_FILE) && echo "watchdog paused ($(WORKER_PAUSE_FILE)); make worker-up resumes"

worker-pause:   ## create data/worker.paused: the cron watchdog starts/restarts nothing until worker-resume (does not stop a running worker)
	@mkdir -p data && touch $(WORKER_PAUSE_FILE) && echo "watchdog paused ($(WORKER_PAUSE_FILE))"

worker-resume:  ## remove data/worker.paused so the cron watchdog supervises again
	@rm -f $(WORKER_PAUSE_FILE) && echo "watchdog resumed"

worker-restart: ## pick up .env changes (cadence, budget, model id) without a rebuild
	@mkdir -p data private/strategies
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

# --- Forecast baseline (the TimesFM sidecar and its ml-* targets were removed 2026-12-05; docs/operations.md) ---
.PHONY: forecast-run forecast-show forecast-compare

forecast-run:  ## register the persistence-baseline forecasts as predictions: make forecast-run [SYMBOLS=SPY,QQQ] [HORIZON=5] [REFRESH=1] [DRY=1]
	cd backend && uv run sova forecast run $(if $(SYMBOLS),--symbols $(SYMBOLS),) $(if $(HORIZON),--horizon $(HORIZON),) $(if $(REFRESH),--refresh,) $(if $(DRY),--dry-run,)

forecast-show: ## recent forecast predictions and outcomes for one symbol: make forecast-show SYMBOL=SPY
	cd backend && uv run sova forecast show $(SYMBOL)

forecast-compare: ## stored TimesFM rows (sidecar removed 2026-12-05) vs persistence null like for like (3-way Brier, CRPS, coverage, paired diff, gate) + open rows labelled unscored: make forecast-compare [DAYS=30] [SYMBOLS=SPY,QQQ]
	cd backend && uv run sova forecast compare $(if $(DAYS),--days $(DAYS),) $(if $(SYMBOLS),--symbols $(SYMBOLS),)

# --- Model routing (docs/operations.md "Changing the model per agent") ---
agents-list:    ## which model each agent calls right now, where it comes from, runs + spend 30d: make agents-list [ALL=1] [DAYS=30]
	cd backend && uv run sova agents list $(if $(ALL),--all,) $(if $(DAYS),--days $(DAYS),)

agents-set-model: ## pin one agent's model (or 'default' to clear): make agents-set-model AGENT=research.synthesizer MODEL=us.anthropic.claude-haiku-5-5
	cd backend && uv run sova agents set-model $(AGENT) $(MODEL)

# --- Operator entrypoints: one terminal runs everything (docs/operations.md "Two ways to run") ---
.PHONY: install-cli dash-build gateway setup doctor

install-cli:    ## symlink scripts/sova into ~/.local/bin so `sova <cmd>` works from any directory
	@mkdir -p "$(HOME)/.local/bin" && ln -sfn "$(CURDIR)/scripts/sova" "$(HOME)/.local/bin/sova" \
	  && echo "installed $(HOME)/.local/bin/sova -> $(CURDIR)/scripts/sova"
	@case ":$$PATH:" in *":$(HOME)/.local/bin:"*) echo "ok: ~/.local/bin is on PATH; try: cd /tmp && sova doctor" ;; \
	  *) echo "NOTE: $(HOME)/.local/bin is not on PATH. Add to your shell rc:  export PATH=\"\$$HOME/.local/bin:\$$PATH\"" ;; esac

dash-build:     ## build the dashboard bundle (dashboard/dist) that `sova gateway` serves on its port
	@mkdir -p data
	$(ONE_AT_A_TIME) sh -c "cd dashboard && pnpm install --frozen-lockfile && pnpm build"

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
	@echo "== pinned containers (edit by hand) =="; grep -nE '^FROM' backend/Dockerfile; grep -nE 'image:' compose.yaml

macro-event:   ## on-demand macro-event SOP: make macro-event EVENT="what happened" [SYMBOLS=A,B] [TERMS=t1,t2] [DRY=1] [MAX_CALLS=4]
	cd backend && uv run sova macro-event run --event "$(EVENT)" $(if $(SYMBOLS),--symbols $(SYMBOLS),) $(if $(TERMS),--terms $(TERMS),) $(if $(MAX_CALLS),--max-calls $(MAX_CALLS),) $(if $(DRY),--dry-run,)

macro-event-list: ## stored macro-event reports, newest first
	cd backend && uv run sova macro-event list

bars-audit:    ## close-to-close jumps that look like unadjusted splits: make bars-audit [DAYS=150]
	cd backend && uv run sova bars-audit $(if $(DAYS),--days $(DAYS),)

.PHONY: api-types
api-types:     ## regenerate dashboard/src/api/schema.d.ts from the API's OpenAPI schema (no server needed); a renamed field then fails the dashboard's tsc
	cd backend && uv run python -c "import json; from sova.api.main import app; print(json.dumps(app.openapi()))" > /tmp/sova-openapi.json
	cd dashboard && OPENAPI=/tmp/sova-openapi.json pnpm api-types

.PHONY: dashboard-shots
dashboard-shots:     ## screenshots of a running dashboard into /tmp/sova-shots (Chromium runs in the Playwright image; BASE=http://127.0.0.1:8000)
	mkdir -p /tmp/sova-shots
	docker run --rm --network host --ipc=host -v /tmp/sova-shots:/out -v $(CURDIR)/dashboard/scripts/shots.mjs:/work/shots.mjs:ro mcr.microsoft.com/playwright:v1.49.1-noble sh -c 'mkdir -p /tmp/w && cd /tmp/w && npm init -y >/dev/null && npm i playwright@1.49.1 >/dev/null 2>&1 && cp /work/shots.mjs . && node shots.mjs $(or $(BASE),http://127.0.0.1:8000) /out'

.PHONY: ui-skills
ui-skills:      ## have the design skills named in CLAUDE.md changed upstream since the commit pinned there? (reads only)
	@scripts/ui-skills

.PHONY: dash-check
dash-check:     ## every dashboard gate: types + build, tests, contrast of all palettes, token lint, first-load size budget
	cd dashboard && pnpm build && pnpm test && pnpm check:contrast && pnpm check:tokens && pnpm size

.PHONY: dashboard-shots-image dashboard-shots-offline
dashboard-shots-image:   ## build the screenshot image once (docker/playwright: Playwright 1.49.1 with its npm package baked in); later shot runs need no registry
	docker build -t sova-shots:1.49.1 docker/playwright

dashboard-shots-offline: ## dashboard-shots from the local image (make dashboard-shots-image first), no registry access: BASE=http://127.0.0.1:8000 [ONLY=m6-]
	mkdir -p /tmp/sova-shots
	docker run --rm --network host --ipc=host -v /tmp/sova-shots:/out -v $(CURDIR)/dashboard/scripts/shots.mjs:/work/shots.mjs:ro sova-shots:1.49.1 node /work/shots.mjs $(or $(BASE),http://127.0.0.1:8000) /out $(ONLY)

# --- Host gateway supervision (P5 M7): cron watchdog, like the worker's (docs/operations.md) ---
.PHONY: service-install service-remove service-status gateway-pause gateway-resume
service-install: ## cron */5 + @reboot: starts `sova gateway --host 127.0.0.1` when none is running; honours data/gateway.paused; log data/gateway.log (DRY=1 prints the crontab, writes nothing)
	cd backend && uv run sova service install $(if $(DRY),--dry-run,)

service-remove:  ## remove the gateway watchdog's crontab lines (a running gateway is not stopped)
	cd backend && uv run sova service remove $(if $(DRY),--dry-run,)

service-status:  ## is the gateway watchdog installed, paused, and is a gateway running
	cd backend && uv run sova service status

gateway-pause:   ## create data/gateway.paused: the watchdog starts nothing until gateway-resume
	cd backend && uv run sova service pause

gateway-resume:  ## remove data/gateway.paused so the watchdog supervises the gateway again
	cd backend && uv run sova service resume

# --- private strategies: their own repository, cloned at private/ (docs/strategy-folders.md) ---
.PHONY: strategies-pull test-private
strategies-pull: ## clone or update your private strategies: SOVA_STRATEGY_REPO in .env, into private/
	@repo=$$(sed -n 's/^SOVA_STRATEGY_REPO=//p' .env 2>/dev/null | tail -1); \
	ssh=$$(git config core.sshCommand); name=$$(git config user.name); mail=$$(git config user.email); \
	if [ -d private/.git ]; then git -C private pull --ff-only; \
	elif [ -z "$$repo" ]; then echo "Set SOVA_STRATEGY_REPO in .env first."; exit 1; \
	else rmdir private/strategies 2>/dev/null; \
	  git clone $${ssh:+-c "core.sshCommand=$$ssh"} $${name:+-c "user.name=$$name"} \
	    $${mail:+-c "user.email=$$mail"} "$$repo" private; fi
	@echo "To use them: make worker-restart, and restart sova gateway."

test-private:  ## the private strategies' own tests (needs the DB)
	cd backend && uv run ruff check --config pyproject.toml ../private
	cd backend && SOVA_REQUIRE_DB=1 uv run pytest -q -c pyproject.toml -p tests.conftest ../private/tests

-include private/commands.mk
