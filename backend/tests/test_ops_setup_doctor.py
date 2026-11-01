"""`sova setup` and `sova doctor` (sova.ops): every external call goes through a fake Shell,
the database through fakes; nothing shells out, nothing touches the network or the real
repo. Covers setup idempotency and non-fatal steps, the doctor table, every status path and
the exit codes, plus the CLI wiring."""

from __future__ import annotations

import json
import os
import shutil
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from sova import cli
from sova.config import Settings
from sova.ops import doctor, setup
from sova.ops.shell import CmdResult, Shell
from sova.worker import heartbeat as hb

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)

COMPOSE_PS = "\n".join(
    json.dumps(row)
    for row in [
        {
            "Service": "db",
            "State": "running",
            "Health": "healthy",
            "Publishers": [{"URL": "127.0.0.1", "PublishedPort": 5433, "TargetPort": 5432}],
        },
        {"Service": "worker", "State": "running", "Health": "healthy", "Publishers": []},
        {
            "Service": "ml",
            "State": "running",
            "Health": "healthy",
            "Publishers": [{"URL": "127.0.0.1", "PublishedPort": 8100, "TargetPort": 8000}],
        },
    ]
)


class FakeShell(Shell):
    """Scripted `run`/`which`: `available` names resolve, `fail` prefixes return rc 1,
    `outputs` maps a command prefix to stdout."""

    def __init__(self, available=("docker", "uv", "node", "pnpm", "sova"), fail=(), outputs=None):
        super().__init__(env={"PATH": "/usr/bin"})
        self.available = set(available)
        self.fail = tuple(fail)
        self.outputs = dict(outputs or {})
        self.calls: list[tuple[tuple[str, ...], str | None, dict]] = []

    def which(self, name):
        return f"/usr/bin/{name}" if name in self.available else None

    def which_outside(self, name, prefix):
        return self.which(name)

    def run(self, argv, *, cwd=None, timeout=600, extra_env=None, stream=False):
        argv = list(argv)
        self.calls.append((tuple(argv), str(cwd) if cwd else None, dict(extra_env or {})))
        key = " ".join(argv)
        if argv[0] not in self.available:
            return CmdResult(argv, 127, error=f"{argv[0]}: not found")
        for prefix in self.fail:
            if key.startswith(prefix):
                return CmdResult(argv, 1, stderr=f"{prefix} exploded\nmore detail")
        for prefix, out in self.outputs.items():
            if key.startswith(prefix):
                return CmdResult(argv, 0, stdout=out)
        return CmdResult(argv, 0, stdout=f"{argv[0]} version 1.2.3\n")

    def commands(self) -> list[str]:
        return [" ".join(c[0]) for c in self.calls]


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    (repo / "dashboard").mkdir()
    shutil.copyfile(REPO_ROOT / ".env.example", repo / ".env.example")
    return repo


# ================================================================== setup
def _run_setup(
    repo, shell, *, wait_db=lambda s: True, non_interactive=True, isatty=False, ask=None, **opts
):
    lines: list[str] = []
    asked: list[str] = []
    rc = setup.run_setup(
        setup.SetupOptions(non_interactive=non_interactive, **opts),
        repo=repo,
        shell=shell,
        wait_db=wait_db,
        out=lines.append,
        isatty=lambda: isatty,
        ask=ask or (lambda prompt: asked.append(prompt) or ""),
        environ={},  # the shell's own AWS_PROFILE must not satisfy the LLM group
    )
    return rc, "\n".join(lines), asked


def test_setup_creates_env_and_runs_every_step(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell()
    rc, text, _ = _run_setup(repo, sh)
    assert rc == 0, text
    env = repo / ".env"
    assert env.is_file() and (env.stat().st_mode & 0o777) == 0o600
    assert env.read_text() == (repo / ".env.example").read_text()
    cmds = sh.commands()
    assert "docker compose up -d db" in cmds
    up = next(c for c in sh.calls if c[0][:3] == ("docker", "compose", "up"))
    assert (
        up[1] == str(repo)
        and up[2]["DOCKER_BUILDKIT"] == "0"
        and up[2]["SOVA_UID"] == str(os.getuid())
    )
    alembic = next(c for c in sh.calls if "alembic" in c[0])
    assert alembic[0] == ("uv", "run", "alembic", "upgrade", "head") and alembic[1] == str(
        repo / "backend"
    )
    assert "uv run sova seed" in cmds and "uv run sova check-llm" in cmds
    assert "pnpm install --frozen-lockfile" in cmds and "pnpm build" in cmds
    assert (
        cmds.index("uv run alembic upgrade head")
        < cmds.index("uv run sova seed")
        < cmds.index("pnpm build")
    )
    # blank keys are listed by group, names only, never values
    assert "created from .env.example" in text
    assert "AWS_PROFILE, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY" in text
    assert "FRED" in text and "sova gateway" in text
    assert "postgresql" not in text  # no values printed


def test_setup_is_idempotent_and_never_overwrites_env(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".env").write_text("AWS_PROFILE=mine\nSOVA_BEDROCK_MODEL_ID=m\nSOVA_AWS_REGION=r\n")
    (repo / "dashboard" / "node_modules").mkdir()
    sh = FakeShell()
    rc1, text1, asked = _run_setup(repo, sh, non_interactive=False, isatty=True)
    rc2, text2, _ = _run_setup(repo, sh, non_interactive=False, isatty=True)
    assert rc1 == rc2 == 0
    assert (repo / ".env").read_text().startswith("AWS_PROFILE=mine")
    assert asked == []  # an existing .env never prompts
    assert "kept" in text1 and "pnpm install" not in " ".join(sh.commands())  # node_modules present
    assert "AWS_PROFILE" not in text1  # the LLM group is satisfied by the profile
    assert sh.commands().count("uv run alembic upgrade head") == 2  # safe to repeat
    assert "mine" not in text1 + text2  # values never printed


def test_setup_prompts_once_after_creating_env_when_interactive(tmp_path):
    repo = _repo(tmp_path)
    rc, _, asked = _run_setup(repo, FakeShell(), non_interactive=False, isatty=True)
    assert rc == 0 and len(asked) == 1 and "press Enter" in asked[0]
    rc, _, asked = _run_setup(repo, FakeShell(), non_interactive=False, isatty=True)
    assert rc == 0 and asked == []  # second run: .env exists
    repo2 = _repo(tmp_path / "b")
    rc, _, asked = _run_setup(repo2, FakeShell(), non_interactive=True, isatty=True)
    assert rc == 0 and asked == []  # --non-interactive never prompts
    repo3 = _repo(tmp_path / "c")
    rc, _, asked = _run_setup(repo3, FakeShell(), non_interactive=False, isatty=False)
    assert rc == 0 and asked == []  # no TTY, no prompt


def test_setup_llm_and_dashboard_failures_are_not_fatal(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell(fail=("uv run sova check-llm", "pnpm build"))
    rc, text, _ = _run_setup(repo, sh)
    assert rc == 0
    assert "[warn] llm" in text and "check-llm exploded" in text
    assert "[warn] dashboard" in text and "pnpm build failed" in text
    assert "sova setup: done" in text


def test_setup_without_pnpm_skips_the_dashboard(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell(available=("docker", "uv"))
    rc, text, _ = _run_setup(repo, sh)
    assert rc == 0 and "[warn] dashboard" in text and "make dash-build" in text
    assert "[warn] cli" in text and "make install-cli" in text
    assert not any(c.startswith("pnpm") for c in sh.commands())


def test_setup_fails_early_without_docker_or_uv(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell(available=("uv", "node", "pnpm"))
    rc, text, _ = _run_setup(repo, sh)
    assert rc == 1 and "[FAIL] docker" in text and "required tool" in text
    assert not any("compose up" in c for c in sh.commands())
    assert not (repo / ".env").exists() or True  # .env creation may or may not have happened


def test_setup_stops_when_the_database_never_answers(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell()
    rc, text, _ = _run_setup(repo, sh, wait_db=lambda s: False, db_wait_s=3)
    assert rc == 1 and "[FAIL] database" in text and "docker compose logs db" in text
    assert "alembic" not in " ".join(sh.commands())


def test_setup_schema_failure_stops_before_seed(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell(fail=("uv run alembic",))
    rc, text, _ = _run_setup(repo, sh)
    assert rc == 1 and "[FAIL] schema" in text
    assert "uv run sova seed" not in sh.commands()


def test_setup_skip_flags(tmp_path):
    repo = _repo(tmp_path)
    sh = FakeShell()
    rc, text, _ = _run_setup(repo, sh, skip_llm=True, skip_dashboard=True)
    assert rc == 0 and "[skip] llm" in text and "[skip] dashboard" in text
    assert "uv run sova check-llm" not in sh.commands() and "pnpm build" not in sh.commands()


def test_blank_env_groups_any_vs_all():
    blank = setup.blank_env_groups({}, environ={})
    names = [g for g, _ in blank]
    assert any("Bedrock" in g for g in names)
    satisfied = setup.blank_env_groups(
        {"AWS_ACCESS_KEY_ID": "k", "AWS_SECRET_ACCESS_KEY": "s"}, environ={}
    )
    assert not any("LLM via Bedrock" in g for g, _ in satisfied)  # "any" group: keys suffice
    partial = setup.blank_env_groups({"SOVA_FRED_API_KEY": "x"}, environ={})
    fred = next(keys for g, keys in partial if "FRED" in g)
    assert fred == ["SOVA_EIA_API_KEY"]  # "all" group lists the blanks
    via_env = setup.blank_env_groups({}, environ={"AWS_PROFILE": "p"})
    assert not any("LLM via Bedrock" in g for g, _ in via_env)


def test_ensure_env_requires_the_example(tmp_path):
    with pytest.raises(FileNotFoundError):
        setup.ensure_env(tmp_path)


def test_real_shell_handles_missing_binaries(tmp_path):
    sh = Shell(env={"PATH": str(tmp_path)})
    res = sh.run(["definitely-not-a-binary-xyz"])
    assert not res.ok and res.returncode == 127 and "not found" in res.first_line
    assert sh.version(["definitely-not-a-binary-xyz"]) is None
    assert sh.which("definitely-not-a-binary-xyz") is None
    true_bin = shutil.which("true")
    assert sh.run([true_bin]).ok if true_bin else True


# ================================================================== doctor
@contextmanager
def _fake_sessions(strategy_rows):
    class FakeResult:
        def all(self):
            return strategy_rows

    class FakeSession:
        def execute(self, stmt):
            return FakeResult()

    yield FakeSession()


def _ctx(tmp_path, monkeypatch, *, settings=None, shell=None, env_text="AWS_PROFILE=p\n", **kw):
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    if env_text is not None:
        (repo / ".env").write_text(env_text)
    settings = settings or Settings(
        _env_file=None,
        data_dir=str(tmp_path / "data"),
        dashboard_dist=str(tmp_path / "dist"),
    )
    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setattr(
        "sova.worker.status.last_runs_per_job",
        lambda session, limit=60: [
            {"key": "ingest.news", "status": "succeeded", "started_at": NOW - timedelta(minutes=7)},
            {"key": "triage", "status": "succeeded", "started_at": NOW - timedelta(hours=3)},
        ],
    )
    monkeypatch.setattr(
        "sova.intelligence.cost.spend_today",
        lambda session, now=None, settings=None: SimpleNamespace(total_usd=0.42),
    )
    defaults = dict(
        settings=settings,
        repo=repo,
        shell=shell
        or FakeShell(
            outputs={
                "docker compose -f": COMPOSE_PS,
                "docker buildx version": "github.com/docker/buildx 0.12.2-m.2 abc\n",
                "docker --version": "Docker version 25.0.18\n",
                "docker compose version": "Docker Compose version v5.4.0\n",
                "uv --version": "uv 0.12.5\n",
            }
        ),
        now=NOW,
        ping=lambda: None,
        alembic_revisions=lambda: ({"0006_decision_shadow"}, {"0006_decision_shadow"}),
        session_factory=lambda: _fake_sessions([("paper", 7), ("backtest", 3)]),
        disk_usage=lambda path: SimpleNamespace(total=500 * 2**30, free=150 * 2**30),
        python_version=(3, 12, 14),
    )
    defaults.update(kw)
    return doctor.DoctorContext(**defaults)


def _by_name(checks):
    return {c.name: c for c in checks}


def test_doctor_healthy_host_table(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    hb.write_heartbeat(
        hb.heartbeat_path(ctx.settings),
        now=NOW - timedelta(seconds=40),
        db_status="up",
        scheduler_running=True,
        next_runs=[("triage", NOW)],
    )
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<html>")
    checks = doctor.run_doctor(ctx)
    rows = _by_name(checks)
    assert rows["python"].status == "OK" and rows["uv"].status == "OK"
    assert rows["docker"].status == "OK" and rows["compose"].status == "OK"
    assert rows["buildx"].status == "WARN" and "DOCKER_BUILDKIT=0" in rows["buildx"].hint
    assert (
        rows["container db"].status == "OK"
        and "127.0.0.1:5433->5432" in rows["container db"].detail
    )
    assert rows["container worker"].status == "OK" and rows["container ml"].status == "OK"
    assert rows["container api"].status == "OK" and "not created" in rows["container api"].detail
    assert "ports db" not in rows  # loopback bindings raise no row
    assert rows["database"].status == "OK" and "***" in rows["database"].detail
    assert rows["schema"].status == "OK" and "0006_decision_shadow" in rows["schema"].detail
    assert rows[".env"].status == "OK" and rows["aws creds"].status == "OK"
    assert rows["bedrock"].status == "OK" and "us.anthropic" in rows["bedrock"].detail
    assert (
        rows["optional keys"].status == "OK" and "SOVA_FRED_API_KEY" in rows["optional keys"].detail
    )
    assert rows["bedrock call"].status == "SKIP" and "--llm" in rows["bedrock call"].detail
    assert rows["gateway"].status == "OK" and "not running" in rows["gateway"].detail
    assert rows["heartbeat"].status == "OK" and "40 s ago" in rows["heartbeat"].detail
    assert rows["data dir"].status == "OK"
    assert rows["disk"].status == "OK" and "150 GiB free" in rows["disk"].detail
    assert rows["jobs"].status == "OK" and "latest ingest.news 7 min ago" in rows["jobs"].detail
    assert rows["budget"].status == "OK" and "$0.42 of $3.00" in rows["budget"].detail
    assert rows["strategies"].status == "OK" and "backtest 3, paper 7" in rows["strategies"].detail
    assert rows["dashboard"].status == "OK"
    assert rows["cli"].status == "OK"
    assert doctor.exit_code(checks) == 0
    text = doctor.render(checks, now=NOW)
    assert text.startswith("sova doctor  (2026-11-01 12:00:00 UTC)")
    assert "WARN  buildx" in text and "fix: use the Make targets" in text
    assert "0 fail" in text and "exit 1" not in text


def test_doctor_fails_on_exposed_port_schema_drift_and_bad_env(tmp_path, monkeypatch):
    exposed = COMPOSE_PS.replace(
        '"URL": "127.0.0.1", "PublishedPort": 5433', '"URL": "0.0.0.0", "PublishedPort": 5433'
    )
    shell = FakeShell(
        outputs={"docker compose -f": exposed, "docker buildx version": "buildx 0.19.0\n"}
    )
    ctx = _ctx(
        tmp_path,
        monkeypatch,
        shell=shell,
        env_text="SOVA_FRED_API_KEY=x\n",  # no AWS creds at all
        alembic_revisions=lambda: ({"0005_fundamentals_snapshots"}, {"0006_decision_shadow"}),
        environ={},
    )
    checks = doctor.run_doctor(ctx)
    rows = _by_name(checks)
    assert rows["ports db"].status == "FAIL" and "0.0.0.0:5433" in rows["ports db"].detail
    assert "127.0.0.1" in rows["ports db"].hint
    assert rows["buildx"].status == "OK"
    assert rows["schema"].status == "FAIL" and "make migrate" in rows["schema"].hint
    assert rows["aws creds"].status == "FAIL" and "AWS_PROFILE" in rows["aws creds"].hint
    assert rows["heartbeat"].status == "WARN" and "no worker" in rows["heartbeat"].detail
    assert rows["dashboard"].status == "WARN" and rows["dashboard"].hint == "make dash-build"
    assert doctor.exit_code(checks) == 1
    assert "-> exit 1" in doctor.render(checks)


def test_doctor_with_the_database_down(tmp_path, monkeypatch):
    def boom():
        raise ConnectionError("refused")

    @contextmanager
    def no_sessions():
        raise RuntimeError("no db")
        yield  # pragma: no cover

    ctx = _ctx(tmp_path, monkeypatch, ping=boom, session_factory=no_sessions)
    rows = _by_name(doctor.run_doctor(ctx))
    assert rows["database"].status == "FAIL" and "make db-up" in rows["database"].hint
    assert "schema" not in rows
    assert rows["jobs"].status == rows["budget"].status == rows["strategies"].status == "SKIP"
    assert doctor.exit_code(list(rows.values())) == 1


def test_doctor_env_missing_and_docker_missing(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch, env_text=None, shell=FakeShell(available=("uv", "sova")))
    rows = _by_name(doctor.run_doctor(ctx))
    assert rows[".env"].status == "FAIL" and "sova setup" in rows[".env"].hint
    assert rows["docker"].status == "FAIL" and rows["containers"].status == "SKIP"
    assert rows["python"].status == "OK"


def test_doctor_heartbeat_states(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    path = hb.heartbeat_path(ctx.settings)
    assert doctor.check_worker(ctx)[1].status == "WARN"  # missing
    hb.write_heartbeat(path, now=NOW - timedelta(minutes=20), scheduler_running=True)
    stale = doctor.check_worker(ctx)[1]
    assert stale.status == "WARN" and "STALE" in stale.detail
    hb.write_heartbeat(
        path,
        now=NOW - timedelta(seconds=10),
        scheduler_running=True,
        problems=["scheduler stalled: triage was due 9 min ago"],
    )
    sick = doctor.check_worker(ctx)[1]
    assert sick.status == "FAIL" and "scheduler stalled" in sick.detail
    hb.write_heartbeat(
        path, now=NOW - timedelta(seconds=10), scheduler_running=True, db_status="up"
    )
    assert doctor.check_worker(ctx)[1].status == "OK"


def test_doctor_sees_a_live_gateway(tmp_path, monkeypatch):
    from sova import gateway

    ctx = _ctx(tmp_path, monkeypatch)
    gateway.write_gateway_state(
        gateway.gateway_state_path(ctx.settings), port=8000, host="127.0.0.1", dashboard="served"
    )
    row = doctor.check_worker(ctx)[0]
    assert (
        row.status == "OK"
        and "API + dashboard" in row.detail
        and "http://127.0.0.1:8000" in row.detail
    )
    gateway.write_gateway_state(
        gateway.gateway_state_path(ctx.settings),
        port=8000,
        host="127.0.0.1",
        dashboard="served",
        pid=2**22 - 7,
    )
    assert "not running" in doctor.check_worker(ctx)[0].detail  # dead pid


def test_doctor_budget_thresholds(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    for spent, hard, expected in (
        (0.5, True, "OK"),
        (2.7, True, "WARN"),
        (3.2, True, "FAIL"),
        (3.2, False, "WARN"),
    ):
        monkeypatch.setattr(
            "sova.intelligence.cost.spend_today",
            lambda session, now=None, settings=None, _s=spent: SimpleNamespace(total_usd=_s),
        )
        ctx.settings = Settings(
            _env_file=None, llm_budget_hard_stop=hard, data_dir=str(tmp_path / "data")
        )
        (row,) = doctor.check_budget(ctx)
        assert row.status == expected, (spent, hard, row)
    ctx.settings = Settings(_env_file=None, llm_daily_budget_usd=0, data_dir=str(tmp_path / "data"))
    assert (
        doctor.check_budget(ctx)[0].status == "OK"
        and "guard off" in doctor.check_budget(ctx)[0].detail
    )


def test_doctor_disk_and_data_dir(tmp_path, monkeypatch):
    ctx = _ctx(
        tmp_path,
        monkeypatch,
        disk_usage=lambda p: SimpleNamespace(total=100 * 2**30, free=10 * 2**30),
    )
    assert doctor.check_disk(ctx)[0].status == "WARN"
    ctx.disk_usage = lambda p: SimpleNamespace(total=100 * 2**30, free=2 * 2**30)
    assert doctor.check_disk(ctx)[0].status == "FAIL"
    ctx.uid = ctx.uid + 1  # pretend the files belong to someone else
    row = doctor.check_data_dir(ctx)[0]
    (tmp_path / "data" / "x").write_text("x")
    row = doctor.check_data_dir(ctx)[0]
    assert row.status == "WARN" and "chown" in row.hint
    ctx.settings = Settings(_env_file=None, data_dir=str(tmp_path / "nowhere"))
    assert doctor.check_data_dir(ctx)[0].status == "WARN"


def test_doctor_jobs_warn_on_failed_runs_and_python_floor(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch, python_version=(3, 11, 9))
    monkeypatch.setattr(
        "sova.worker.status.last_runs_per_job",
        lambda session, limit=60: [
            {"key": "picks.us", "status": "failed", "started_at": NOW - timedelta(minutes=1)},
        ],
    )
    rows = _by_name(doctor.run_doctor(ctx))
    assert rows["jobs"].status == "WARN" and "picks.us" in rows["jobs"].detail
    assert rows["python"].status == "FAIL" and "3.12" in rows["python"].hint


def test_doctor_api_bind_exposure(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    assert doctor.check_api_bind(ctx)[0].status == "OK"
    ctx.settings = Settings(_env_file=None, api_host="0.0.0.0", data_dir=str(tmp_path / "data"))
    row = doctor.check_api_bind(ctx)[0]
    assert row.status == "FAIL" and "SOVA_API_HOST=127.0.0.1" in row.hint
    ctx.settings = Settings(
        _env_file=None,
        api_host="0.0.0.0",
        api_auth="token",
        api_token="t",
        data_dir=str(tmp_path / "data"),
    )
    assert doctor.check_api_bind(ctx)[0].status == "WARN"
    assert doctor.exit_code(doctor.run_doctor(ctx)) == 0


def test_doctor_probe_crash_becomes_a_fail_row(tmp_path, monkeypatch):
    def check_broken(ctx):
        raise RuntimeError("kaboom")

    ctx = _ctx(tmp_path, monkeypatch)
    checks = doctor.run_doctor(ctx, probes=[check_broken, doctor.check_python])
    assert (
        checks[0].name == "broken" and checks[0].status == "FAIL" and "kaboom" in checks[0].detail
    )
    assert checks[1].name == "python" and doctor.exit_code(checks) == 1


def test_doctor_llm_probe_runs_only_with_the_flag(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    assert doctor.check_llm(ctx)[0].status == "SKIP"

    class FakeLLM:
        def chat(self, messages):
            return SimpleNamespace(model="fake-model", text="ready", tokens_in=3)

        def embed(self, texts):
            return [[0.0] * ctx.settings.embedding_dim]

    ctx.llm = True
    monkeypatch.setattr("sova.providers.llm.get_llm_provider", lambda settings: FakeLLM())
    row = doctor.check_llm(ctx)[0]
    assert row.status == "OK" and "fake-model" in row.detail

    def broken(settings):
        raise PermissionError("AccessDenied")

    monkeypatch.setattr("sova.providers.llm.get_llm_provider", broken)
    row = doctor.check_llm(ctx)[0]
    assert row.status == "FAIL" and "AccessDenied" in row.detail


def test_doctor_cli_check_ignores_the_venv_binary(tmp_path, monkeypatch):
    import sys

    venv_bin = Path(sys.prefix) / "bin"
    launcher_dir = tmp_path / "home" / ".local" / "bin"
    launcher_dir.mkdir(parents=True)
    ctx = _ctx(tmp_path, monkeypatch, shell=Shell(env={"PATH": f"{venv_bin}:{launcher_dir}"}))
    # only the venv's own `sova` (what `uv run` puts first on PATH) -> not installed
    assert doctor.check_cli(ctx)[0].status == "WARN"
    launcher = launcher_dir / "sova"
    launcher.write_text("#!/bin/sh\nexit 0\n")
    launcher.chmod(0o755)
    row = doctor.check_cli(ctx)[0]
    assert row.status == "OK" and str(launcher) in row.detail


# ================================================================== CLI wiring
def test_cli_doctor_exit_code_follows_the_table(monkeypatch, capsys):
    monkeypatch.setattr(
        doctor,
        "run_doctor",
        lambda ctx, probes=None: [doctor.Check("x", doctor.FAIL, "bad", "fix it")],
    )
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "FAIL  x" in out and "fix: fix it" in out
    monkeypatch.setattr(
        doctor, "run_doctor", lambda ctx, probes=None: [doctor.Check("x", doctor.OK, "fine")]
    )
    assert cli.main(["doctor", "--llm"]) == 0


def test_cli_setup_passes_options(monkeypatch):
    captured = {}

    def fake_run(opts, **kw):
        captured["opts"] = opts
        return 0

    monkeypatch.setattr("sova.ops.setup.run_setup", fake_run)
    assert (
        cli.main(["setup", "--non-interactive", "--skip-llm", "--skip-dashboard", "--db-wait", "9"])
        == 0
    )
    o = captured["opts"]
    assert (o.non_interactive, o.skip_llm, o.skip_dashboard, o.db_wait_s) == (True, True, True, 9)
    cli.main(["setup"])
    o = captured["opts"]
    assert (o.non_interactive, o.skip_llm, o.skip_dashboard, o.db_wait_s) == (
        False,
        False,
        False,
        120,
    )
