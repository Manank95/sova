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

    # LLM provider: bedrock (default) | anthropic | ollama | echo. Pluggable per ADR-0001;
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

    # --- Direct Anthropic API (SOVA_LLM_PROVIDER=anthropic; providers/llm/anthropic_api.py;
    # owner decision 2026-11-21, ledger B33). CHAT goes to the Anthropic API; EMBEDDINGS
    # stay on Bedrock Titan (the Anthropic API has none), so the aws_region / AWS_PROFILE /
    # bedrock_embed_model_id settings above are still needed. The key is NOT a setting:
    # put `ANTHROPIC_API_KEY=...` in the repo-root .env (the name the SDK reads; exported
    # by _export_aws_env below, passed into the worker container by compose `env_file`).
    # Model ids are the Anthropic form (no "us.anthropic." prefix, no date suffix); ids in
    # either form are translated at the provider boundary (providers/llm/model_ids.py).
    anthropic_model_id: str = "claude-haiku-5-5"
    # output_config.effort: low | medium | high | xhigh | max; blank = the model default
    # (medium on Haiku 5.5). `low` because every Sova call is a short structured-JSON reply
    # from a batch worker and thinking tokens bill as output; raise it here if a baseline
    # comparison (lessons/0017) shows triage or swarm quality dropping. Changing it
    # invalidates the prompt cache once. Not sent to models without effort (Haiku 4.5).
    anthropic_effort: str = "low"
    # Thinking counts against max_tokens on Haiku 5.5: a call without a cap gets
    # `anthropic_max_tokens`; a caller's own cap gets the headroom added on the wire.
    anthropic_max_tokens: int = 8192
    anthropic_max_tokens_headroom: int = 1024
    # Callers' caps (1000, themes 2500, ...) were tuned in Haiku 4.5 tokens; the newer
    # tokenizer counts the same text as ~30 % more, so the cap is scaled before the
    # headroom is added: 1000 -> 2324 on the wire, 2500 -> 4274. 1.0 = no scaling.
    anthropic_max_tokens_scale: float = 1.3
    anthropic_timeout_s: float = 120.0  # per attempt; the SDK retries 429/5xx/network twice
    anthropic_prompt_cache: bool = True  # `cache` flags -> cache_control (512-token minimum)
    # Backup: when Anthropic fails in a way a retry will not fix soon (401/403, no key,
    # 402, 429/5xx after the SDK's retries, connection failure) the call is answered on
    # Bedrock by the REQUESTED model in Bedrock form (the default is bedrock_model_id above)
    # and Anthropic is left alone for the cooldown, process-wide. A refusal or a 400/404
    # never falls back. The last outcome is written to <data>/llm-provider-state.json:
    # `sova doctor` FAILs while the last attempt was a rejected key / billing error, because
    # the backup bills at Bedrock rates. Needs bedrock_model_id + aws_region; False = fail.
    anthropic_backup_bedrock: bool = True
    anthropic_backup_cooldown_s: int = 600
    # The day the API key stops working (YYYY-MM-DD, empty = no expiry). Doctor warns from
    # 7 days before: past it every chat call goes to the Bedrock backup, which until B33 is
    # resolved means Haiku 4.5 at ten times the price.
    anthropic_key_expires: str = ""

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
    # --- What EDGAR and GDELT ingest (B58, 2026-11-22; ingestion/news/edgar_source.py,
    # gdelt_source.py). Stored rows are never touched; these decide what is stored from now on.
    # Which filings become events: "tracked_plus_critical" = every filing of a company whose
    # ticker is an active instrument or in a seed universe, plus 8-Ks of any company with a
    # ticker that carry one of `edgar_any_company_8k_items`; "tracked_only"; "all" (pre-B58).
    edgar_keep: str = "tracked_plus_critical"
    # Form 8-K item codes kept for ANY listed company: bankruptcy, cyber incident, debt
    # acceleration, restructuring costs, impairment, delisting notice, auditor change,
    # non-reliance on financials, change in control. Add 1.01,2.02,5.02,7.01,8.01 to also
    # keep routine 8-Ks of untracked companies (86 % of all 8-Ks; never triaged above 0.45).
    edgar_any_company_8k_items: str = "1.03,1.05,2.04,2.05,2.06,3.01,4.01,4.02,5.01"
    # One feed (and one `sources` row, `edgar.<form>`) per form type. 13F-HR and S-1 were
    # dropped from the default on 2026-11-23 (B63: 4,076 rows stored, none triaged above
    # 0.30); add them here to read those feeds again.
    edgar_forms: str = "8-K,4,10-K,10-Q,SCHEDULE 13D"
    # Seed universes whose symbols count as tracked, comma-separated; blank = all of them.
    edgar_universes: str = ""
    # At most this many pages of 100 feed entries are read per form and pass. The walk ends
    # earlier at a short page, at the job's `since`, or 6 hours before that form's last
    # successful ingest (`sources.config.last_fetch_at`): one page for most forms and
    # hours, up to all four for 8-K and Form 4 around the US close. 4 stays inside the
    # per-form budget of 5 requests a minute.
    edgar_max_pages: int = 4
    # Per-company path (B63, 2026-11-23; source `edgar.companies`): each pass reads
    # data.sec.gov/submissions/CIK##########.json for at most this many tracked companies,
    # the ones read longest ago first, one request each, about 3 a second. 148 companies
    # are tracked today, so every company is read every second pass (4 hours); 0 = off.
    edgar_company_max_per_poll: int = 80
    # Forms taken from a tracked company's record (amendments included). Schedule 13D/13G
    # only where the company is the subject; Form 4 only where it is the issuer.
    edgar_company_forms: str = "4,8-K,10-K,10-Q,SCHEDULE 13D,SCHEDULE 13G"
    # Feed forms kept for ANY company with a ticker under `tracked_plus_critical`, exact
    # form names (an amendment only if listed). Blank = none. `SCHEDULE 13D` here keeps
    # every new 5 %+ activist stake in a listed company: about 7 filings a business day.
    edgar_any_company_forms: str = ""
    # GDELT: CAMEO root classes kept (13 threaten, 15 force posture, 16 reduce relations,
    # 17 coerce, 19 fight, 20 mass violence), which actors a coded row needs ("international"
    # = two different countries | "country" = at least one | "any"), the minimum mentions in
    # the slice, one item per article and per actor pair / class / day, headlines from the
    # slice's GKG file instead of the coded sentence, and a cap per 15-minute slice.
    gdelt_root_codes: str = "13,15,16,17,19,20"
    gdelt_actors: str = "international"
    gdelt_min_mentions: int = 5
    gdelt_dedupe: bool = True
    gdelt_headlines: bool = True
    gdelt_max_items: int = 40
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
    # :05 so a pass never overlaps the :00 ingest on the same `events` rows (lessons/0013).
    # One sequential `intelligence.pass` (triage -> embed -> swarms -> decision shadow) at
    # each of these times: pre-India, pre-US (feeds the intraday brief), post-US close.
    cron_triage: str = "5 2,11,22 * * *"
    cron_score: str = "0 23 * * *"
    cron_bars_us: str = "15 21 * * 1-5"
    cron_bars_in: str = "15 10 * * 1-5"
    cron_bars_24x7: str = "5 */4 * * *"
    cron_bars_24x7_daily: str = "10 0 * * *"
    # Splits: before the NSE open (03:45 UTC) and the US open (13:30 / 14:30 UTC); also run
    # after each daily equity bar refresh (sova/execution/corporate_actions.py).
    cron_corporate_actions: str = "10 3,13 * * 1-5"
    # A strategy's own jobs are not here: their times are in its folder's strategy.yaml, and
    # SOVA_CRON_<JOB> overrides one (SOVA_CRON_CRYPTO_MOMENTUM_TICK for `crypto_momentum.tick`).
    triage_limit: int = 150  # events per triage pass (15 per LLM call -> 10 calls)
    # Events per embed pass. 500 left half of a day's 2,000-4,300 events without an
    # embedding, so they were never duplicate-checked or available to the theme layer; 2,000
    # covers a pass (~$0.02/day on Titan). Embedding now runs BEFORE triage.
    embed_limit: int = 2000
    swarm_max_per_run: int = 2  # research swarms per pass (3 passes -> 6 a day, ~$0.14 each)
    # Triage selection (lessons/0021): candidates are events discovered in the last
    # `triage_window_h` hours, highest pre-score first; events pre-scored below
    # `triage_min_prescore` (importance x market-relevance probability) are not sent to
    # the LLM: 0 of 4,872 paired events under 0.1 were triaged >= 0.6. Without pre-scores
    # the order is newest-first, as before.
    triage_window_h: float = 48.0
    triage_min_prescore: float = 0.1
    # Source count in the triage rank (ledger B61): scored candidates are ordered by
    # pre-score x (1 + `triage_source_boost` x extra outlets), extra outlets counted up to
    # `triage_source_boost_cap` - x1.1 for two outlets, at most x1.4. Outlets are the
    # distinct URL hosts of the documents behind the event, its collapsed duplicates'
    # included (not attrs.source_count, which one feed repeating a title inflates). The
    # floor above is tested on the raw pre-score. 0 turns the boost off.
    triage_source_boost: float = 0.10
    triage_source_boost_cap: int = 4
    # A swarm opens on importance >= 0.6 AND market_relevance >= this (triage skill rule 1).
    swarm_min_relevance: float = 0.5
    # Storyline guard: a queued event within this cosine distance of an event researched
    # in the last `swarm_storyline_window_h` hours is skipped (same story, another outlet:
    # measured pairs 0.28-0.34; a new development on the same theme sits at 0.43+).
    swarm_storyline_distance: float = 0.35
    swarm_storyline_window_h: float = 24.0
    # Theme layer (intelligence/themes.py, ledger B56): groups the window's storylines
    # into market-wide themes, keeps them across weeks and links each to older events.
    # One model call for the map plus at most `themes_max_analyses` per pass.
    themes_enabled: bool = True
    themes_window_h: float = 72.0
    themes_min_importance: float = 0.4
    themes_storyline_distance: float = 0.45
    themes_max_analyses: int = 3
    themes_max_calls: int = 2  # scoreable predictions per analysed theme
    themes_dormant_days: float = 7.0
    themes_dormant_days_small: float = 3.0  # themes under 8 events; 0 = same as above
    themes_merge_similarity: float = (
        0.65  # a new theme this close to a tracked one joins it; 0 = off
    )
    # Watch-list matching (themes.match_watch_items): each analysis' "watch next" items are
    # matched against events that arrive later; hit rate = items hit within
    # `themes_watch_days` / items issued. 0 days switches the step off. Similarity is
    # 1 - cosine distance between the item text and the event (measured 2026-11-23: the
    # 99.9th percentile of all item-event pairs is 0.37; real matches sit at 0.43-0.56).
    themes_watch_days: float = 14.0
    themes_watch_min_similarity: float = 0.50  # a hit on similarity alone
    themes_watch_min_similarity_overlap: float = 0.42  # with a shared entity or symbol
    themes_watch_boost: float = 0.15  # swarm-queue priority x (1 + this) for a hit; 0 = off
    # GDELT DOC 2.0 attention per theme (intelligence/theme_attention.py): coverage volume
    # and tone against their trailing average. Two requests per theme, >= 6 s apart
    # (GDELT's limit is one every 5 s), so ten themes add about two minutes to a pass.
    themes_attention_enabled: bool = True
    themes_attention_max_themes: int = 8  # the largest active themes
    themes_attention_interval_s: float = 40.0  # gap between GDELT calls (shared address: 429s)
    themes_attention_tries: int = 6  # per call; 1 call in 3 to 1 in 8 is answered from this host
    # Own job, 55 min before each intelligence pass (02:05 / 11:05 / 22:05 UTC); a run takes
    # up to 50 min and holds no transaction while it waits.
    cron_themes_attention: str = "10 1,10,21 * * *"
    themes_attention_timespan: str = "7d"  # GDELT `timespan`: 72h, 7d, 4w, 3m

    # --- LLM cost (intelligence/cost.py; `sova cost`, GET /api/v1/ops/cost) ---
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

    # --- Forecast baseline: `sova forecast run` registers the persistence baseline's calls by
    # hand (the daily job was removed on 2026-12-27) as predictions the scorer grades like any
    # other agent; nothing trades on them. The TimesFM sidecar and its SOVA_FORECAST_URL /
    # SOVA_WORKER_FORECAST_URL / SOVA_FORECAST_TIMEOUT_S settings were removed on 2026-12-05
    # (docs/operations.md "Forecast sidecar (removed 2026-12-05)"); a leftover line in .env
    # is ignored.
    forecast_horizon_sessions: int = 5
    forecast_universe: str = "forecast_core"  # universes.yaml; only names with >= 300 daily bars

    # --- Worker supervision (sova.worker.heartbeat; docs/operations.md "Start, stop") ---
    # Where the worker writes `worker-heartbeat.json`; blank = <repo>/data (gitignored). In
    # the compose image the repo root is /app, so /app/data — bind-mounted from ./data.
    data_dir: str = ""
    # Startup: keep retrying `SELECT 1` this long before exiting (the compose restart policy
    # or the cron watchdog starts the worker again); after a host reboot the db container
    # may come up after the worker.
    worker_db_wait_s: int = 300
    worker_heartbeat_interval_s: int = 60

    # --- Strategy folders (sova.execution.manifest; docs/strategy-folders.md) ---
    # Folders of private strategies besides <repo>/private/strategies, separated by ":".
    strategy_dirs: str = ""
    # Built-in or private strategies to leave out altogether, by key, separated by commas.
    strategies_off: str = ""

    # --- Per-agent model routing (intelligence/models.py; `sova agents list|set-model`) ---
    # Two levels: agents.default_model (DB, written by `sova agents set-model`) > the provider
    # default (bedrock_model_id above). The env map, the SOVA_DAILY_PICKS_MODEL alias and the
    # per-strategy config.llm_model level were removed on 2026-11-07 (S5).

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
    # How the simulator prices an order that was deferred while its market was closed:
    # "next_open" (default since 2026-11-22) = the open of the first session after the
    # decision, booked once that day's bar is stored; "last_close" = the old behaviour (the
    # latest stored close at the fill slot, i.e. the price from before the decision).
    paper_deferred_fill: str = "next_open"
    # P5 M2: the dashboard ticker (`GET /api/v1/events/ticker`) and the activity feed's
    # `event.triaged` items show triaged events at or above this importance.
    news_ticker_min_importance: float = 0.5
    # P5 M3: the chat dock (sova/chat). One turn = one user message and the model calls
    # and tool calls that answer it. The caps are hard: a turn that reaches one stops and
    # says so. Chat spend counts toward SOVA_LLM_DAILY_BUDGET_USD, and chat is refused
    # while that budget is used up.
    chat_max_tool_calls: int = 8  # tool calls per turn
    chat_max_steps: int = 6  # model calls per turn
    # Output tokens per model call. A compliant answer (two to six sentences or a short
    # table, the skill's own budget) is 150-600 tokens; the cap sits above that so a
    # normal answer is never cut (lessons/0023).
    chat_max_output_tokens: int = 1200
    # Wall clock per turn: read on every stream event (heartbeats while the model thinks),
    # around tools and the reader, and given to each model call as its network timeout.
    chat_turn_timeout_s: float = 90.0
    # Seconds between the heartbeats a running chat turn writes on its message
    # (`chat_messages.heartbeat_at`, P5 M7) so a turn inside one slow tool is not swept
    # as abandoned. 0 = off: a turn is then judged by when it started, as before.
    chat_heartbeat_s: float = 20.0
    # The owner's monthly chat allowance in USD; 0 = unlimited. Other users get theirs
    # from their plan (`chat.monthly_usd`); with none set they have none.
    chat_owner_monthly_usd: float = 0.0
    chat_history_messages: int = 12  # earlier messages of the session sent with a turn
    chat_history_chars: int = 16000
    # The no-tools document reader's reply: 8 findings of <= 240 characters and 12
    # figures are about 700 tokens; the cap is above that.
    chat_reader_max_tokens: int = 1000
    # Research swarms the OWNER asks for (dashboard, chat, `sova mcp --allow-launch`), per
    # UTC day, on top of the worker's own budget and per-pass cap. Each is about $0.14.
    # 0 = owner-requested launches are off.
    research_owner_daily_cap: int = 6
    # P5 M5: the weekly self-improvement review (`review.weekly`, sova/intelligence/review.py).
    # Saturday 06:00 UTC (crontab weekday 6 = Saturday). It drafts staged skill versions and
    # parameter / allocation proposals; nothing it writes changes behaviour.
    cron_review_weekly: str = "0 6 * * 6"
    review_window_days: int = 7  # "the week": figures marked week_*
    review_context_days: int = 28  # the calls window every score is read over
    review_repeat_days: int = 28  # a rejected proposal is not drafted again for this long
    review_eval_days: int = 365  # backtest window of a parameter proposal (and its halves)
    # One call's reply: 2 skill drafts of 3 edits (<= 1,500 + 600 characters each) plus 4
    # parameter and 3 allocation drafts is about 5,500 tokens; the cap sits above it.
    review_max_tokens: int = 8000
    # P5 M6: a statement limit on the API's reads (GET and HEAD requests only, set by
    # `sova.api.read_limits`), so one slow query cannot hold a connection the dashboard needs.
    # Mutations, the chat stream (a POST), the worker, the CLI and migrations are not limited.
    # 0 switches it off.
    api_statement_timeout_ms: int = 5000

    @field_validator("paper_deferred_fill")
    @classmethod
    def _deferred_fill_mode(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("next_open", "last_close"):  # a typo must not silently pick a model
            raise ValueError("SOVA_PAPER_DEFERRED_FILL must be next_open or last_close")
        return v


def _export_aws_env() -> None:
    """pydantic-settings only reads SOVA_* keys, so AWS_PROFILE / AWS_* set in the
    .env files never reach os.environ — and boto3's default chain silently falls
    back to ~/.aws/credentials [default]. Export them (shell env still wins)."""
    from dotenv import dotenv_values

    for path in (REPO_ROOT / ".env", Path(".env")):
        if path.is_file():
            for key, value in dotenv_values(path).items():
                # ANTHROPIC_API_KEY: the anthropic SDK has the same blind spot as boto3.
                if (key.startswith("AWS_") or key == "ANTHROPIC_API_KEY") and value:
                    os.environ.setdefault(key, value)


def env_value(name: str) -> str:
    """One `SOVA_*` variable that has no field above because its name is made at run time
    (`SOVA_CRON_<JOB>`): from the environment, else the .env files Settings reads."""
    from dotenv import dotenv_values

    if name in os.environ:
        return os.environ[name].strip()
    for path in (Path(".env"), REPO_ROOT / ".env"):
        if path.is_file() and (value := dotenv_values(path).get(name)):
            return value.strip()
    return ""


@lru_cache
def get_settings() -> Settings:
    _export_aws_env()
    return Settings()
