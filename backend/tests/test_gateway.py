"""`sova gateway` (sova.gateway): start/stop with a fake uvicorn server and a fake scheduler,
the schedule-owner guard, the static dashboard mount with its SPA fallback, the state file,
the banner, the CLI wiring and the launcher script. No network, no real server, no real
scheduler thread; the heartbeat it writes goes to a tmp data dir."""

from __future__ import annotations

import os
import socket
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sova import cli, gateway
from sova.config import Settings
from sova.worker import heartbeat as hb
from sova.worker import main as worker_main

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)


class FakeScheduler:
    """Duck-typed LocalScheduler: records registrations, never starts a thread."""

    def __init__(self):
        self.jobs: dict[str, str] = {}
        self.started = False
        self.stopped = False

    def add_cron_job(self, key, cron, fn):
        self.jobs[key] = cron

    def start(self):
        self.started = True

    def shutdown(self):
        self.stopped = True

    @property
    def running(self) -> bool:
        return self.started and not self.stopped

    def next_runs(self):
        return [(k, NOW + timedelta(minutes=i + 1)) for i, k in enumerate(sorted(self.jobs))]


class FakeServer:
    def __init__(self, app, host, port, *, raise_on_run: BaseException | None = None):
        self.app, self.host, self.port = app, host, port
        self.should_exit = False
        self.ran = False
        self.raise_on_run = raise_on_run

    def run(self):
        self.ran = True
        if self.raise_on_run:
            raise self.raise_on_run


def _settings(tmp_path: Path, **kw) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(tmp_path / "data"),
        dashboard_dist=str(tmp_path / "dist"),
        worker_heartbeat_interval_s=5,
        **kw,
    )


def _fake_register(scheduler):
    scheduler.add_cron_job("ingest.news", "0 */2 * * *", lambda: None)
    scheduler.add_cron_job("triage", "5 2,11,22 * * *", lambda: None)


@pytest.fixture
def quiet_worker(monkeypatch):
    """Keep start_worker / the banner away from the database and the real job modules."""
    monkeypatch.setattr(worker_main, "register_jobs", _fake_register)
    monkeypatch.setattr(worker_main, "_ensure_heartbeat_agent", lambda session: None)
    monkeypatch.setattr(gateway, "model_summary", lambda s: "bedrock us-west-2: test-model")
    monkeypatch.setattr(gateway, "budget_summary", lambda s: "$3.00/day; spent today $0.00")


def _write_dist(dist: Path) -> None:
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>sova</title><div id=root></div>")
    (dist / "assets" / "app.js").write_text("console.log('sova')")
    (dist / "favicon.ico").write_bytes(b"\x00icon")


# ------------------------------------------------------------------ start / stop
def test_run_gateway_starts_and_stops_everything(tmp_path, quiet_worker):
    settings = _settings(tmp_path)
    _write_dist(tmp_path / "dist")
    servers: list[FakeServer] = []
    lines: list[str] = []

    def server_factory(app, host, port):
        servers.append(FakeServer(app, host, port))
        return servers[-1]

    rc = gateway.run_gateway(
        gateway.GatewayOptions(port=8123),
        settings=settings,
        server_factory=server_factory,
        wait_db=lambda s: True,
        install_signals=False,
        out=lines.append,
    )
    assert rc == 0
    (server,) = servers
    assert server.ran and (server.host, server.port) == ("127.0.0.1", 8123)
    # S8: no scheduler in this process - no heartbeat is written, and the banner says so
    assert not hb.heartbeat_path(settings).exists()
    assert not [t for t in threading.enumerate() if t.name == "sova-heartbeat"]
    assert not gateway.gateway_state_path(settings).exists()
    text = "\n".join(lines)
    assert "http://127.0.0.1:8123" in text and "mode: PAPER" in text
    assert "served from" in text and "nothing runs the schedule" in text
    assert "test-model" in text and "$3.00/day" in text and "Ctrl-C" in text
    assert text.rstrip().endswith("sova gateway: stopped")
    # the app the server got serves API routes and the dashboard
    client = TestClient(server.app)
    assert client.get("/version").json()["mode"] == "paper"
    assert "<title>sova</title>" in client.get("/").text


def test_run_gateway_cleans_up_when_the_server_raises(tmp_path, quiet_worker):
    settings = _settings(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        gateway.run_gateway(
            gateway.GatewayOptions(port=8124, dashboard=False),
            settings=settings,
            server_factory=lambda app, h, p: FakeServer(
                app, h, p, raise_on_run=KeyboardInterrupt()
            ),
            wait_db=lambda s: True,
            install_signals=False,
            out=lambda line: None,
        )
    assert not gateway.gateway_state_path(settings).exists()


def test_gateway_writes_state_while_running(tmp_path, quiet_worker):
    settings = _settings(tmp_path)
    seen: dict = {}

    class Peeking(FakeServer):
        def run(self):
            seen.update(gateway.read_gateway_state(gateway.gateway_state_path(settings)) or {})

    gateway.run_gateway(
        gateway.GatewayOptions(port=8125, dashboard=False),
        settings=settings,
        server_factory=Peeking,
        wait_db=lambda s: True,
        install_signals=False,
        out=lambda line: None,
    )
    assert seen["pid"] == os.getpid() and seen["port"] == 8125 and "worker" not in seen
    assert seen["dashboard"] == "off" and seen["url"] == "http://127.0.0.1:8125"


def test_gateway_exits_1_when_the_database_never_answers(tmp_path, quiet_worker):
    lines: list[str] = []
    rc = gateway.run_gateway(
        gateway.GatewayOptions(db_wait_s=1),
        settings=_settings(tmp_path),
        server_factory=lambda *a: pytest.fail("no server without a database"),
        wait_db=lambda s: False,
        install_signals=False,
        out=lines.append,
    )
    assert rc == 1 and any("make db-up" in line for line in lines)


def test_gateway_fails_closed_on_token_mode_without_token(tmp_path, quiet_worker):
    lines: list[str] = []
    rc = gateway.run_gateway(
        gateway.GatewayOptions(),
        settings=_settings(tmp_path, api_auth="token"),
        server_factory=lambda *a: pytest.fail("no server with a broken auth config"),
        wait_db=lambda s: True,
        install_signals=False,
        out=lines.append,
    )
    assert rc == 2 and any("SOVA_API_TOKEN" in line for line in lines)


def test_gateway_refuses_a_non_loopback_bind_without_an_access_gate(tmp_path, quiet_worker):
    lines: list[str] = []
    rc = gateway.run_gateway(
        gateway.GatewayOptions(host="0.0.0.0", dashboard=False),
        settings=_settings(tmp_path),
        server_factory=lambda *a: pytest.fail("must not bind"),
        wait_db=lambda s: pytest.fail("must refuse before touching the database"),
        install_signals=False,
        out=lines.append,
    )
    text = "\n".join(lines)
    assert rc == 2 and "refusing to bind 0.0.0.0" in text and "SOVA_API_HOST=127.0.0.1" in text
    # the same bind from Settings (an .env with SOVA_API_HOST=0.0.0.0) is refused too
    rc = gateway.run_gateway(
        gateway.GatewayOptions(dashboard=False),
        settings=_settings(tmp_path, api_host="0.0.0.0"),
        server_factory=lambda *a: pytest.fail("must not bind"),
        wait_db=lambda s: pytest.fail("must refuse before touching the database"),
        install_signals=False,
        out=lines.append,
    )
    assert rc == 2
    # with an access gate it proceeds, loudly
    lines.clear()
    servers: list[FakeServer] = []

    def factory(app, host, port):
        servers.append(FakeServer(app, host, port))
        return servers[-1]

    rc = gateway.run_gateway(
        gateway.GatewayOptions(host="0.0.0.0", dashboard=False),
        settings=_settings(tmp_path, api_auth="token", api_token="t0ken"),
        server_factory=factory,
        wait_db=lambda s: True,
        install_signals=False,
        out=lines.append,
    )
    assert rc == 0 and servers[0].host == "0.0.0.0"
    assert any("WARNING" in line and "exposes" in line for line in lines)
    assert any("bearer token on /api/*" in line for line in lines)


# ------------------------------------------------------------------ the guard


# ------------------------------------------------------------------ dashboard mount
def test_mount_dashboard_serves_assets_and_falls_back_to_index(tmp_path):
    dist = tmp_path / "dist"
    _write_dist(dist)
    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/v0/ping")
    def ping():
        return {"pong": True}

    assert gateway.mount_dashboard(app, dist) is True
    client = TestClient(app)
    assert "<title>sova</title>" in client.get("/").text
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/assets/app.js").text == "console.log('sova')"
    assert client.get("/favicon.ico").content == b"\x00icon"
    # SPA routes -> index.html; API routes stay API
    assert "<title>sova</title>" in client.get("/portfolio/123?tab=orders").text
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/v0/ping").json() == {"pong": True}
    missing = client.get("/api/v0/nope")
    assert missing.status_code == 404 and missing.json() == {"detail": "not found"}
    assert client.get("/api").status_code == 404
    assert client.get("/assets/missing.js").status_code == 404


def test_mount_dashboard_without_a_build_mounts_nothing(tmp_path):
    app = FastAPI()
    assert gateway.mount_dashboard(app, tmp_path / "dist") is False
    assert TestClient(app).get("/").status_code == 404


def test_build_app_modes(tmp_path):
    settings = _settings(tmp_path)
    assert gateway.build_app(settings, dev=True)[1] == "dev"
    assert gateway.build_app(settings, dashboard=False)[1] == "off"
    assert gateway.build_app(settings)[1] == "missing"
    _write_dist(tmp_path / "dist")
    app, mode = gateway.build_app(settings)
    assert mode == "served" and TestClient(app).get("/anything").status_code == 200


# ------------------------------------------------------------------ banner / state
def test_banner_lines_cover_every_mode(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    monkeypatch.setattr(gateway, "model_summary", lambda s: "bedrock: m")
    monkeypatch.setattr(gateway, "budget_summary", lambda s: "$3.00/day")
    text = "\n".join(
        gateway.banner_lines(
            settings, url="http://127.0.0.1:8000", dashboard_mode="missing", version="v0.1.0"
        )
    )
    assert "Sova gateway v0.1.0" in text and "make dash-build" in text
    assert "no heartbeat" in text and "make worker-up" in text  # S8: the worker is elsewhere
    assert "sova:***@" in text  # the database password is redacted
    # a fresh heartbeat from the compose worker shows as such; a stale one is called out
    hb.write_heartbeat(
        hb.heartbeat_path(settings),
        now=NOW,
        scheduler_running=True,
        next_runs=[("ingest.news", NOW)],
    )
    fresh = gateway.worker_summary(settings, now=NOW)
    assert fresh.startswith("compose worker pid") and "1 jobs scheduled" in fresh
    assert "STALE" in gateway.worker_summary(settings, now=NOW + timedelta(hours=1))
    dev = "\n".join(
        gateway.banner_lines(settings, url="http://127.0.0.1:8010", dashboard_mode="dev", now=NOW)
    )
    assert "VITE_API_PROXY=http://127.0.0.1:8010 pnpm dev" in dev and "compose worker pid" in dev
    _write_dist(tmp_path / "dist")
    served = "\n".join(gateway.banner_lines(settings, url="u", dashboard_mode="served"))
    assert "served from" in served and "built" in served
    off = "\n".join(gateway.banner_lines(settings, url="u", dashboard_mode="off"))
    assert "off (--no-dashboard)" in off


def test_gateway_state_roundtrip(tmp_path):
    path = tmp_path / "data" / "gateway.json"
    payload = gateway.write_gateway_state(
        path, port=8000, host="127.0.0.1", dashboard="served", now=NOW
    )
    assert gateway.read_gateway_state(path) == payload
    assert payload["pid"] == os.getpid() and payload["host"] == socket.gethostname()
    assert gateway.live_gateway(_settings(tmp_path.parent / "elsewhere")) is None
    gateway.clear_gateway_state(path)
    assert gateway.read_gateway_state(path) is None
    gateway.clear_gateway_state(path)  # idempotent
    assert not gateway.pid_alive(2**22 - 7) and gateway.pid_alive(os.getpid())


def test_redacted_db_url_hides_the_password():
    assert gateway.redacted_db_url("postgresql+psycopg://sova:hunter2@db:5432/sova") == (
        "postgresql+psycopg://sova:***@db:5432/sova"
    )
    assert gateway.redacted_db_url("not a url at all ://") in (
        "<database url>",
        "not a url at all ://",
    )


# ------------------------------------------------------------------ worker helpers
def test_start_and_stop_worker_helpers(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    monkeypatch.setattr(worker_main, "_ensure_heartbeat_agent", lambda session: None)
    sched = FakeScheduler()
    handle = worker_main.start_worker(sched, settings=settings, register=_fake_register)
    assert sched.started and handle.heartbeat_file == hb.heartbeat_path(settings)
    assert [k for k, _ in handle.next_runs()] == ["ingest.news", "triage"]
    stop = threading.Event()
    beats: list = []
    stop.set()  # one beat, then return
    worker_main.run_heartbeat_loop(handle, stop, 5, beat_fn=lambda *a: beats.append(a))
    assert len(beats) == 1 and beats[0][2] is sched
    worker_main.stop_worker(handle)
    assert sched.stopped
    beat = hb.read_heartbeat(handle.heartbeat_file)
    assert beat is not None and beat["scheduler_running"] is False and beat["health"] == "unhealthy"


# ------------------------------------------------------------------ CLI wiring
def test_cli_gateway_passes_every_option(monkeypatch):
    captured = {}

    def fake_run(opts):
        captured["opts"] = opts
        return 0

    monkeypatch.setattr("sova.gateway.run_gateway", fake_run)
    rc = cli.main(
        [
            "gateway",
            "--port",
            "8010",
            "--host",
            "127.0.0.1",
            "--no-dashboard",
            "--dev",
            "--db-wait",
            "7",
        ]
    )
    assert rc == 0
    opts = captured["opts"]
    assert (opts.port, opts.host, opts.dashboard, opts.dev, opts.db_wait_s) == (
        8010,
        "127.0.0.1",
        False,
        True,
        7,
    )
    assert not hasattr(opts, "worker") and not hasattr(opts, "force")  # S8: gone
    cli.main(["gateway"])
    opts = captured["opts"]
    assert (opts.port, opts.host, opts.dashboard, opts.dev, opts.db_wait_s) == (
        0,
        "",
        True,
        False,
        None,
    )
    with pytest.raises(SystemExit):  # argparse: --no-worker / --force are gone (S8)
        cli.main(["gateway", "--no-worker"])


# ------------------------------------------------------------------ launcher + scripts
def test_launcher_script_is_posix_sh_and_execs_uv():
    script = REPO_ROOT / "scripts" / "sova"
    assert script.is_file() and os.access(script, os.X_OK)
    assert subprocess.run(["sh", "-n", str(script)], capture_output=True).returncode == 0
    text = script.read_text()
    assert (
        text.startswith("#!/bin/sh") and 'exec uv run --project "$repo/backend" sova "$@"' in text
    )
    assert "$(readlink -f" not in text  # GNU-only; the script follows symlinks itself


def test_watchdog_script_ignores_the_gateway_and_checks_host_workers():
    """S8: the gateway never runs the schedule, so the watchdog no longer reads gateway.json;
    it still defers to a live `sova.worker.main` process on the host."""
    script = REPO_ROOT / "scripts" / "worker-watchdog.sh"
    assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0
    text = script.read_text()
    assert "gateway.json" not in text and "pgrep -f" in text and "sova\\.worker\\.main" in text


def test_env_example_and_makefile_mention_the_gateway():
    env = (REPO_ROOT / ".env.example").read_text()
    assert (
        "SOVA_API_AUTH=none" in env and "SOVA_API_TOKEN=" in env and "SOVA_DASHBOARD_DIST=" in env
    )
    make = (REPO_ROOT / "Makefile").read_text()
    for target in ("install-cli:", "dash-build:", "gateway:", "setup:", "doctor:"):
        assert target in make


def test_gateway_state_file_is_cleared_when_the_server_cannot_be_built(tmp_path, quiet_worker):
    """The state file is written before the banner/server; any failure after that point must
    still remove it (a stale data/gateway.json would make the guard refuse the next start)."""
    settings = _settings(tmp_path)
    lines: list[str] = []

    def broken_factory(app, host, port):
        raise OSError("address already in use")

    with pytest.raises(OSError):
        gateway.run_gateway(
            gateway.GatewayOptions(port=8127, dashboard=False),
            settings=settings,
            server_factory=broken_factory,
            wait_db=lambda s: True,
            install_signals=False,
            out=lines.append,
        )
    assert not gateway.gateway_state_path(settings).exists()
    assert any("stopped" in line for line in lines)
