"""P5 M7: the gateway starts the compose `db` container when the database is down, and
`sova service` installs a cron watchdog for the host gateway.

Nothing here touches the real crontab, starts a container or opens a socket: the crontab
is a fake, docker is a fake shell, and the watchdog script runs with `--dry-run` against
files in a temporary directory.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from sova import cli, gateway
from sova.config import Settings
from sova.ops import service
from sova.ops.shell import CmdResult

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "gateway-watchdog.sh"
COMPOSE_URL = "postgresql+psycopg://sova:sova@localhost:5433/sova"


def _settings(tmp_path: Path, **kw) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(tmp_path / "data"),
        dashboard_dist=str(tmp_path / "dist"),
        **kw,
    )


class FakeShell:
    """docker as the gateway uses it: `compose ps` (the running services) and `compose up`."""

    def __init__(self, *, docker: bool = True, ok: bool = True, running: str = ""):
        self.docker, self.ok, self.running = docker, ok, running
        self.ran: list[list[str]] = []

    def which(self, name: str):
        return "/usr/bin/docker" if self.docker and name == "docker" else None

    def run(self, argv, **kw):
        self.ran.append(list(argv))
        if "ps" in argv:
            return CmdResult(list(argv), 0, stdout=self.running)
        if self.ok:
            return CmdResult(list(argv), 0, stdout="Container db Started")
        return CmdResult(list(argv), 1, stderr="Cannot connect to the Docker daemon")


def _down():
    raise ConnectionError("database is down")


# ----------------------------------------------------------------- database autostart
def test_ensure_database_does_nothing_when_the_database_answers(tmp_path):
    shell, lines = FakeShell(), []
    settings = _settings(tmp_path, database_url=COMPOSE_URL)
    state = gateway.ensure_database(settings, ping=lambda: None, shell=shell, out=lines.append)
    assert state == "up" and shell.ran == [] and lines == []


def test_ensure_database_starts_only_a_db_container_that_is_not_running(tmp_path):
    shell, lines = FakeShell(running="worker\n"), []  # the worker runs, the db does not
    settings = _settings(tmp_path, database_url=COMPOSE_URL)
    state = gateway.ensure_database(
        settings, ping=_down, shell=shell, repo=tmp_path, out=lines.append
    )
    assert state == "started"
    compose = ["docker", "compose", "-f", str(tmp_path / "compose.yaml")]
    assert shell.ran == [
        [*compose, "ps", "--status", "running", "--services"],
        # the one service, and never a replacement of an existing container
        [*compose, "up", "-d", "--no-recreate", "db"],
    ]
    text = "\n".join(lines)
    assert "the database is down - starting it: docker compose up -d --no-recreate db" in text
    assert "started the `db` container" in text


def test_ensure_database_leaves_a_running_container_that_does_not_answer_yet(tmp_path):
    """A ping that fails while the container runs (still starting, a blip, too many
    connections) starts nothing: the wait that follows is for that."""
    shell, lines = FakeShell(running="db\nworker\n"), []
    settings = _settings(tmp_path, database_url=COMPOSE_URL)
    state = gateway.ensure_database(settings, ping=_down, shell=shell, out=lines.append)
    assert state == "running"
    assert len(shell.ran) == 1 and "ps" in shell.ran[0] and "up" not in shell.ran[0]
    assert "running but the database does not answer yet" in lines[0]
    assert "nothing started" in lines[0]


def test_ensure_database_leaves_a_database_that_is_not_the_compose_one_alone(tmp_path):
    for url in (
        "postgresql+psycopg://sova:sova@db.example.internal:5432/sova",
        "postgresql+psycopg://sova:sova@localhost:5432/sova",
        "not a url",
    ):
        shell, lines = FakeShell(), []
        settings = _settings(tmp_path, database_url=url)
        state = gateway.ensure_database(settings, ping=_down, shell=shell, out=lines.append)
        assert state == "not_compose" and shell.ran == [], url
        assert "nothing was started" in lines[0]
    assert gateway.is_compose_db(COMPOSE_URL)
    assert gateway.is_compose_db("postgresql+psycopg://sova:sova@127.0.0.1:5433/sova")
    assert not gateway.is_compose_db("postgresql+psycopg://sova:sova@10.0.0.5:5433/sova")


def test_ensure_database_reports_a_missing_docker_and_a_failed_start(tmp_path):
    settings = _settings(tmp_path, database_url=COMPOSE_URL)
    shell, lines = FakeShell(docker=False), []
    assert gateway.ensure_database(settings, ping=_down, shell=shell, out=lines.append) == "failed"
    assert shell.ran == [] and "`docker` is not on PATH" in lines[0]
    shell, lines = FakeShell(ok=False), []
    assert gateway.ensure_database(settings, ping=_down, shell=shell, out=lines.append) == "failed"
    assert "could not start the `db` container: Cannot connect" in lines[-1]


def test_run_gateway_starts_the_database_before_waiting_unless_told_not_to(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway, "model_summary", lambda s: "test-model")
    monkeypatch.setattr(gateway, "budget_summary", lambda s: "$0")
    settings = _settings(tmp_path)
    order: list[str] = []

    class Server:
        def __init__(self, app, host, port):
            self.host, self.should_exit = host, False

        def run(self):
            order.append(f"serve:{self.host}")

    def start_db(s):
        order.append("start_db")
        return "started"

    def wait(seconds):
        order.append("wait")
        return True

    common = dict(
        settings=settings,
        server_factory=Server,
        wait_db=wait,
        install_signals=False,
        out=lambda line: None,
    )
    assert gateway.run_gateway(gateway.GatewayOptions(port=8124), start_db=start_db, **common) == 0
    assert order == ["start_db", "wait", "serve:127.0.0.1"]
    order.clear()
    opts = gateway.GatewayOptions(port=8124, start_db=False)
    assert gateway.run_gateway(opts, start_db=start_db, **common) == 0
    assert order == ["wait", "serve:127.0.0.1"]
    # A caller that injects only its own wait (the older tests) starts nothing.
    order.clear()
    assert gateway.run_gateway(gateway.GatewayOptions(port=8124), **common) == 0
    assert order == ["wait", "serve:127.0.0.1"]
    # The database never answers: exit 1, nothing served.
    order.clear()
    common["wait_db"] = lambda seconds: False
    assert gateway.run_gateway(gateway.GatewayOptions(port=8124), start_db=start_db, **common) == 1
    assert order == ["start_db"]


def test_the_gateway_cli_has_the_no_db_start_flag(monkeypatch):
    seen = {}

    def fake_run(opts):
        seen["opts"] = opts
        return 0

    monkeypatch.setattr(gateway, "run_gateway", fake_run)
    assert cli.main(["gateway", "--no-db-start", "--port", "8125"]) == 0
    assert seen["opts"].start_db is False and seen["opts"].port == 8125
    assert cli.main(["gateway"]) == 0
    assert seen["opts"].start_db is True and seen["opts"].host == ""


# ------------------------------------------------------------------------ sova service
class FakeCrontab:
    def __init__(self, text: str = "", *, fail: bool = False):
        self.text, self.fail = text, fail
        self.writes: list[str] = []

    def read(self) -> str:
        if self.fail:
            raise service.CrontabError("crontab -l failed: permission denied")
        return self.text

    def write(self, text: str) -> None:
        self.writes.append(text)
        self.text = text


OTHER = "0 3 * * * /usr/local/bin/backup.sh\n*/5 * * * * /repo/scripts/worker-watchdog.sh\n"
# Lines that name the watchdog script and are NOT this checkout's own two: another
# checkout's, a commented-out copy, the owner's own variant. They are never removed.
FOREIGN = (
    "*/5 * * * * /srv/other-sova/scripts/gateway-watchdog.sh\n"
    f"# @reboot {REPO_ROOT}/scripts/gateway-watchdog.sh\n"
    f"0 4 * * * {REPO_ROOT}/scripts/gateway-watchdog.sh --dry-run\n"
)


def test_install_adds_two_lines_once_and_keeps_every_other_line():
    tab, lines = FakeCrontab(OTHER + FOREIGN), []
    assert service.install(crontab=tab, out=lines.append) == 0
    script = str(REPO_ROOT / "scripts/gateway-watchdog.sh")
    ours = f"*/5 * * * * {script}\n@reboot {script}\n"
    assert tab.text == OTHER + FOREIGN + ours
    assert any("127.0.0.1" in line for line in lines)
    # Again: still one pair, the other lines untouched and in order.
    assert service.install(crontab=tab, out=lines.append) == 0
    assert tab.text == OTHER + FOREIGN + ours
    assert service.installed(tab.text) == [f"*/5 * * * * {script}", f"@reboot {script}"]
    # Remove takes exactly those two out and nothing that merely names the script.
    assert service.remove(crontab=tab, out=lines.append) == 0
    assert tab.text == OTHER + FOREIGN
    assert service.installed(tab.text) == []


def test_the_crontab_command_is_quoted_and_percent_is_escaped(tmp_path):
    """A checkout under a path with a space or a `%` (cron reads a bare % as a newline)."""
    repo = tmp_path / "my sova 100%"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "gateway-watchdog.sh").write_text("#!/bin/sh\n")
    every, boot = service.entries(repo)
    quoted = "'" + str(repo / "scripts/gateway-watchdog.sh").replace("%", "\\%") + "'"
    assert every == f"*/5 * * * * {quoted}" and boot == f"@reboot {quoted}"
    assert "100\\%" in every and " 100%" not in every
    tab = FakeCrontab(OTHER)
    assert service.install(crontab=tab, repo=repo, out=lambda line: None) == 0
    assert tab.text == OTHER + every + "\n" + boot + "\n"
    assert service.installed(tab.text, repo) == [every, boot]
    assert service.installed(tab.text) == []  # not this checkout's
    # This checkout's remove leaves that one alone; its own remove takes it out.
    assert service.remove(crontab=tab, out=lambda line: None) == 0
    assert tab.text == OTHER + every + "\n" + boot + "\n"
    assert service.remove(crontab=tab, repo=repo, out=lambda line: None) == 0
    assert tab.text == OTHER


def test_dry_run_prints_the_crontab_and_writes_nothing():
    tab, lines = FakeCrontab(OTHER), []
    assert service.install(crontab=tab, dry_run=True, out=lines.append) == 0
    assert tab.writes == [] and tab.text == OTHER
    assert "would become" in lines[0] and "@reboot" in lines[1] and "backup.sh" in lines[1]
    tab = FakeCrontab(service.with_entries(OTHER))
    assert service.remove(crontab=tab, dry_run=True, out=lines.append) == 0
    assert tab.writes == []


def test_remove_takes_only_our_lines_out():
    tab, lines = FakeCrontab(service.with_entries(OTHER)), []
    assert service.remove(crontab=tab, out=lines.append) == 0
    assert tab.text == OTHER and "not stopped" in lines[0]
    empty = FakeCrontab(service.with_entries(""))
    assert service.remove(crontab=empty, out=lines.append) == 0 and empty.text == ""


def test_a_crontab_that_cannot_be_read_or_a_missing_script_is_an_error(tmp_path):
    lines: list[str] = []
    assert service.install(crontab=FakeCrontab(fail=True), out=lines.append) == 1
    assert service.remove(crontab=FakeCrontab(fail=True), out=lines.append) == 1
    assert "permission denied" in lines[0]
    assert service.install(crontab=FakeCrontab(), repo=tmp_path, out=lines.append) == 1
    assert "missing" in lines[-1]


def test_status_and_pause(tmp_path):
    settings = _settings(tmp_path)
    lines: list[str] = []
    assert service.status(settings=settings, crontab=FakeCrontab(OTHER), out=lines.append) == 1
    assert any("NOT installed" in line for line in lines)
    assert any("127.0.0.1 only" in line for line in lines)
    tab = FakeCrontab(service.with_entries(OTHER))
    lines.clear()
    assert service.status(settings=settings, crontab=tab, out=lines.append) == 0
    assert any("installed (2 line(s))" in line for line in lines)
    assert any("gateway    not running (started within 5 min)" in line for line in lines)
    assert service.pause(settings, out=lines.append) == 0
    assert service.pause_path(settings).exists()
    lines.clear()
    assert service.status(settings=settings, crontab=tab, out=lines.append) == 1
    assert any("paused     YES" in line for line in lines)
    assert service.resume(settings, out=lines.append) == 0
    assert not service.pause_path(settings).exists()
    assert service.resume(settings, out=lines.append) == 0  # twice is fine
    # A live gateway is reported.
    gateway.write_gateway_state(
        gateway.gateway_state_path(settings), port=8000, host="127.0.0.1", dashboard="served"
    )
    lines.clear()
    service.status(settings=settings, crontab=tab, out=lines.append)
    assert any(f"running: pid {os.getpid()} at http://127.0.0.1:8000" in line for line in lines)
    lines.clear()
    assert service.status(settings=settings, crontab=FakeCrontab(fail=True), out=lines.append) == 1
    assert any("unreadable" in line for line in lines)


def test_the_crontab_wrapper_reads_an_absent_crontab_as_empty_and_pipes_the_new_one():
    calls = []

    def runner(argv, **kw):
        calls.append((argv, kw.get("input")))
        if argv == ["crontab", "-l"]:
            return subprocess.CompletedProcess(argv, 1, "", "no crontab for tester\n")
        return subprocess.CompletedProcess(argv, 0, "", "")

    tab = service.Crontab(runner=runner)
    assert tab.read() == ""
    tab.write("@reboot x\n")
    assert calls[-1] == (["crontab", "-"], "@reboot x\n")

    def broken(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, "", "crontab: cannot open your crontab")

    with pytest.raises(service.CrontabError):
        service.Crontab(runner=broken).read()
    with pytest.raises(service.CrontabError):
        service.Crontab(runner=broken).write("x")

    def absent(argv, **kw):
        raise FileNotFoundError("crontab")

    with pytest.raises(service.CrontabError):
        service.Crontab(runner=absent).read()
    with pytest.raises(service.CrontabError):
        service.Crontab(runner=absent).write("x")


def test_the_service_cli_calls_the_service(monkeypatch):
    seen = []
    monkeypatch.setattr(service, "install", lambda dry_run=False: seen.append(("i", dry_run)) or 0)
    monkeypatch.setattr(service, "remove", lambda dry_run=False: seen.append(("r", dry_run)) or 0)
    monkeypatch.setattr(service, "status", lambda: seen.append(("s",)) or 1)
    monkeypatch.setattr(service, "pause", lambda: seen.append(("p",)) or 0)
    monkeypatch.setattr(service, "resume", lambda: seen.append(("u",)) or 0)
    assert cli.main(["service", "install", "--dry-run"]) == 0
    assert cli.main(["service", "remove"]) == 0
    assert cli.main(["service", "status"]) == 1
    assert cli.main(["service", "pause"]) == 0
    assert cli.main(["service", "resume"]) == 0
    assert seen == [("i", True), ("r", False), ("s",), ("p",), ("u",)]


# -------------------------------------------------------------------- the watchdog script
def _watchdog(tmp_path: Path, *args: str, **env: str | None) -> subprocess.CompletedProcess:
    """The real script on files under `tmp_path`. `SOVA_GATEWAY_WATCHDOG_PATH_EXTRA` is
    empty for every run, so the script never adds ~/.local/bin or /usr/local/bin to PATH:
    a run that is not a dry run gets the PATH the test gives it and nothing else. A
    variable passed as None is left out of the environment."""
    base: dict[str, str | None] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "SOVA_GATEWAY_LOG": str(tmp_path / "gateway.log"),
        "SOVA_GATEWAY_PAUSE_FILE": str(tmp_path / "gateway.paused"),
        "SOVA_GATEWAY_STATE_FILE": str(tmp_path / "gateway.json"),
        "SOVA_GATEWAY_WATCHDOG_PATH_EXTRA": "",
        # Another checkout's or the owner's own gateway must not decide this test.
        "SOVA_GATEWAY_WATCHDOG_SKIP_PGREP": "1",
        **env,
    }
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=30,
        env={k: v for k, v in base.items() if v is not None},
    )


def _sandbox_bin(tmp_path: Path, *, uv: bool) -> Path:
    """A PATH holding only the tools the script calls, and - when asked - a `uv` that is
    a recorder: it writes its arguments to a file and exits. No real `uv` or `sova` can
    be found, so the script cannot start a gateway."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tools = "bash date mkdir dirname sed head tail tr grep cat wc mv setsid nohup".split()
    for tool in tools:
        found = subprocess.run(["which", tool], capture_output=True, text=True).stdout.strip()
        assert found, tool
        (bin_dir / tool).symlink_to(found)
    if uv:
        fake = bin_dir / "uv"
        fake.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/uv-args"\n')
        fake.chmod(0o755)
    return bin_dir


def test_the_watchdog_would_start_a_loopback_gateway_and_nothing_else(tmp_path):
    done = _watchdog(tmp_path, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "would start: uv run --project" in done.stdout
    assert done.stdout.rstrip().split("(log:")[0].rstrip().endswith("sova gateway --host 127.0.0.1")
    assert not (tmp_path / "gateway.log").exists()  # a dry run writes no log
    # The same through the environment switch.
    done = _watchdog(tmp_path, SOVA_GATEWAY_WATCHDOG_DRY_RUN="1")
    assert "would start" in done.stdout and not (tmp_path / "gateway.log").exists()
    # The bind is fixed in the script: no variable can widen it.
    source = SCRIPT.read_text()
    assert 'BIND_HOST="127.0.0.1"' in source and "0.0.0.0" not in source
    assert source.count("BIND_HOST=") == 1 and "SOVA_API_HOST=" not in source
    assert os.access(SCRIPT, os.X_OK)


def test_the_watchdog_does_nothing_when_paused_or_when_a_gateway_is_alive(tmp_path):
    (tmp_path / "gateway.paused").touch()
    done = _watchdog(tmp_path, "--dry-run")
    assert done.returncode == 0 and "paused" in done.stdout and "would start" not in done.stdout
    (tmp_path / "gateway.paused").unlink()

    # A process whose command line names a gateway, recorded in the state file.
    alive = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)", "sova", "gateway"]
    )
    try:
        (tmp_path / "gateway.json").write_text(f'{{\n "pid": {alive.pid},\n "port": 8000\n}}\n')
        done = _watchdog(tmp_path, "--dry-run")
        assert f"gateway pid {alive.pid} is alive" in done.stdout
        assert "would start" not in done.stdout
    finally:
        alive.kill()
        alive.wait()
    # The same pid, now dead (or reused by something that is not a gateway): start one.
    done = _watchdog(tmp_path, "--dry-run")
    assert "would start" in done.stdout
    (tmp_path / "gateway.json").write_text(f'{{"pid": {os.getpid()}}}')
    done = _watchdog(tmp_path, "--dry-run")
    assert "would start" in done.stdout  # this pytest process is not a gateway


def test_the_watchdog_without_uv_logs_and_fails_instead_of_starting_something_else(tmp_path):
    bin_dir = _sandbox_bin(tmp_path, uv=False)
    done = _watchdog(tmp_path, PATH=str(bin_dir))
    assert done.returncode == 1, done.stderr
    assert "'uv' is not on PATH" in (tmp_path / "gateway.log").read_text()
    # The PATH extension is what cron needs and what the tests switch off.
    source = SCRIPT.read_text()
    assert "SOVA_GATEWAY_WATCHDOG_PATH_EXTRA-$HOME/.local/bin" in source


def test_the_watchdog_starts_uv_with_the_loopback_bind_and_rotates_a_big_log(tmp_path):
    """Not a dry run, with a recorder standing in for `uv`: the command it is given binds
    127.0.0.1, and a log past the size limit is moved to .1 first."""
    import time

    bin_dir = _sandbox_bin(tmp_path, uv=True)
    log = tmp_path / "gateway.log"
    log.write_text("x" * 2000)
    done = _watchdog(tmp_path, PATH=str(bin_dir), SOVA_GATEWAY_LOG_MAX_BYTES="1000")
    assert done.returncode == 0, done.stderr
    for _ in range(50):  # the recorder is detached: wait for its file
        if (tmp_path / "uv-args").exists():
            break
        time.sleep(0.1)
    args = (tmp_path / "uv-args").read_text().split()
    assert args[:2] == ["run", "--project"] and args[-4:] == [
        "sova",
        "gateway",
        "--host",
        "127.0.0.1",
    ]
    assert (tmp_path / "gateway.log.1").read_text() == "x" * 2000
    fresh = log.read_text()
    assert (
        "log rotated" in fresh and "no gateway running; starting" in fresh and "x" * 50 not in fresh
    )
    # Under the limit: appended to, not rotated.
    (tmp_path / "uv-args").unlink()
    done = _watchdog(tmp_path, PATH=str(bin_dir), SOVA_GATEWAY_LOG_MAX_BYTES="1000000")
    assert done.returncode == 0 and log.read_text().startswith(fresh)
    assert (tmp_path / "gateway.log.1").read_text() == "x" * 2000


def test_the_pause_file_is_the_same_file_for_the_cli_and_the_script(tmp_path):
    """With SOVA_DATA_DIR set, `sova service pause` writes where the watchdog looks."""
    data = tmp_path / "elsewhere"
    settings = _settings(tmp_path).model_copy(update={"data_dir": str(data)})
    unset = dict(SOVA_GATEWAY_LOG=None, SOVA_GATEWAY_PAUSE_FILE=None, SOVA_GATEWAY_STATE_FILE=None)
    done = _watchdog(tmp_path, "--dry-run", SOVA_DATA_DIR=str(data), **unset)
    assert f"(log: {service.log_path(settings)})" in done.stdout and "would start" in done.stdout
    assert service.pause(settings, out=lambda line: None) == 0
    assert service.pause_path(settings) == data / "gateway.paused"
    done = _watchdog(tmp_path, "--dry-run", SOVA_DATA_DIR=str(data), **unset)
    assert f"paused ({data}/gateway.paused)" in done.stdout and "would start" not in done.stdout
    # A relative value is taken from the repository root by both.
    relative = _settings(tmp_path).model_copy(update={"data_dir": "data-x"})
    assert service.pause_path(relative) == REPO_ROOT / "data-x" / "gateway.paused"
    done = _watchdog(tmp_path, "--dry-run", SOVA_DATA_DIR="data-x", **unset)
    assert f"(log: {REPO_ROOT}/data-x/gateway.log)" in done.stdout
    # Without the variable: <repo>/.env's SOVA_DATA_DIR if it has one, else <repo>/data.
    default = service.pause_path(Settings(_env_file=None))
    assert default == REPO_ROOT / "data" / "gateway.paused"
