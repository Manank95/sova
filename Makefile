# fin-claude developer entrypoints. Requires: docker, uv, node 22 + corepack(pnpm).

.PHONY: up down db-up migrate api worker dash test lint ollama-up ollama-pull

up:            ## build and start db + api + worker
	docker compose up -d --build db api worker

down:
	docker compose down

db-up:         ## start only Postgres (pgvector) on :5433
	docker compose up -d db

migrate:
	cd backend && uv run alembic upgrade head

api:           ## dev API with reload on :8000
	cd backend && uv run uvicorn finclaude.api.main:app --reload --port 8000

worker:
	cd backend && uv run python -m finclaude.worker.main

dash:          ## dashboard dev server on :5173 (proxies to :8000)
	cd dashboard && pnpm dev

test:          ## requires the DB (integration tests fail loudly if it's down)
	cd backend && FINCLAUDE_REQUIRE_DB=1 uv run pytest -q

lint:
	cd backend && uv run ruff check finclaude tests

ollama-up:     ## local LLM via Docker (native binary breaks on old glibc)
	docker compose --profile llm up -d ollama

ollama-pull:   ## pull default chat + embedding models into the ollama container
	docker compose exec ollama ollama pull qwen3:8b
	docker compose exec ollama ollama pull nomic-embed-text
