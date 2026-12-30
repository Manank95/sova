"""`sova setup [--non-interactive]`: from a fresh clone to a working install, idempotently.

    tools      docker + compose, uv, node + pnpm (presence and versions)
    .env       created from .env.example when missing (NEVER overwritten); blank keys listed
               by what they unlock - names only, values are never printed
    database   `docker compose up -d db`, then wait until Postgres answers
    schema     `alembic upgrade head`
    seed       `sova seed` (sources, instruments, entities, versioned skills)
    LLM        `sova check-llm` - reported, never fatal (fill .env and re-run)
    dashboard  `pnpm install` (first time) + `pnpm build` when pnpm is present
    next       `sova gateway`

Every step is safe to repeat: compose `up -d` on a running db is a no-op, alembic and the
seed are idempotent, pnpm rebuilds the same bundle. External calls go through
`sova.ops.shell.Shell` so the tests stub them.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from sova.config import REPO_ROOT
from sova.ops.shell import Shell

# (what the keys unlock, keys, how many of them are needed: "any" = at least one, "all")
ENV_GROUPS: list[tuple[str, list[str], str]] = [
    (
        "LLM via Bedrock - triage, research swarms, the strategies that ask a model",
        ["AWS_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"],
        "any",
    ),
    ("Bedrock model + region", ["SOVA_BEDROCK_MODEL_ID", "SOVA_AWS_REGION"], "all"),
    ("macro / official data (FRED, EIA)", ["SOVA_FRED_API_KEY", "SOVA_EIA_API_KEY"], "all"),
    (
        "extra market data & news (optional: yfinance, RSS, GDELT and EDGAR need no key)",
        [
            "SOVA_TIINGO_API_KEY",
            "SOVA_MARKETAUX_API_KEY",
            "SOVA_ALPHAVANTAGE_API_KEY",
            "SOVA_TWELVEDATA_API_KEY",
            "SOVA_MASSIVE_API_KEY",
        ],
        "all",
    ),
    (
        "Alpaca paper broker (optional: the sim broker needs nothing)",
        ["SOVA_ALPACA_API_KEY", "SOVA_ALPACA_API_SECRET"],
        "all",
    ),
    ("Jev decision-model shadow trial (optional)", ["SOVA_TYPESAFE_API_KEY"], "all"),
]

OK, WARN, FAIL, SKIP = "ok", "warn", "FAIL", "skip"


@dataclass
class SetupOptions:
    non_interactive: bool = False
    skip_llm: bool = False
    skip_dashboard: bool = False
    db_wait_s: int = 120


@dataclass
class SetupReport:
    lines: list[str] = field(default_factory=list)
    failures: int = 0

    def step(self, status: str, name: str, detail: str = "") -> None:
        if status == FAIL:
            self.failures += 1
        self.lines.append(f"[{status:>4}] {name:<12} {detail}".rstrip())


def env_values(path: Path) -> dict[str, str]:
    from dotenv import dotenv_values

    return {k: (v or "") for k, v in dotenv_values(path).items()}


def blank_env_groups(
    values: dict[str, str], environ: dict[str, str] | None = None
) -> list[tuple[str, list[str]]]:
    """[(group, blank keys)] for every group that is not satisfied by .env or the process
    environment ("any" groups need one key, "all" groups list each blank one). Names only."""
    environ = os.environ if environ is None else environ
    out: list[tuple[str, list[str]]] = []
    for group, keys, need in ENV_GROUPS:
        present = [k for k in keys if (values.get(k) or environ.get(k) or "").strip()]
        blank = [k for k in keys if k not in present]
        if need == "any" and present:
            continue
        if blank:
            out.append((group, blank))
    return out


def ensure_env(repo: Path) -> tuple[bool, Path]:
    """Create <repo>/.env from .env.example when missing. Never overwrites. (created, path)."""
    env = repo / ".env"
    if env.exists():
        return False, env
    example = repo / ".env.example"
    if not example.is_file():
        raise FileNotFoundError(f"{example} is missing; cannot create .env")
    shutil.copyfile(example, env)
    os.chmod(env, 0o600)
    return True, env


def _compose_env(repo: Path) -> dict[str, str]:
    """What the Makefile exports for every compose call: run containers as the host user and
    use the classic builder (this host's buildx predates what compose v5 wants)."""
    env = {
        "SOVA_UID": str(os.getuid()),
        "SOVA_GID": str(os.getgid()),
    }
    env.setdefault("DOCKER_BUILDKIT", os.environ.get("DOCKER_BUILDKIT", "0"))
    return env


def run_setup(
    opts: SetupOptions,
    *,
    repo: Path = REPO_ROOT,
    shell: Shell | None = None,
    wait_db: Callable[[float], bool] | None = None,
    out: Callable[[str], None] = print,
    isatty: Callable[[], bool] = sys.stdin.isatty,
    ask: Callable[[str], str] = input,
    environ: dict[str, str] | None = None,
) -> int:
    sh = shell or Shell()
    environ = dict(os.environ) if environ is None else environ
    report = SetupReport()
    backend = repo / "backend"
    dashboard = repo / "dashboard"
    out("sova setup: checking tools, .env, database, schema, seed, LLM, dashboard\n")

    # --- 1. tools -------------------------------------------------------------------------
    hard_missing = False
    for name, argv, required, hint in (
        ("docker", ["docker", "--version"], True, "install Docker Engine (compose v2 included)"),
        ("compose", ["docker", "compose", "version"], True, "Docker Compose v2 plugin"),
        ("uv", ["uv", "--version"], True, "https://docs.astral.sh/uv/ (curl -LsSf ... | sh)"),
        ("node", ["node", "--version"], False, "Node 22 (dashboard only; API works without)"),
        ("pnpm", ["pnpm", "--version"], False, "corepack enable && corepack prepare pnpm@latest"),
    ):
        version = sh.version(argv) if sh.which(argv[0]) else None
        if version:
            report.step(OK, name, version)
        elif required:
            hard_missing = True
            report.step(FAIL, name, f"not found - {hint}")
        else:
            report.step(WARN, name, f"not found - {hint}")
    have_pnpm = bool(sh.which("pnpm")) and bool(sh.which("node"))

    # --- 2. .env ----------------------------------------------------------------------------
    try:
        created, env_path = ensure_env(repo)
    except FileNotFoundError as exc:
        report.step(FAIL, ".env", str(exc))
        hard_missing = True
        created, env_path = False, repo / ".env"
    else:
        report.step(
            OK, ".env", "created from .env.example (fill it in)" if created else f"{env_path} kept"
        )
        for group, blank in blank_env_groups(env_values(env_path), environ):
            report.step(SKIP, "blank", f"{group}: {', '.join(blank)}")
    for line in report.lines:
        out(line)
    report.lines.clear()
    if hard_missing:
        out("\nsova setup: a required tool or file is missing (FAIL above); fix it and re-run.")
        return 1
    if created and not opts.non_interactive and isatty():
        out(f"\n{env_path} was just created. Fill in the keys you have (AWS first), save, then")
        ask("press Enter to continue (Ctrl-C to stop; `sova setup` resumes where it left off) ")

    # --- 3. database ------------------------------------------------------------------------
    res = sh.run(
        ["docker", "compose", "up", "-d", "db"],
        cwd=repo,
        extra_env=_compose_env(repo),
        timeout=600,
    )
    if not res.ok:
        report.step(FAIL, "database", f"docker compose up -d db failed: {res.first_line}")
        for line in report.lines:
            out(line)
        return 1
    from sova.worker.main import wait_for_db

    waiter = wait_db or wait_for_db
    if waiter(opts.db_wait_s):
        report.step(OK, "database", "Postgres (pgvector) answering on the configured URL")
    else:
        report.step(FAIL, "database", f"no answer after {opts.db_wait_s}s: docker compose logs db")
        for line in report.lines:
            out(line)
        return 1

    # --- 4. schema --------------------------------------------------------------------------
    res = sh.run(["uv", "run", "alembic", "upgrade", "head"], cwd=backend, timeout=600)
    if res.ok:
        report.step(OK, "schema", "alembic upgrade head")
    else:
        report.step(FAIL, "schema", f"alembic upgrade head failed: {res.first_line}")
        for line in report.lines:
            out(line)
        return 1

    # --- 5. seed ----------------------------------------------------------------------------
    res = sh.run(["uv", "run", "sova", "seed"], cwd=backend, timeout=900)
    if res.ok:
        report.step(OK, "seed", res.first_line or "sources, instruments, entities, skills")
    else:
        report.step(FAIL, "seed", f"sova seed failed: {res.first_line}")

    # --- 6. LLM (never fatal) ---------------------------------------------------------------
    if opts.skip_llm:
        report.step(SKIP, "llm", "--skip-llm")
    else:
        res = sh.run(["uv", "run", "sova", "check-llm"], cwd=backend, timeout=300)
        if res.ok:
            report.step(OK, "llm", "chat + embedding call succeeded (sova check-llm)")
        else:
            report.step(
                WARN,
                "llm",
                "sova check-llm failed - fill AWS_PROFILE (or keys) + SOVA_BEDROCK_MODEL_ID in "
                f".env, then `sova doctor --llm`; last line: {res.first_line}",
            )

    # --- 7. dashboard -----------------------------------------------------------------------
    if opts.skip_dashboard:
        report.step(SKIP, "dashboard", "--skip-dashboard")
    elif not have_pnpm:
        report.step(WARN, "dashboard", "pnpm/node missing - API only until `make dash-build`")
    else:
        ok = True
        if not (dashboard / "node_modules").is_dir():
            res = sh.run(["pnpm", "install", "--frozen-lockfile"], cwd=dashboard, timeout=1200)
            ok = res.ok
            if not ok:
                report.step(WARN, "dashboard", f"pnpm install failed: {res.first_line}")
        if ok:
            res = sh.run(["pnpm", "build"], cwd=dashboard, timeout=1200)
            if res.ok:
                report.step(OK, "dashboard", f"built {dashboard / 'dist'}")
            else:
                report.step(WARN, "dashboard", f"pnpm build failed: {res.first_line}")

    # --- 8. launcher ------------------------------------------------------------------------
    if sh.which("sova"):
        report.step(OK, "cli", f"`sova` on PATH: {sh.which('sova')}")
    else:
        report.step(WARN, "cli", "`sova` is not on PATH - run `make install-cli` once")

    for line in report.lines:
        out(line)
    out("")
    if report.failures:
        out(f"sova setup: {report.failures} step(s) failed; fix and re-run (safe to repeat)")
        return 1
    out("sova setup: done. Next:")
    out("  sova doctor            # verify everything (add --llm for a real Bedrock call)")
    out("  sova gateway           # dashboard + API + scheduler in this terminal (Ctrl-C stops)")
    out("  make worker-up         # ... or the headless compose worker instead (never both)")
    return 0
