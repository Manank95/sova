import os
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The owner's .env lives at the repo root; commands run from backend/. Load the
# repo-root file first, then let a cwd .env (if any) override — never the reverse.
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SOVA_",
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://sova:sova@localhost:5433/sova"

    # LLM provider: bedrock (default) | ollama | echo. Pluggable per ADR-0001;
    # individual agents can override the model via agents.default_model.
    llm_provider: str = "bedrock"

    # Bedrock runs on the owner's PERSONAL AWS account (standard AWS credential
    # chain: AWS_PROFILE / AWS_ACCESS_KEY_ID in .env) — never work credentials.
    aws_region: str = "us-east-1"
    # Must be a model enabled under Bedrock "Model access" in that account.
    # Claude Haiku 5.5 (owner decision 2026-10-31); cross-region inference profile id.
    # Explicit prompt caching: 512-token minimum per checkpoint, 4 checkpoints (AWS docs).
    bedrock_model_id: str = "us.anthropic.claude-haiku-5-5"
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"
    # Prompt caching (Converse cachePoint): the ~13k-token skill pack is a stable prefix
    # shared by every swarm role and triage batch; cache reads bill ~10% of full price.
    bedrock_prompt_cache: bool = True
    # Used automatically when the primary chat model is refused with an ACCOUNT-LEVEL
    # entitlement error ("<model> is not available for this account" — e.g. Haiku 5.5
    # on 2026-11-01). The refusal is remembered for `bedrock_fallback_cooldown_s` so the
    # worker probes the primary model about once an hour, not on every call. Empty = off.
    bedrock_fallback_model_id: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    bedrock_fallback_cooldown_s: int = 3600

    ollama_host: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3:8b"
    ollama_embed_model: str = "mxbai-embed-large"

    # Must match models/_common.EMBEDDING_DIM and the DB vector columns.
    embedding_dim: int = 1024

    # --- Data & news providers (blank = source disabled, never fatal) ---
    fred_api_key: str = ""
    eia_api_key: str = ""
    tiingo_api_key: str = ""
    # Tiingo News is a separate entitlement (not in the free plan); EOD bars are.
    tiingo_news_enabled: bool = False
    marketaux_api_key: str = ""
    alphavantage_api_key: str = ""
    # AlphaVantage NEWS_SENTIMENT answered with a premium upsell on 2026-10-11. Owner
    # decision: keep it ON and fall back - a premium/quota reply is a SOFT skip (recorded
    # as `skipped`, logged once a day, never FAIL); the free tier is 25/day, 5/min.
    alphavantage_news_enabled: bool = True
    twelvedata_api_key: str = ""
    massive_api_key: str = ""
    alpaca_api_key: str = ""
    alpaca_api_secret: str = ""
    alpaca_base_url: str = "https://paper-api.alpaca.markets"
    alpaca_data_url: str = "https://data.alpaca.markets"
    # Public.com issues ONE secret key (no key/secret pair). Any of these env
    # names is accepted; `public_secret` is what code should read.
    public_secret_key: str = ""
    public_api_key: str = ""
    public_api_secret: str = ""

    @property
    def public_secret(self) -> str:
        return self.public_secret_key or self.public_api_secret or self.public_api_key

    @field_validator("alpaca_base_url", "alpaca_data_url", mode="before")
    @classmethod
    def _strip_api_version_suffix(cls, value: str) -> str:
        """Adapters append their own /v2 or /v1beta3 paths; tolerate a pasted suffix."""
        value = str(value).rstrip("/")
        for suffix in ("/v2", "/v1"):
            if value.endswith(suffix):
                value = value[: -len(suffix)]
        return value

    # SEC asks for a descriptive User-Agent with contact info on EDGAR requests.
    edgar_user_agent: str = "Sova personal-research contact@example.com"
    # Comma-separated http://user:pass@host:port; used only after a throttle.
    webshare_proxies: str = ""

    @property
    def proxy_list(self) -> list[str]:
        return [p.strip() for p in self.webshare_proxies.split(",") if p.strip()]

    # 'paper' is the only mode this codebase will execute. The live gate is
    # structural (see risk engine + BrokerAdapter), not just configuration.
    execution_mode: str = "paper"

    # A backtests row is 'succeeded' only when it is evidence: at least one trade,
    # bars for every universe symbol and at least this many sessions; otherwise it is
    # written as 'degraded' (metrics.gate_reasons says why) and `sova paper promote`
    # refuses it without --force.
    backtest_min_sessions: int = 60


    # `sova api` (= `make api`) binds uvicorn here; loopback only (loopback-only exposure
    # rule). The compose `api` service passes its own --host and publishes on 127.0.0.1.
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173"]

    # --- Worker cadence (cron strings, UTC; docs/operations.md "What runs when") ---
    # Standard crontab syntax INCLUDING weekday numbering: 0 or 7 = Sunday, 1 = Monday ...
    # 6 = Saturday ("1-5" = Mon-Fri; names like "mon-fri" work too). The scheduler
    # (providers/scheduler/local.py) translates to APScheduler's 0 = Monday itself
    # (lessons/0015) - write crontab numbers here, never pre-shifted ones.
    # News strategies are latency-tolerant by design (hours-months horizons), so the
    # LLM-touching jobs run three times a day instead of twice an hour (owner decision
    # 2026-10-11). The old rhythm is one .env change away: SOVA_CRON_NEWS_INGEST="*/15 * * * *",
    # SOVA_CRON_TRIAGE="10,40 * * * *".
    cron_news_ingest: str = "0 */2 * * *"
    cron_triage: str = "5 2,11,22 * * *"
    cron_score: str = "0 23 * * *"
    cron_bars_us: str = "15 21 * * 1-5"
    cron_bars_in: str = "15 10 * * 1-5"
    cron_bars_24x7: str = "5 */4 * * *"
    cron_bars_24x7_daily: str = "10 0 * * *"
    triage_limit: int = 150  # events per triage pass (15 per LLM call -> 10 calls)
    embed_limit: int = 500  # events per embed pass; must cover a full triage pass
    swarm_max_per_run: int = 2  # research swarms per pass (3 passes -> 6 a day, ~$0.14 each)
    # Triage selection (lessons/0021): candidates are events discovered in the last
    # `triage_window_h` hours, highest pre-score first; events pre-scored below
    # `triage_min_prescore` (importance x market-relevance probability) are not sent to
    # the LLM: 0 of 4,872 paired events under 0.1 were triaged >= 0.6. Without pre-scores
    # the order is newest-first, as before.
    triage_window_h: float = 48.0
    triage_min_prescore: float = 0.1
    # A swarm opens on importance >= 0.6 AND market_relevance >= this (triage skill rule 1).
    swarm_min_relevance: float = 0.5
    # Storyline guard: a queued event within this cosine distance of an event researched
    # in the last `swarm_storyline_window_h` hours is skipped (same story, another outlet:
    # measured pairs 0.28-0.34; a new development on the same theme sits at 0.43+).
    swarm_storyline_distance: float = 0.35
    swarm_storyline_window_h: float = 24.0

    # --- LLM cost (intelligence/cost.py; `sova cost`, GET /api/v0/cost) ---
    # Today's spend (UTC) is summed from agent_runs at LIST prices; every LLM-calling job
    # calls budget_guard() first. At the default cadence a full day is ~$2 (Haiku 4.5).
    llm_daily_budget_usd: float = 3.0  # 0 disables the guard
    llm_budget_hard_stop: bool = True  # False: audit llm.budget_exceeded but keep running
    # Model ids missing from cost.PRICE_TABLE are priced at these rates (cache read 10 %,
    # cache write 125 % of input), and listed under `unknown_models` so the gap is visible.
    llm_default_price_in_per_m: float = 1.0
    llm_default_price_out_per_m: float = 5.0


    # --- Decision model (TypeSafe Jev) shadow trial; docs/research/jev-typesafe-2026-10.md ---
    # Key set -> `get_decision_provider` returns Jev and the worker's `decision.shadow` job
    # (at :35, right after each triage pass) asks it the triage pre-filter questions about
    # every event triage scored, one call per event, and records the answers in
    # `decision_shadow` NEXT TO triage's verdict (which it never changes). Blank key = the
    # job records `skipped`; `sova decision probe` still works through the LLM adapter.
    typesafe_api_key: str = ""
    typesafe_model: str = "jev-latest"  # pin "jev-1.13.0" to freeze behaviour across releases
    decision_shadow_enabled: bool = True
    # Events per UTC day sent to Jev. 600 covered the shadow of triaged events; since
    # 2026-11-21 Jev also PRE-SCORES every fresh untriaged event (2,000-4,300 a day,
    # ~$0.00005 each = ~$0.20/day) so triage can rank instead of taking the newest.
    decision_daily_cap: int = 6000
    prescore_limit: int = 2000  # untriaged events pre-scored per intelligence pass
    # Jev list price (docs.typesafe.ai/models, 2026-10-12): $0.042 per M INPUT tokens,
    # output free. Override to match the TypeSafe dashboard; cost.price_for reads these.
    typesafe_price_in_per_m: float = 0.042
    typesafe_price_out_per_m: float = 0.0

    # --- Forecast sidecar: TimesFM (3.0 since 2026-11-02) in the `ml` compose profile
    # (`make ml-up`; docs/research/
    # deferred-for-host-limitations.md). Blank URL = the persistence null only. The worker job
    # `forecast.daily` and `sova forecast run` register both agents' calls as predictions the
    # scorer grades like any other agent - the calibration gate; nothing trades on them.
    # Host CLI: http://127.0.0.1:8100 in .env. The compose worker gets http://ml:8000 from
    # compose.yaml's worker `environment:` (overrides .env), so .env never needs the
    # container address.
    forecast_url: str = ""
    forecast_horizon_sessions: int = 5
    forecast_universe: str = "forecast_core"  # universes.yaml; only names with >= 300 daily bars
    forecast_timeout_s: float = 120.0  # the first call after a cold start can take a while on CPU
    cron_forecast: str = "40 22 * * 1-5"  # after bars.us (21:15) and the 22:05/:20/:25 LLM passes

    # --- Worker supervision (sova.worker.heartbeat; docs/operations.md "Start, stop") ---
    # Where the worker writes `worker-heartbeat.json`; blank = <repo>/data (gitignored). In
    # the compose image the repo root is /app, so /app/data — bind-mounted from ./data.
    data_dir: str = ""
    # Startup: keep retrying `SELECT 1` this long before exiting (the compose restart policy
    # or the cron watchdog starts the worker again); after a host reboot the db container
    # may come up after the worker.
    worker_db_wait_s: int = 300
    worker_heartbeat_interval_s: int = 60


    # --- Gateway / hosted readiness (sova.gateway, sova.api.auth;
    # docs/design/deployment-shapes.md) ---
    # `sova gateway` serves the built dashboard (dashboard/dist) from the API port so the only
    # URL a user needs is http://127.0.0.1:8000; blank = <repo>/dashboard/dist. The managed shape
    # serves the same files from S3 + CloudFront instead and never sets this.
    dashboard_dist: str = ""
    # API access gate: "none" (self-hosted default - the API binds loopback, the machine's owner
    # is the only user) | "token" (every /api/* request needs `Authorization: Bearer <api_token>`;
    # /health, /version and the dashboard bundle stay open for probes). Token mode without a
    # token refuses to start (fail closed). A real login (Cognito / OIDC) replaces this in the
    # hosted shape by swapping the middleware, not the routes.
    api_auth: str = "none"
    api_token: str = ""

    # --- Research swarm queue (2026-11-06; lessons/0019) ---
    # The consumer takes the highest-importance queued events first (it was FIFO: on
    # 2026-11-04 it researched Nov 2 earnings-call transcripts while the midterm sweep sat
    # in the backlog) and expires anything queued longer than this many hours — stale news
    # is not worth a swarm. 0 disables the expiry.
    swarm_max_age_h: float = 36.0
    # A deferred paper order still unsubmitted after this many days is cancelled by
    # `paper.fill` (audited) instead of filling a stale decision at today's price (B18).
    # 5 covers a holiday weekend (Friday close -> Tuesday open = 3.7 days). 0 disables.
    paper_order_max_age_days: float = 5.0


def _export_aws_env() -> None:
    """pydantic-settings only reads SOVA_* keys, so AWS_PROFILE / AWS_* set in the
    .env files never reach os.environ — and boto3's default chain silently falls
    back to ~/.aws/credentials [default]. Export them (shell env still wins)."""
    from dotenv import dotenv_values

    for path in (REPO_ROOT / ".env", Path(".env")):
        if path.is_file():
            for key, value in dotenv_values(path).items():
                if key.startswith("AWS_") and value:
                    os.environ.setdefault(key, value)


@lru_cache
def get_settings() -> Settings:
    _export_aws_env()
    return Settings()
