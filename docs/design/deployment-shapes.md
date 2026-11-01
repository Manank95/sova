# Deployment shapes: self-hosted now, managed later

Status: design + the minimal code that keeps the second shape a configuration change
(2026-11-01). Companion to ADR-0004 (portable containers, not serverless) and
docs/operations.md "Two ways to run".

## The two shapes

| | (a) Self-hosted (built) | (b) Managed / hosted (later) |
|---|---|---|
| Who | one person, their own machine, their own `.env` and AWS account | many users behind a login; the operator runs the backend |
| Process model | `sova gateway`: scheduler + API + static dashboard in ONE foreground process on one loopback port; or the compose `worker` service headless + `sova api` | API container(s) on a host (ECS/Fargate or a VM), the scheduler as its own service (one replica, or EventBridge behind `SchedulerPort`), a real Postgres (RDS + pgvector) |
| Dashboard | `dashboard/dist` served by the gateway from the API origin (`/`, `/assets/*`, SPA fallback) | the same `pnpm build` output uploaded to S3 behind CloudFront; built with `VITE_API_BASE=https://api.example.com` |
| Access | loopback bind, `SOVA_API_AUTH=none` | a login: Cognito / OIDC in front of the API (middleware swap), the dashboard's bucket only reachable through CloudFront |
| Config | `.env` at the repo root (`Settings`) | the same `SOVA_*` names as task/container environment + a secrets manager |
| Data on disk | `data/` (heartbeat, gateway state, Markdown reports) | `SOVA_DATA_DIR` on a volume, or report writers pointed at S3 later - nothing else touches the file system |
| Jobs | APScheduler in process (`LocalScheduler`) | the same `register_jobs` behind `SchedulerPort`; EventBridge adapter when wanted (ADR-0004) |

## What must stay true now (and is enforced)

1. **All configuration is `Settings` / environment.** Every knob the gateway, doctor and
   setup read is a `SOVA_*` field (`api_host`, `api_port`, `cors_origins`, `api_auth`,
   `api_token`, `dashboard_dist`, `data_dir`, `database_url`, ...). No code path reads a
   path it computed from the repo except the documented defaults (`<repo>/data`,
   `<repo>/dashboard/dist`), and each of those has an env override.
2. **The dashboard talks to the API through one base URL.** `dashboard/src/api.ts`
   builds every request from `VITE_API_BASE` (blank = same origin, which is what the
   gateway and the Vite dev proxy provide) and carries an optional bearer token from
   `sessionStorage` (`setApiToken`), never from the bundle. New fetches go through
   `apiUrl()` / `getJson()`; nothing hardcodes `localhost:8000`.
3. **The API is ready for an auth layer.** `sova.api.main.create_app(settings)` assembles
   the app; `sova.api.auth.BearerTokenMiddleware` is the seam. `SOVA_API_AUTH=none`
   (default) or `token` (`Authorization: Bearer $SOVA_API_TOKEN` on `/api/*`; `/health`,
   `/version` and the static bundle stay open for load-balancer probes and public
   content). Token mode with a blank token refuses to start (fail closed). The hosted
   login replaces this one class with a JWT/OIDC verifier that sets `request.state.user`;
   the routes do not change.
4. **CORS origins come from env** (`SOVA_CORS_ORIGINS`), so a dashboard on another origin
   is one setting away.
5. **No file-system assumptions outside `data_dir`** (heartbeat, gateway state, reports
   under `data/reports/*`) **and `dashboard_dist`** (read-only). The doctor's `data dir`
   check is the guard that this stays writable and owned by the running uid.
6. **Multi-user rows already exist.** `users`, `portfolios`, `portfolio_grants`
   (`models/tenancy.py`) carry owner/invited roles and view/trade/manage scopes;
   `strategies.owner_user_id` is there. Shape (b) adds row-level filtering keyed on the
   authenticated user (P6 "multi-user activation"), not new tables.
7. **Only one scheduler owns the schedule.** The gateway's owner guard, the compose
   worker's healthcheck and the watchdog all read the same heartbeat / state files; in
   shape (b) the single scheduler replica (or EventBridge) is the owner and `sova gateway
   --no-worker` is how an API replica runs without one.

## Moving to (b): the checklist (no rewrite)

- **Backend image**: `backend/Dockerfile` unchanged; run `uvicorn sova.api.main:app`
  (API replicas, `--no-worker` semantics) and `python -m sova.worker.main` (one replica)
  as two services of the same image. Health: `GET /health` for the API, the heartbeat
  file + `sova worker health` for the scheduler (mount `SOVA_DATA_DIR` on a volume or move
  the liveness probe to the `system.heartbeat` agent runs already written every 5 min).
- **Database**: `SOVA_DATABASE_URL` -> RDS Postgres 16 with the pgvector extension;
  `alembic upgrade head` as a one-shot task before each deploy (`sova doctor` reports
  head vs current).
- **Dashboard**: `cd dashboard && VITE_API_BASE=https://api.example.com pnpm build`,
  `aws s3 sync dist/ s3://<bucket>` behind CloudFront with an SPA error-page rewrite to
  `/index.html`; bucket private, CloudFront origin access only (verify anonymous denial
  before uploading anything restricted - exposure rule).
- **Login**: Cognito user pool (or any OIDC issuer). API: replace
  `BearerTokenMiddleware` with a JWT verifier (same `create_app` hook; `SOVA_API_AUTH=oidc`
  would be a new accepted mode, `SOVA_OIDC_ISSUER` / `SOVA_OIDC_AUDIENCE` the settings).
  Dashboard: the hosted-UI redirect, store the access token with `setApiToken`.
- **Secrets**: `.env` values become task-definition secrets; `AWS_PROFILE` disappears
  (the task role carries `docs/ops/iam-bedrock-policy.json`; delete the `sova-worker`
  IAM user then - docs/operations.md "Headless AWS credentials").
- **Scheduler**: keep `LocalScheduler` in the single worker replica first; the
  EventBridge adapter (`SchedulerPort`) is optional and comes with the same next-fire
  tests as `tests/test_scheduler_cron.py`.
- **Cost**: RDS + Fargate + CloudFront bill from day one (ADR-0004's reason to wait);
  the Bedrock account stays the personal one.

## What is deliberately NOT built yet

- No login UI, no OIDC verifier, no per-user row filtering in the API (routes still return
  the single owner's data).
- No S3/CloudFront infrastructure code (CDK is the Phase 6 optional package).
- The `token` mode is for a trusted single operator (a reverse proxy, a tunnel) - it is
  not a multi-user scheme and must not be exposed to the internet as one.
