"""`sova gateway`: the whole app in ONE foreground process (docs/operations.md "Two ways to run").

    sova gateway [--port 8000] [--no-dashboard] [--no-worker] [--dev] [--force]

What it does, in order:

1. refuses to start when someone else already owns the schedule (the compose `worker`
   service is running, a `python -m sova.worker.main` process is alive, another gateway's
   state file points at a live pid, or a FRESH heartbeat from another process says
   `scheduler_running`) - two schedulers double every LLM job and fight over the same rows
   (lessons/0013). `--no-worker` sidesteps the check (API + dashboard only, the compose
   worker keeps the schedule); `--force` overrides it;
2. waits for Postgres (`sova.worker.main.wait_for_db`, `SOVA_WORKER_DB_WAIT_S`);
3. starts the scheduler worker IN PROCESS (`start_worker`: every job from `register_jobs`,
   the heartbeat file + health verdict from a daemon thread) - the same code path as the
   compose worker, so `sova worker status`, the cron watchdog and the dashboard all see it;
4. serves the API (sova.api.main.create_app) with uvicorn on 127.0.0.1:<port>, and the built
   dashboard (dashboard/dist: /assets as static files, every other non-API path falls back
   to index.html for the SPA router) from the SAME port - http://127.0.0.1:8000 is the only
   URL a user needs. No dist -> API only, with the `make dash-build` hint; `--dev` instead
   tells you how to run `pnpm dev` against this port;
5. writes `data/gateway.json` (pid, port, whether it owns the schedule) so `sova doctor`
   and the watchdog know a gateway is up; removes it on exit.

Stopping: Ctrl-C or SIGTERM. uvicorn shuts the server down gracefully, then the heartbeat
thread is stopped, the scheduler shut down (a running job finishes; nothing new fires) and
one last heartbeat records `scheduler_running: false`. No orphan threads, no lock files.

Hosted shape (docs/design/deployment-shapes.md): the same `create_app` runs under any ASGI
host with the dashboard served from S3 instead of step 4, and the scheduler as its own
service (or EventBridge behind SchedulerPort) instead of step 3 - every knob here is a
Settings field, nothing reads the file system outside `data_dir` and `dashboard_dist`.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import socket
import subprocess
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
WORKER_PROCESS_PATTERN = r"sova\.worker\.main"


@dataclass
class GatewayOptions:
    port: int = 0  # 0 = Settings.api_port
    host: str = ""  # "" = Settings.api_host (127.0.0.1)
    dashboard: bool = True
    worker: bool = True
    dev: bool = False
    force: bool = False
    db_wait_s: int | None = None  # None = Settings.worker_db_wait_s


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
    worker: bool,
    dashboard: str,
    pid: int | None = None,
    now: datetime | None = None,
) -> dict:
    payload = {
        "pid": pid or os.getpid(),
        "host": socket.gethostname(),
        "url": f"http://{host}:{port}",
        "port": port,
        "worker": bool(worker),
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


# ----------------------------------------------------------------------------- schedule owner
@dataclass
class ScheduleOwner:
    kind: str  # compose | process | gateway | heartbeat
    detail: str
    hint: str


def compose_worker_running(
    *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run, repo: Path = REPO_ROOT
) -> str | None:
    """Name of the running compose `worker` container, or None (no docker, not running).
    Local `docker compose ps`, no network."""
    if shutil.which("docker") is None:
        return None
    cmd = [
        "docker",
        "compose",
        "-f",
        str(repo / "compose.yaml"),
        "ps",
        "--status",
        "running",
        "--format",
        "json",
        "worker",
    ]
    try:
        res = run(cmd, capture_output=True, text=True, timeout=20)
    except Exception as exc:  # docker daemon down, timeout, ...
        log.debug("compose ps failed: %s", exc)
        return None
    if res.returncode != 0:
        return None
    for line in (res.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        rows = parsed if isinstance(parsed, list) else [parsed]
        for row in rows:
            if (
                isinstance(row, dict)
                and row.get("Service") == "worker"
                and row.get("State") == "running"
            ):
                return str(row.get("Name") or row.get("ID") or "worker")
    return None


def host_worker_pids(
    *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run
) -> list[int]:
    """pids of `python -m sova.worker.main` visible on this host (a compose worker's process
    shows up here too; either way someone else owns the schedule). Never our own pid."""
    if shutil.which("pgrep") is None:
        return []
    try:
        res = run(
            ["pgrep", "-f", WORKER_PROCESS_PATTERN], capture_output=True, text=True, timeout=10
        )
    except Exception:
        return []
    return [int(p) for p in (res.stdout or "").split() if p.isdigit() and int(p) != os.getpid()]


def find_schedule_owner(
    settings: Settings,
    *,
    compose: Callable[[], str | None] = compose_worker_running,
    pids: Callable[[], list[int]] = host_worker_pids,
    now: datetime | None = None,
) -> ScheduleOwner | None:
    """Who runs the schedule right now, or None when nobody does. Checked before this
    gateway starts its in-process worker."""
    container = compose()
    if container:
        return ScheduleOwner(
            "compose",
            f"the compose `worker` service is running ({container})",
            "stop it first: make worker-down   - or keep it and run `sova gateway --no-worker` "
            "(API + dashboard only)",
        )
    alive = pids()
    if alive:
        return ScheduleOwner(
            "process",
            f"a `python -m sova.worker.main` process is alive (pid {alive[0]})",
            "stop it first: make worker-pause && pkill -f sova.worker.main   - or run "
            "`sova gateway --no-worker`",
        )
    state = read_gateway_state(gateway_state_path(settings))
    if (
        state
        and state.get("worker")
        and state.get("pid") != os.getpid()
        and state.get("host") == socket.gethostname()
        and pid_alive(state.get("pid"))
    ):
        return ScheduleOwner(
            "gateway",
            f"another `sova gateway` owns the schedule (pid {state.get('pid')}, "
            f"{state.get('url')})",
            "stop it (Ctrl-C in its terminal) or run this one with --no-worker",
        )
    from sova.worker import heartbeat as hb

    beat = hb.read_heartbeat(hb.heartbeat_path(settings))
    if (
        beat
        and hb.is_fresh(beat, now=now)
        and beat.get("scheduler_running")
        and (beat.get("pid") != os.getpid() or beat.get("host") != socket.gethostname())
    ):
        age = hb.heartbeat_age(beat, now)
        return ScheduleOwner(
            "heartbeat",
            f"a worker heartbeat is FRESH ({int(age.total_seconds())} s old; pid "
            f"{beat.get('pid')} on {beat.get('host')}) and says its scheduler is running",
            "a worker is alive somewhere this host cannot see (another host sharing data/, or "
            "one that crashed less than 3 min ago): make worker-status; wait 3 min, or --force",
        )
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


def banner_lines(
    settings: Settings,
    *,
    url: str,
    dashboard_mode: str,
    worker_handle=None,
    version: str = "",
    now: datetime | None = None,
    dist: Path | None = None,
) -> list[str]:
    """One screen: URL, mode, model, budget, jobs + next fires, how to stop."""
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
    lines.append(f"  API        {url}/health  {url}/api/v0/summary  {url}/docs")
    lines.append(f"  database   {redacted_db_url(settings.database_url)}")
    lines.append(f"  model      {model_summary(settings)}")
    lines.append(f"  budget     {budget_summary(settings)}")
    auth = (getattr(settings, "api_auth", "none") or "none").lower()
    lines.append(
        "  access     "
        + ("open on loopback (SOVA_API_AUTH=none)" if auth == "none" else "bearer token on /api/*")
    )
    if worker_handle is None:
        lines.append(
            "  worker     NOT in this process (--no-worker): the compose worker (`make worker-up`)"
            " or nothing runs the schedule - make worker-status"
        )
    else:
        runs = worker_handle.next_runs()
        lines.append(
            f"  worker     in-process scheduler, {len(runs)} jobs registered; heartbeat "
            f"{worker_handle.heartbeat_file}"
        )
        for key, at in [r for r in runs if r[1] is not None][:5]:
            lines.append(f"    next     {at.astimezone(UTC).strftime('%Y-%m-%d %H:%M')} UTC  {key}")
        for problem in worker_handle.problems:
            lines.append(f"    note     {problem}")
    lines.append("  stop       Ctrl-C (or SIGTERM): the API and the scheduler stop together")
    lines.append("")
    return lines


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
    scheduler_factory: Callable | None = None,
    wait_db: Callable[[float], bool] | None = None,
    find_owner: Callable[[Settings], ScheduleOwner | None] = find_schedule_owner,
    install_signals: bool = True,
    out: Callable[[str], None] = say,
) -> int:
    """The whole thing. Exit codes: 0 clean stop, 1 database never answered, 2 refused to
    start (schedule owned by someone else, a non-loopback bind without an access gate, or
    token mode without a token)."""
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

    if opts.worker and not opts.force:
        owner = find_owner(settings)
        if owner is not None:
            out(f"sova gateway: refusing to start - {owner.detail}.")
            out(f"  {owner.hint}")
            out('  Run ONE scheduler at a time (docs/operations.md "Two ways to run").')
            return 2
    elif opts.worker:
        out(
            "WARNING: --force skips the schedule-owner check; a second scheduler doubles every "
            "LLM job and contends for the same rows (lessons/0013)"
        )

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
    handle = None
    hb_thread: threading.Thread | None = None
    if opts.worker:
        scheduler = scheduler_factory() if scheduler_factory else None
        handle = worker_main.start_worker(scheduler, settings=settings)
        hb_thread = threading.Thread(
            target=worker_main.run_heartbeat_loop,
            args=(handle, stop, settings.worker_heartbeat_interval_s),
            name="sova-heartbeat",
            daemon=True,
        )
        hb_thread.start()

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
        write_gateway_state(
            state_path, port=port, host=host, worker=bool(opts.worker), dashboard=dashboard_mode
        )
        for line in banner_lines(
            settings,
            url=url,
            dashboard_mode=dashboard_mode,
            worker_handle=handle,
            version=f"v{__version__}",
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
        if hb_thread is not None:
            hb_thread.join(timeout=15)
        if handle is not None:
            worker_main.stop_worker(handle)
        clear_gateway_state(state_path)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        out("sova gateway: stopped")
    return 0
