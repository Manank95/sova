FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Mirror the repo layout (backend/ under the repo root) so sova.config.REPO_ROOT resolves
# to /app: reports and the worker heartbeat land in /app/data, which compose bind-mounts
# from ./data on the host, and a repo-root .env would be looked up at /app/.env.
WORKDIR /app/backend

# Dependency layer first for cache-friendly rebuilds.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev

# compose runs the worker as the HOST uid:gid (no passwd entry in the image) with
# HOME=/tmp/home so libraries that cache under ~ (yfinance, botocore) have a writable home.
RUN mkdir -p /tmp/home && chmod 1777 /tmp/home

ENV PATH="/app/backend/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    TZ=UTC

CMD ["uvicorn", "sova.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
