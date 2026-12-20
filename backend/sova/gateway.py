"""`sova gateway`: the API and the built dashboard in ONE foreground process on one loopback port.

    sova gateway [--port 8000] [--no-dashboard] [--dev] [--db-wait S] [--no-db-start]

The scheduler is NOT in this process. Since 2026-11-08 (docs/simplification-candidates.md S8)
the compose `worker` service (`make worker-up`) is the only thing that runs the schedule;
the gateway is the viewer. There is nothing to guard against any more: two gateways are two
read-mostly API servers, not two schedulers doubling every LLM job (lessons/0013).

What it does, in order:

1. starts the compose `db` container when the database is down, and says so
   (`ensure_database`; `--no-db-start` skips it), then waits for Postgres
   (`sova.worker.main.wait_for_db`, `SOVA_WORKER_DB_WAIT_S`);
2. serves the API (sova.api.main.create_app) with uvicorn on 127.0.0.1:<port>, and the built
   dashboard (dashboard/dist: /assets as static files, every other non-API path falls back
   to index.html for the SPA router) from the SAME port - http://127.0.0.1:8000 is the only
   URL a user needs. No dist -> API only, with the `make dash-build` hint; `--dev` instead
   tells you how to run `pnpm dev` against this port;
3. writes `data/gateway.json` (pid, port, dashboard mode) so `sova doctor` knows a gateway
   is up; removes it on exit.

Stopping: Ctrl-C or SIGTERM; uvicorn shuts the server down gracefully. The banner shows the
worker heartbeat as `make worker-status` sees it, so a dead scheduler is visible from here.

Hosted shape (docs/design/deployment-shapes.md): the same `create_app` runs under any ASGI
host with the dashboard served from S3, and the scheduler as its own service (or EventBridge
behind SchedulerPort) - every knob here is a Settings field, nothing reads the file system
outside `data_dir` and `dashboard_dist`.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sova.config import REPO_ROOT, Settings, get_settings

log = logging.getLogger("sova.gateway")

GATEWAY_FILENAME = "gateway.json"


def say(line: str = "") -> None:
    """print + flush: the banner must reach a redirected stdout (tmux pipe, a log file) now,
    not when the process exits."""
    print(line, flush=True)


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


@dataclass
class GatewayOptions:
    port: int = 0  # 0 = Settings.api_port
    host: str = ""  # "" = Settings.api_host (127.0.0.1)
    dashboard: bool = True
    dev: bool = False
    db_wait_s: int | None = None  # None = Settings.worker_db_wait_s
    start_db: bool = True  # start the compose `db` container when the database is down


# ----------------------------------------------------------------------------- paths / state
def dist_dir(settings: Settings | None = None) -> Path:
    """`SOVA_DASHBOARD_DIST`, else <repo>/dashboard/dist (what `make dash-build` writes)."""
    s = settings or get_settings()
    configured = getattr(s, "dashboard_dist", "") or ""
    return Path(configured) if configured else REPO_ROOT / "dashboard" / "dist"


def gateway_state_path(settings: Settings | None = None) -> Path:
    from sova.worker.heartbeat import data_dir

    return data_dir(settings) / GATEWAY_FILENAME


def write_gateway_state(
    path: Path,
    *,
    port: int,
    host: str,
    dashboard: str,
    pid: int | None = None,
    now: datetime | None = None,
) -> dict:
    payload = {
        "pid": pid or os.getpid(),
        "host": socket.gethostname(),
        "url": f"http://{host}:{port}",
        "port": port,
        "dashboard": dashboard,
        "started_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return payload


def read_gateway_state(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "pid" in data else None


def clear_gateway_state(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


def live_gateway(settings: Settings | None = None) -> dict | None:
    """The state file of a gateway whose pid is still alive on this host, else None."""
    state = read_gateway_state(gateway_state_path(settings))
    if state and state.get("host") == socket.gethostname() and pid_alive(state.get("pid")):
        return state
    return None


# ----------------------------------------------------------------------------- app + dashboard
def mount_dashboard(app, dist: Path) -> bool:
    """Serve a built Vite dashboard from the API app: `/assets/*` as static files, `/` and
    any other path that is not an API route -> `index.html` (SPA fallback; real files in the
    dist root such as a favicon are served as themselves). Registered AFTER the API routes,
    so `/health`, `/version`, `/docs` and `/api/*` keep winning; an unknown `/api/...` path
    stays a JSON 404. Returns False (nothing mounted) when `dist/index.html` is missing."""
    index = dist / "index.html"
    if not index.is_file():
        return False
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    root = dist.resolve()
    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="dashboard-assets")

    @app.get("/", include_in_schema=False)
    def dashboard_index():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    @app.get("/{full_path:path}", include_in_schema=False)
    def dashboard_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="not found")
        candidate = (root / full_path).resolve()
        if candidate.is_file() and root in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return True


def build_app(settings: Settings, *, dashboard: bool = True, dev: bool = False):
    """(ASGI app, dashboard mode) with mode in served | missing | dev | off."""
    from sova.api.main import create_app

    app = create_app(settings)
    if dev:
        return app, "dev"
    if not dashboard:
        return app, "off"
    if mount_dashboard(app, dist_dir(settings)):
        return app, "served"
    return app, "missing"


# ----------------------------------------------------------------------------- banner
def redacted_db_url(url: str) -> str:
    try:
        from sqlalchemy.engine import make_url

        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<database url>"


def model_summary(settings: Settings) -> str:
    """The `sova agents list` answer in one line: provider default plus any per-agent
    overrides (DB / env). Degrades to the provider default when the database is away."""
    from sova.intelligence.models import list_agents, provider_default_model

    default = provider_default_model(settings) or "-"
    where = f" {settings.aws_region}" if settings.llm_provider == "bedrock" else ""
    head = f"{settings.llm_provider}{where}: {default}"
    fallback = getattr(settings, "bedrock_fallback_model_id", "")
    if settings.llm_provider == "bedrock" and fallback and fallback != default:
        head += f" (fallback {fallback} if the account is not entitled)"
    try:
        from sova.db import session_scope

        with session_scope() as session:
            rows = list_agents(session, settings, days=1)
    except Exception as exc:
        return f"{head} (agents table unavailable: {type(exc).__name__})"
    overrides = sorted(
        (r["key"], r["effective_model"])
        for r in rows
        if r.get("llm") and r.get("source") not in ("provider_default", "none")
    )
    if overrides:
        shown = ", ".join(f"{k} -> {v} " for k, v in overrides[:3]).rstrip()
        more = f" (+{len(overrides) - 3} more)" if len(overrides) > 3 else ""
        return f"{head}; overrides: {shown}{more}"
    return f"{head} (every agent)"


def budget_summary(settings: Settings) -> str:
    budget = float(settings.llm_daily_budget_usd or 0)
    guard = (
        "guard off"
        if budget <= 0
        else ("hard stop" if settings.llm_budget_hard_stop else "audit only")
    )
    try:
        from sova.db import session_scope
        from sova.intelligence.cost import spend_today

        with session_scope() as session:
            today = spend_today(session, settings=settings).total_usd
        spent = f"spent today ${today:.2f}"
    except Exception as exc:
        spent = f"spend unknown ({type(exc).__name__})"
    return f"${budget:.2f}/day ({guard}); {spent}; list prices - sova cost today"


def worker_summary(settings: Settings, now: datetime | None = None) -> str:
    """The scheduler as `make worker-status` sees it: fresh / stale / absent heartbeat. The
    gateway never runs the schedule itself (S8), so this line is how a dead worker shows."""
    from sova.worker import heartbeat as hb

    now = now or datetime.now(UTC)
    beat = hb.read_heartbeat(hb.heartbeat_path(settings))
    if beat is None:
        return "no heartbeat - nothing runs the schedule: `make worker-up`; make worker-status"
    age = hb.heartbeat_age(beat, now)
    age_s = int(age.total_seconds()) if age else None
    if not hb.is_fresh(beat, now=now):
        return f"heartbeat STALE ({age_s} s): the compose worker is down - make worker-up"
    problems = hb.problems_of(beat)
    jobs = len(beat.get("next_runs") or [])
    where = f"pid {beat.get('pid')} on {beat.get('host')}"
    if problems:
        return f"heartbeat fresh but UNHEALTHY ({where}): " + "; ".join(problems)
    return f"compose worker {where}, {jobs} jobs scheduled, heartbeat {age_s} s ago"


def banner_lines(
    settings: Settings,
    *,
    url: str,
    dashboard_mode: str,
    version: str = "",
    now: datetime | None = None,
    dist: Path | None = None,
) -> list[str]:
    """One screen: URL, mode, model, budget, the worker heartbeat as seen from here, stop."""
    now = now or datetime.now(UTC)
    dist = dist or dist_dir(settings)
    lines = [
        "",
        f"Sova gateway {version}".rstrip()
        + "   mode: PAPER (live trading is hard-gated, ADR-0005)",
        f"  URL        {url}",
    ]
    if dashboard_mode == "served":
        built = datetime.fromtimestamp((dist / "index.html").stat().st_mtime, UTC)
        lines.append(
            f"  dashboard  served from {dist} (built {built.strftime('%Y-%m-%d %H:%M')} UTC)"
        )
    elif dashboard_mode == "missing":
        lines.append(
            f"  dashboard  NOT BUILT ({dist}/index.html missing) - API only. "
            "Build it: make dash-build"
        )
    elif dashboard_mode == "dev":
        lines.append(
            "  dashboard  dev mode: run `cd dashboard && VITE_API_PROXY="
            f"{url} pnpm dev` -> http://127.0.0.1:5173 (proxies /api, /health, /version here)"
        )
    else:
        lines.append("  dashboard  off (--no-dashboard)")
    lines.append(f"  API        {url}/health  {url}/api/v1/me  {url}/docs")
    lines.append(f"  database   {redacted_db_url(settings.database_url)}")
    lines.append(f"  model      {model_summary(settings)}")
    lines.append(f"  budget     {budget_summary(settings)}")
    auth = (getattr(settings, "api_auth", "none") or "none").lower()
    lines.append(
        "  access     "
        + ("open on loopback (SOVA_API_AUTH=none)" if auth == "none" else "bearer token on /api/*")
    )
    lines.append("  worker     " + worker_summary(settings, now))
    lines.append("  stop       Ctrl-C (or SIGTERM) stops the API; the compose worker keeps running")
    lines.append("")
    return lines


# ----------------------------------------------------------------------------- database
COMPOSE_DB_PORT = 5433  # compose.yaml publishes the `db` service on 127.0.0.1:5433


def is_compose_db(url: str) -> bool:
    """Does this database URL point at the compose `db` service on this machine?"""
    try:
        from sqlalchemy.engine import make_url

        parsed = make_url(url)
    except Exception:
        return False
    return (parsed.host or "") in LOOPBACK_HOSTS and int(parsed.port or 0) == COMPOSE_DB_PORT


def ensure_database(
    settings: Settings,
    *,
    ping: Callable[[], None] | None = None,
    shell=None,
    repo: Path = REPO_ROOT,
    out: Callable[[str], None] = say,
) -> str:
    """Start the compose `db` container when the database does not answer, and say so.
    Returns `up` (it answered: nothing done), `running` (the container runs but does not
    answer yet: nothing started), `started` (`docker compose up -d --no-recreate db` ran),
    `not_compose` (the URL is not the compose database: nothing started), or `failed`
    (docker is missing or the command failed; the caller's wait then reports it).

    Only the `db` service is named: the worker and every other container are left as they
    are. The container's port stays published on 127.0.0.1 (compose.yaml)."""
    from sova.ops.shell import Shell

    if ping is None:
        from sova.worker.main import ping_db as ping
    try:
        ping()
        return "up"
    except Exception:
        pass
    if not is_compose_db(settings.database_url):
        out(
            "sova gateway: the database does not answer and its URL is not the compose "
            "`db` service, so nothing was started"
        )
        return "not_compose"
    shell = shell or Shell()
    if shell.which("docker") is None:
        out("sova gateway: the database is down and `docker` is not on PATH (make db-up)")
        return "failed"
    compose = ["docker", "compose", "-f", str(repo / "compose.yaml")]
    # Only a container that is NOT running is started. One that runs and does not answer
    # yet (still starting, or busy) is left alone: the caller's wait is for that.
    state = shell.run([*compose, "ps", "--status", "running", "--services"], cwd=repo, timeout=60)
    if state.ok and "db" in state.stdout.split():
        out(
            "sova gateway: the `db` container is running but the database does not answer "
            "yet - waiting for it, nothing started"
        )
        return "running"
    out("sova gateway: the database is down - starting it: docker compose up -d --no-recreate db")
    # --no-recreate: an existing container is started as it is, never replaced, even when
    # compose.yaml or the image changed since it was created.
    res = shell.run([*compose, "up", "-d", "--no-recreate", "db"], cwd=repo, timeout=180)
    if not res.ok:
        out(f"sova gateway: could not start the `db` container: {res.first_line[:200]}")
        return "failed"
    out("sova gateway: started the `db` container (it stays up after the gateway stops)")
    return "started"


# ----------------------------------------------------------------------------- run
def make_server(app, host: str, port: int):
    """A uvicorn Server (not `uvicorn.run`): `.run()` blocks in the calling thread and its
    `should_exit` flag is how we stop it; `log_config=None` lets its logs flow through the
    worker's logging setup instead of a second formatter."""
    import uvicorn

    config = uvicorn.Config(
        app, host=host, port=port, log_level="info", access_log=False, log_config=None
    )
    return uvicorn.Server(config)


def run_gateway(
    opts: GatewayOptions,
    *,
    settings: Settings | None = None,
    server_factory: Callable = make_server,
    wait_db: Callable[[float], bool] | None = None,
    install_signals: bool = True,
    out: Callable[[str], None] = say,
    start_db: Callable[[Settings], str] | None = None,
) -> int:
    """API + dashboard. Exit codes: 0 clean stop, 1 database never answered, 2 refused to
    start (a non-loopback bind without an access gate, or token mode without a token)."""
    from sova import __version__
    from sova.worker import main as worker_main

    settings = settings or get_settings()
    worker_main.configure_logging()
    host = opts.host or settings.api_host
    port = int(opts.port or settings.api_port)
    url = f"http://{host}:{port}"
    if host not in LOOPBACK_HOSTS:
        # Private by default (loopback-only exposure rule): a non-loopback bind with no
        # access gate is refused, not warned about. Reach a remote gateway with `ssh -L`.
        auth = (getattr(settings, "api_auth", "none") or "none").lower()
        if auth == "none":
            out(
                f"sova gateway: refusing to bind {host}:{port} - that exposes the API and the "
                "dashboard beyond this machine with no access gate (SOVA_API_AUTH=none)."
            )
            out(
                "  Set SOVA_API_HOST=127.0.0.1 (reach it remotely with `ssh -L 8000:127.0.0.1:8000 "
                "<host>`), or put a gate in front: SOVA_API_AUTH=token + SOVA_API_TOKEN."
            )
            return 2
        out(
            f"WARNING: binding to {host} exposes the API and dashboard beyond this machine; "
            f"{auth} auth gates /api/* but the dashboard bundle and /health stay public"
        )

    # The database first: when it is down, start the compose `db` container and say so
    # (`ensure_database`), then wait for it as before. A caller that injects its own wait
    # (tests) starts nothing unless it also injects `start_db`.
    if opts.start_db and (start_db is not None or wait_db is None):
        (start_db or (lambda s: ensure_database(s, out=out)))(settings)
    wait = wait_db or worker_main.wait_for_db
    wait_s = settings.worker_db_wait_s if opts.db_wait_s is None else opts.db_wait_s
    out(f"sova gateway: waiting for the database at {redacted_db_url(settings.database_url)} ...")
    if not wait(wait_s):
        out("sova gateway: database unreachable - start it with `make db-up` (or `sova setup`)")
        return 1

    try:
        app, dashboard_mode = build_app(settings, dashboard=opts.dashboard, dev=opts.dev)
    except ValueError as exc:
        out(f"sova gateway: refusing to start - {exc}")
        return 2

    stop = threading.Event()

    state_path = gateway_state_path(settings)
    previous: dict[int, object] = {}
    server = None

    def _on_signal(signum, frame):  # noqa: ARG001
        # uvicorn captures SIGINT/SIGTERM while serving and, once the server has shut down,
        # restores the previous handlers and re-raises the signal. With this handler in place
        # that re-raise lands here (a no-op by then) instead of the default action, so the
        # cleanup below always runs for SIGTERM as well as Ctrl-C.
        log.info("signal %s received; stopping the gateway", signum)
        if server is not None:
            server.should_exit = True
        stop.set()

    # Everything after the state file is written runs under the same finally, so a banner
    # write to a closed pipe or a server-construction error never leaves data/gateway.json.
    try:
        write_gateway_state(state_path, port=port, host=host, dashboard=dashboard_mode)
        for line in banner_lines(
            settings, url=url, dashboard_mode=dashboard_mode, version=f"v{__version__}"
        ):
            out(line)
        server = server_factory(app, host, port)
        if install_signals and threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous[sig] = signal.signal(sig, _on_signal)
        server.run()
    finally:
        out("sova gateway: stopping ...")
        stop.set()
        clear_gateway_state(state_path)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        out("sova gateway: stopped")
    return 0
