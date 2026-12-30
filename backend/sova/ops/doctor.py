"""`sova doctor [--llm]`: verify the install and diagnose problems - a table of checks, each
OK / WARN / FAIL / SKIP with a fix hint, exit 1 when anything FAILs.

No network except the database and, only with `--llm`, one tiny Bedrock chat + embedding
call (the `sova check-llm` probe). Everything else is local: tool versions, `docker compose
ps`, the heartbeat and gateway state files, `.env` key NAMES (values are never printed),
disk and permissions, and read-only queries against Postgres (alembic head, last run per
job, today's spend, strategies by status). Every probe is a function taking a
`DoctorContext` so tests inject fakes; a probe that raises becomes a FAIL row, never a
crash.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sova.config import REPO_ROOT, Settings, get_settings
from sova.ops.setup import blank_env_groups, env_values
from sova.ops.shell import Shell

OK, WARN, FAIL, SKIP = "OK", "WARN", "FAIL", "SKIP"
LOOPBACK = ("127.0.0.1", "::1", "localhost")
MIN_PYTHON = (3, 12)
MIN_BUILDX = (0, 17)
DISK_WARN_PCT = 15.0
DISK_FAIL_PCT = 5.0


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""
    hint: str = ""


@dataclass
class DoctorContext:
    settings: Settings
    repo: Path = REPO_ROOT
    shell: Shell = field(default_factory=Shell)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    llm: bool = False
    environ: dict = field(default_factory=lambda: dict(os.environ))
    python_version: tuple = field(default_factory=lambda: tuple(sys.version_info[:3]))
    # Database access, injectable: `session_factory()` is a context manager yielding a
    # Session; `ping()` raises when Postgres does not answer.
    session_factory: Callable | None = None
    ping: Callable[[], None] | None = None
    alembic_revisions: Callable[[], tuple[set[str], set[str]]] | None = None
    disk_usage: Callable[[str], object] = shutil.disk_usage
    uid: int = field(default_factory=os.getuid)

    def env_path(self) -> Path:
        return self.repo / ".env"

    def data_dir(self) -> Path:
        from sova.worker.heartbeat import data_dir

        return data_dir(self.settings)

    def sessions(self):
        if self.session_factory is not None:
            return self.session_factory()
        from sova.db import session_scope

        return session_scope()

    def ping_db(self) -> None:
        if self.ping is not None:
            self.ping()
            return
        from sova.worker.main import ping_db

        ping_db()


# ----------------------------------------------------------------------------- helpers
def _parse_version(text: str) -> tuple[int, ...]:
    import re

    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not m:
        return ()
    return tuple(int(g) for g in m.groups() if g is not None)


def _age(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{seconds // 60} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86400:.1f} d"


def alembic_revisions_live(ctx: DoctorContext) -> tuple[set[str], set[str]]:
    """(current revisions in the database, heads in backend/migrations)."""
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from sova.db import get_engine

    cfg = Config(str(ctx.repo / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ctx.repo / "backend" / "migrations"))
    heads = set(ScriptDirectory.from_config(cfg).get_heads())
    with get_engine().connect() as conn:
        current = set(MigrationContext.configure(conn).get_current_heads())
    return current, heads


# ----------------------------------------------------------------------------- probes
def check_python(ctx: DoctorContext) -> list[Check]:
    v = ".".join(str(p) for p in ctx.python_version[:3])
    if tuple(ctx.python_version[:2]) >= MIN_PYTHON:
        rows = [Check("python", OK, v)]
    else:
        rows = [Check("python", FAIL, v, "Sova needs Python >= 3.12 (uv python install 3.12)")]
    uv = ctx.shell.version(["uv", "--version"]) if ctx.shell.which("uv") else None
    rows.append(
        Check("uv", OK, uv) if uv else Check("uv", FAIL, "not found", "https://docs.astral.sh/uv/")
    )
    return rows


def check_docker(ctx: DoctorContext) -> list[Check]:
    rows: list[Check] = []
    if not ctx.shell.which("docker"):
        return [Check("docker", FAIL, "not found", "install Docker Engine with the compose plugin")]
    docker = ctx.shell.version(["docker", "--version"])
    rows.append(
        Check("docker", OK, docker)
        if docker
        else Check("docker", FAIL, "docker --version failed", "is the Docker daemon running?")
    )
    compose = ctx.shell.version(["docker", "compose", "version"])
    rows.append(
        Check("compose", OK, compose)
        if compose
        else Check("compose", FAIL, "docker compose not available", "Docker Compose v2 plugin")
    )
    buildx = ctx.shell.version(["docker", "buildx", "version"])
    bv = _parse_version(buildx or "")
    if not buildx:
        rows.append(
            Check(
                "buildx",
                WARN,
                "not available",
                "image builds fall back to the classic builder: keep DOCKER_BUILDKIT=0 (the "
                "Makefile sets it)",
            )
        )
    elif bv and bv < MIN_BUILDX:
        rows.append(
            Check(
                "buildx",
                WARN,
                f"{'.'.join(map(str, bv))} < {'.'.join(map(str, MIN_BUILDX))} that compose v5 "
                "wants for `compose build`",
                "use the Make targets (they export DOCKER_BUILDKIT=0) or prefix hand-run builds "
                "with DOCKER_BUILDKIT=0",
            )
        )
    else:
        rows.append(Check("buildx", OK, buildx))
    return rows


def _compose_rows(ctx: DoctorContext) -> list[dict] | None:
    import json

    res = ctx.shell.run(
        ["docker", "compose", "-f", str(ctx.repo / "compose.yaml"), "ps", "-a", "--format", "json"],
        timeout=30,
    )
    if not res.ok:
        return None
    rows: list[dict] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        rows.extend(parsed if isinstance(parsed, list) else [parsed])
    return [r for r in rows if isinstance(r, dict)]


def check_containers(ctx: DoctorContext) -> list[Check]:
    if not ctx.shell.which("docker"):
        return [Check("containers", SKIP, "docker not found")]
    rows = _compose_rows(ctx)
    if rows is None:
        return [Check("containers", FAIL, "docker compose ps failed", "is the Docker daemon up?")]
    by_service = {r.get("Service"): r for r in rows}
    out: list[Check] = []
    for service, required in (("db", True), ("worker", False), ("ml", False), ("api", False)):
        row = by_service.get(service)
        if row is None:
            if required:
                out.append(Check(f"container {service}", FAIL, "absent", "make db-up"))
            else:
                out.append(Check(f"container {service}", OK, "not created (optional)"))
            continue
        state, health = row.get("State", "?"), row.get("Health") or ""
        detail = f"{state}{' (' + health + ')' if health else ''}"
        ports = ", ".join(
            f"{p.get('URL') or '*'}:{p.get('PublishedPort')}->{p.get('TargetPort')}"
            for p in row.get("Publishers") or []
            if p.get("PublishedPort")
        )
        if ports:
            detail += f"  {ports}"
        if state != "running":
            if required:
                out.append(Check(f"container {service}", FAIL, detail, "make db-up"))
            else:
                hint = "make worker-up (or run `sova gateway`)" if service == "worker" else ""
                out.append(Check(f"container {service}", OK, f"{detail} - not running", hint))
        elif health == "unhealthy":
            out.append(
                Check(
                    f"container {service}",
                    FAIL,
                    detail,
                    f"docker compose logs --tail 50 {service}; make {service}-status"
                    if service == "worker"
                    else f"docker compose logs --tail 50 {service}",
                )
            )
        else:
            out.append(Check(f"container {service}", OK, detail))
        exposed = [
            p
            for p in row.get("Publishers") or []
            if p.get("PublishedPort") and (p.get("URL") or "") not in LOOPBACK
        ]
        if exposed:
            out.append(
                Check(
                    f"ports {service}",
                    FAIL,
                    "published beyond loopback: "
                    + ", ".join(
                        f"{p.get('URL') or '0.0.0.0'}:{p.get('PublishedPort')}" for p in exposed
                    ),
                    "bind to 127.0.0.1 in compose.yaml (loopback-only exposure rule)",
                )
            )
    return out


def check_database(ctx: DoctorContext) -> list[Check]:
    from sova.gateway import redacted_db_url

    try:
        ctx.ping_db()
    except Exception as exc:
        return [
            Check(
                "database",
                FAIL,
                f"{redacted_db_url(ctx.settings.database_url)}: {type(exc).__name__}",
                "make db-up (then `sova doctor` again)",
            )
        ]
    rows = [Check("database", OK, redacted_db_url(ctx.settings.database_url))]
    try:
        current, heads = (ctx.alembic_revisions or (lambda: alembic_revisions_live(ctx)))()
    except Exception as exc:
        rows.append(Check("schema", FAIL, f"alembic check failed: {type(exc).__name__}: {exc}"))
        return rows
    if current == heads and heads:
        rows.append(Check("schema", OK, f"alembic at head {', '.join(sorted(heads))}"))
    else:
        rows.append(
            Check(
                "schema",
                FAIL,
                f"database at {', '.join(sorted(current)) or 'nothing'}, code head "
                f"{', '.join(sorted(heads)) or '?'}",
                "make migrate (alembic upgrade head)",
            )
        )
    return rows


def check_env(ctx: DoctorContext) -> list[Check]:
    path = ctx.env_path()
    if not path.is_file():
        return [Check(".env", FAIL, f"{path} missing", "sova setup (copies .env.example)")]
    values = env_values(path)
    rows = [Check(".env", OK, f"{path} ({len([v for v in values.values() if v])} keys set)")]
    s = ctx.settings
    if s.llm_provider == "anthropic":
        from sova.providers.llm import describe_llm

        key_set = bool(
            (values.get("ANTHROPIC_API_KEY") or ctx.environ.get("ANTHROPIC_API_KEY") or "").strip()
        )
        info = describe_llm(s, ctx.environ)
        backup_on = str(info["backup"]).startswith("on")
        if key_set:  # the name and where it was found - never the value
            where = ".env" if (values.get("ANTHROPIC_API_KEY") or "").strip() else "environment"
            rows.append(_anthropic_key_row(s.anthropic_key_expires, where, ctx.now.date()))
        else:
            rows.append(
                Check(
                    "anthropic key",
                    WARN if backup_on else FAIL,
                    "ANTHROPIC_API_KEY missing"
                    + (" - every chat call is answered by the Bedrock backup" if backup_on else ""),
                    "add ANTHROPIC_API_KEY=... to the repo-root .env, then make worker-up",
                )
            )
        rows.append(Check("llm chat", OK, info["chat"]))
        from sova.providers.llm import anthropic_state

        state = anthropic_state(s)  # written by the worker / CLI; read without a call
        if state.get("status") == "down":
            rows.append(
                Check(
                    "anthropic state",
                    FAIL if state["persistent"] else WARN,
                    info["state"],
                    "fix ANTHROPIC_API_KEY / billing in the Claude Console, then `sova "
                    "check-llm` (a successful call clears this); the backup bills at "
                    "Bedrock rates"
                    if state["persistent"]
                    else "a passing outage; clears on the next successful Anthropic call",
                )
            )
        elif state:
            rows.append(Check("anthropic state", OK, f"last attempt ok at {state.get('at')}"))
        rows.append(Check("llm backup", OK, info["backup"]))
    if s.llm_provider in ("bedrock", "anthropic"):  # anthropic embeds on Bedrock Titan
        creds = any(
            (values.get(k) or ctx.environ.get(k) or "").strip()
            for k in ("AWS_PROFILE", "AWS_ACCESS_KEY_ID")
        )
        rows.append(
            Check(
                "aws creds",
                OK,
                "AWS_PROFILE or access keys present"
                + (" (Titan embeddings + backup)" if s.llm_provider == "anthropic" else ""),
            )
            if creds
            else Check(
                "aws creds",
                FAIL,
                "neither AWS_PROFILE nor AWS_ACCESS_KEY_ID set",
                'docs/operations.md "Headless AWS credentials"; set AWS_PROFILE in .env',
            )
        )
        rows.append(
            Check(
                "bedrock",
                OK,
                f"{s.bedrock_model_id} / {s.bedrock_embed_model_id} in {s.aws_region}"
                + (
                    f"; fallback {s.bedrock_fallback_model_id}"
                    if s.bedrock_fallback_model_id
                    and s.bedrock_fallback_model_id != s.bedrock_model_id
                    else ""
                ),
            )
            if s.bedrock_model_id and s.aws_region
            else Check("bedrock", FAIL, "SOVA_BEDROCK_MODEL_ID / SOVA_AWS_REGION blank", ".env")
        )
    else:
        rows.append(Check("llm provider", OK, s.llm_provider))
    blank = blank_env_groups(values, ctx.environ)
    optional = [(g, keys) for g, keys in blank if "optional" in g or "FRED" in g]
    if optional:
        rows.append(
            Check(
                "optional keys",
                OK,
                "blank: " + "; ".join(f"{', '.join(k)}" for _, k in optional),
                "blank keys only disable that source (never fatal)",
            )
        )
    else:
        rows.append(Check("optional keys", OK, "every optional source has a key"))
    return rows


def check_api_bind(ctx: DoctorContext) -> list[Check]:
    """`sova api` / `sova gateway` bind SOVA_API_HOST; anything but loopback with no access
    gate is an exposure (exposure rule) - the gateway refuses it, `make api` only warns."""
    s = ctx.settings
    auth = (getattr(s, "api_auth", "none") or "none").lower()
    where = f"SOVA_API_HOST={s.api_host} port {s.api_port}, SOVA_API_AUTH={auth}"
    if s.api_host in LOOPBACK:
        return [Check("api bind", OK, where)]
    if auth == "none":
        return [
            Check(
                "api bind",
                FAIL,
                where + " - reachable beyond this machine with no access gate",
                "set SOVA_API_HOST=127.0.0.1 in .env (reach it with ssh -L), or "
                "SOVA_API_AUTH=token",
            )
        ]
    return [Check("api bind", WARN, where + " - non-loopback; /api/* gated, bundle public")]


def check_llm(ctx: DoctorContext) -> list[Check]:
    if ctx.settings.llm_provider == "anthropic":
        return _check_llm_anthropic(ctx)
    if not ctx.llm:
        return [
            Check(
                "bedrock call",
                SKIP,
                "pass --llm for one tiny chat + embedding call (a fraction of a cent)",
            )
        ]
    try:
        from sova.providers.llm import get_llm_provider

        llm = get_llm_provider(ctx.settings)
        resp = llm.chat([{"role": "user", "content": "Reply with the single word: ready"}])
        vec = llm.embed(["crude oil supply shock"])[0]
    except Exception as exc:
        return [
            Check(
                "bedrock call",
                FAIL,
                f"{type(exc).__name__}: {str(exc).splitlines()[0][:120]}",
                "model access enabled for both ids in the region? credentials valid "
                "(aws sso login / the sova-worker profile)?",
            )
        ]
    if len(vec) != ctx.settings.embedding_dim:
        return [
            Check(
                "bedrock call",
                FAIL,
                f"embedding dim {len(vec)} != {ctx.settings.embedding_dim}",
                "SOVA_EMBEDDING_DIM must match the vector columns (ADR-0002)",
            )
        ]
    fallback_from = (getattr(resp, "raw", None) or {}).get("fallback_from")
    if fallback_from:
        return [
            Check(
                "bedrock call",
                WARN,
                f"{fallback_from} is not available for this account; chat used the "
                f"fallback {resp.model}; embed dim {len(vec)}",
                "Bedrock account entitlement (not IAM): Model access + Anthropic first-time-use "
                "form + payment method, then AWS Support (lesson 0016)",
            )
        ]
    return [Check("bedrock call", OK, f"chat {resp.model} ok; embed dim {len(vec)}")]


def _check_llm_anthropic(ctx: DoctorContext) -> list[Check]:
    """`--llm` on the anthropic provider: chat on the Anthropic API, embedding on Bedrock
    Titan; a reply that came from the Bedrock backup is a WARN naming the reason."""
    if not ctx.llm:
        return [
            Check(
                "llm call",
                SKIP,
                "pass --llm for one tiny Anthropic chat + Bedrock Titan embedding call",
            )
        ]
    try:
        from sova.providers.llm import get_llm_provider

        llm = get_llm_provider(ctx.settings)
        resp = llm.chat([{"role": "user", "content": "Reply with the single word: ready"}])
        vec = llm.embed(["crude oil supply shock"])[0]
    except Exception as exc:
        return [
            Check(
                "llm call",
                FAIL,
                f"{type(exc).__name__}: {str(exc).splitlines()[0][:120]}",
                "chat: ANTHROPIC_API_KEY valid, model id available to the key? embeddings: "
                "Bedrock Titan access + AWS credentials (the sova-worker profile)?",
            )
        ]
    if len(vec) != ctx.settings.embedding_dim:
        return [
            Check(
                "llm call",
                FAIL,
                f"embedding dim {len(vec)} != {ctx.settings.embedding_dim}",
                "SOVA_EMBEDDING_DIM must match the vector columns (ADR-0002)",
            )
        ]
    raw = getattr(resp, "raw", None) or {}
    if raw.get("backup_for"):
        return [
            Check(
                "llm call",
                FAIL if raw.get("backup_kind") in ("auth", "billing") else WARN,
                f"anthropic did not answer ({raw.get('backup_reason')}); chat came from the "
                f"{raw.get('provider')} backup as {resp.model}; embed dim {len(vec)}",
                "fix the cause (key, billing, outage) - the backup bills at Bedrock rates",
            )
        ]
    return [
        Check(
            "llm call",
            OK,
            f"chat anthropic {resp.model} ok; embed bedrock dim {len(vec)}",
        )
    ]


def check_worker(ctx: DoctorContext) -> list[Check]:
    from sova.gateway import live_gateway
    from sova.worker import heartbeat as hb

    rows: list[Check] = []
    gw = live_gateway(ctx.settings)
    if gw:
        rows.append(
            Check(
                "gateway",
                OK,
                f"pid {gw.get('pid')} at {gw.get('url')} (API + dashboard; the compose worker "
                "runs the schedule)",
            )
        )
    else:
        rows.append(Check("gateway", OK, "not running (`sova gateway` starts it)"))
    path = hb.heartbeat_path(ctx.settings)
    beat = hb.read_heartbeat(path)
    if beat is None:
        rows.append(
            Check(
                "heartbeat",
                WARN,
                f"no worker has written {path}",
                "nothing runs the schedule: `sova gateway` or `make worker-up`",
            )
        )
        return rows
    age = hb.heartbeat_age(beat, ctx.now)
    age_s = age.total_seconds() if age else None
    who = f"pid {beat.get('pid')} on {beat.get('host')}"
    problems = hb.problems_of(beat)
    if not hb.is_fresh(beat, now=ctx.now):
        rows.append(
            Check(
                "heartbeat",
                WARN,
                f"STALE: last beat {_age(age_s)} ago ({who})",
                "no live worker: `sova gateway` or `make worker-up`; make worker-status",
            )
        )
    elif problems:
        rows.append(
            Check(
                "heartbeat",
                FAIL,
                f"fresh but UNHEALTHY ({who}): " + "; ".join(problems),
                "make worker-status; docker compose logs --tail 50 worker",
            )
        )
    else:
        rows.append(
            Check(
                "heartbeat",
                OK,
                f"fresh ({_age(age_s)} ago, {who}, db {beat.get('db')}, "
                f"{len(beat.get('next_runs') or [])} jobs scheduled)",
            )
        )
    return rows


def check_data_dir(ctx: DoctorContext) -> list[Check]:
    d = ctx.data_dir()
    if not d.exists():
        return [Check("data dir", WARN, f"{d} missing", "created on first run (worker/gateway)")]
    try:
        probe = d / f".doctor-{os.getpid()}"
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        return [
            Check(
                "data dir",
                FAIL,
                f"{d} not writable: {exc.__class__.__name__}",
                "sudo chown -R $(id -u):$(id -g) data   (a root-running worker left it)",
            )
        ]
    foreign = [p.name for p in d.iterdir() if p.stat().st_uid != ctx.uid]
    if foreign:
        return [
            Check(
                "data dir",
                WARN,
                f"{d} writable; {len(foreign)} entries owned by another uid: "
                + ", ".join(foreign[:4]),
                "sudo chown -R $(id -u):$(id -g) data",
            )
        ]
    return [Check("data dir", OK, f"{d} writable, owned by uid {ctx.uid}")]


def check_disk(ctx: DoctorContext) -> list[Check]:
    try:
        usage = ctx.disk_usage(str(ctx.repo))
    except OSError as exc:
        return [Check("disk", WARN, f"disk_usage failed: {exc}")]
    total, free = float(usage.total), float(usage.free)  # type: ignore[attr-defined]
    pct = 100.0 * free / total if total else 0.0
    detail = f"{free / 2**30:.0f} GiB free of {total / 2**30:.0f} GiB ({pct:.0f} %)"
    if pct < DISK_FAIL_PCT:
        return [Check("disk", FAIL, detail, 'docker image prune; docs/operations.md "Space"')]
    if pct < DISK_WARN_PCT:
        return [Check("disk", WARN, detail, 'docker image prune; docs/operations.md "Space"')]
    return [Check("disk", OK, detail)]


def check_jobs(ctx: DoctorContext) -> list[Check]:
    from sova.worker.status import last_runs_per_job

    try:
        with ctx.sessions() as session:
            runs = last_runs_per_job(session)
    except Exception as exc:
        return [Check("jobs", SKIP, f"database unavailable ({type(exc).__name__})")]
    if not runs:
        return [Check("jobs", WARN, "no scheduled run recorded yet", "start a worker")]
    failed = [r for r in runs if r["status"] == "failed"]
    newest = runs[0]
    started = newest["started_at"]
    if started is not None and started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    since = (ctx.now - started).total_seconds() if started else None
    detail = f"{len(runs)} jobs; latest {newest['key']} {_age(since)} ago"
    if failed:
        return [
            Check(
                "jobs",
                WARN,
                detail + "; last run FAILED for: " + ", ".join(r["key"] for r in failed[:6]),
                "make worker-status shows the error per job",
            )
        ]
    return [Check("jobs", OK, detail)]


def check_budget(ctx: DoctorContext) -> list[Check]:
    from sova.intelligence.cost import spend_today

    s = ctx.settings
    budget = float(s.llm_daily_budget_usd or 0)
    try:
        with ctx.sessions() as session:
            today = float(spend_today(session, ctx.now, settings=s).total_usd)
    except Exception as exc:
        return [Check("budget", SKIP, f"database unavailable ({type(exc).__name__})")]
    if budget <= 0:
        return [
            Check(
                "budget", OK, f"${today:.2f} spent today; guard off (SOVA_LLM_DAILY_BUDGET_USD=0)"
            )
        ]
    detail = f"${today:.2f} of ${budget:.2f} today ({100 * today / budget:.0f} %)"
    if today >= budget:
        return [
            Check(
                "budget",
                FAIL if s.llm_budget_hard_stop else WARN,
                detail + (" - LLM jobs skip until 00:00 UTC" if s.llm_budget_hard_stop else ""),
                "raise SOVA_LLM_DAILY_BUDGET_USD or wait; sova cost today --by agent",
            )
        ]
    if today >= 0.8 * budget:
        return [Check("budget", WARN, detail, "sova cost today --by agent")]
    return [Check("budget", OK, detail)]


def check_strategies(ctx: DoctorContext) -> list[Check]:
    from sqlalchemy import func, select

    from sova.models import Strategy

    try:
        with ctx.sessions() as session:
            rows = session.execute(
                select(Strategy.status, func.count()).group_by(Strategy.status)
            ).all()
    except Exception as exc:
        return [Check("strategies", SKIP, f"database unavailable ({type(exc).__name__})")]
    counts = {status: int(n) for status, n in rows}
    if not counts:
        return [Check("strategies", WARN, "none", "sova paper init")]
    detail = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    return [Check("strategies", OK, f"{sum(counts.values())} total: {detail}")]


def check_strategy_folders(ctx: DoctorContext) -> list[Check]:
    """Every strategy folder read and imported (sova/execution/manifest.py), here and in the
    worker. One left out is a FAIL: whatever that strategy holds is not being managed."""
    from sova.execution import manifest
    from sova.execution.registry import available
    from sova.worker import heartbeat as hb

    available()
    here = {key: (f.out, f.why) for key, f in manifest.faults().items()}
    beat = hb.read_heartbeat(hb.heartbeat_path(ctx.settings))
    faults = {**here, **hb.strategy_faults(beat)}
    if faults:
        return [
            Check(
                "folders",
                FAIL if out else WARN,
                f"{key} {'is left out' if out else 'has a fault'}: {why}",
                "docs/strategy-folders.md",
            )
            for key, (out, why) in sorted(faults.items())
        ]
    found = manifest.manifests().values()
    private = sum(1 for m in found if m.private)
    return [Check("folders", OK, f"{len(found)} strategy folders read, {private} private")]


def check_skills(ctx: DoctorContext) -> list[Check]:
    """Seed drift: a seed skill file whose text differs from the active version in the
    database (sha256 of the file against `skill_versions.params.sha256`). Agents read the
    database copy, so an edited file changes nothing until `sova seed` runs.

    Not drift (P5 M5): an active version the OWNER chose (activated in Review or with
    `sova skills promote`, `promoted_by` set; or a reviewer draft, which has no file hash).
    `sova seed` keeps such a choice and stages a changed file beside it, so the row only
    warns when a file's text is in no version at all (`sova seed` has not run)."""
    import hashlib

    from sqlalchemy import select

    from sova.knowledge.seed_loader import owner_chosen, seed_skill_files
    from sova.models import Skill, SkillVersion

    files = seed_skill_files()
    if not files:
        return [Check("skills", SKIP, "no seed skills directory")]
    try:
        with ctx.sessions() as session:
            rows = session.execute(
                select(Skill.key, SkillVersion).join(
                    SkillVersion, SkillVersion.skill_id == Skill.id
                )
            ).all()
            versions: dict[str, list] = {}
            for key, version in rows:
                versions.setdefault(key, []).append(
                    (
                        version.version,
                        version.status,
                        (version.params or {}).get("sha256"),
                        owner_chosen(version),
                    )
                )
    except Exception as exc:
        return [Check("skills", SKIP, f"database unavailable ({type(exc).__name__})")]
    drift, chosen, waiting, unseeded = [], [], [], []
    for key, path in files:
        digest = hashlib.sha256(path.read_text().encode()).hexdigest()
        mine = versions.get(key, [])
        if not mine:
            unseeded.append(key)
            continue
        active = next((v for v in mine if v[1] == "active"), None)
        if active is not None and active[2] == digest:
            continue
        if active is not None and active[3]:
            # The owner's choice; a changed file is drift only until `sova seed` stages it.
            chosen.append(f"{key} v{active[0]}")
            staged = next((v for v in mine if v[2] == digest and v[1] == "staged"), None)
            if staged is not None:
                waiting.append(f"{key} v{staged[0]}")
            elif not any(v[2] == digest for v in mine):
                drift.append(key)
            continue
        drift.append(key)
    tail = f"; owner-chosen: {', '.join(chosen[:5])}" if chosen else ""
    if waiting:
        tail += (
            f"; newer seed text staged behind the owner's choice: {', '.join(waiting[:5])} "
            "(activate it in Review, or `sova seed --force-skills`)"
        )
    if drift or unseeded:
        said = []
        if unseeded:
            said.append(f"{len(unseeded)} not seeded yet: {', '.join(unseeded[:5])}")
        if drift:
            shown = ", ".join(drift[:5]) + (f" and {len(drift) - 5} more" if len(drift) > 5 else "")
            said.append(f"{len(drift)} seed skill file(s) differ from the active version: {shown}")
        return [
            Check(
                "skills",
                WARN,
                "; ".join(said) + tail,
                "sova seed (agents read the database copy until then; `--force-skills` "
                "when a file went back to the text of an older version)",
            )
        ]
    return [
        Check(
            "skills",
            OK,
            f"{len(files) - len(chosen)} seed skills match their active versions" + tail,
        )
    ]


def check_dashboard(ctx: DoctorContext) -> list[Check]:
    from sova.gateway import dist_dir

    index = dist_dir(ctx.settings) / "index.html"
    if not index.is_file():
        return [Check("dashboard", WARN, f"{index.parent} not built", "make dash-build")]
    built = datetime.fromtimestamp(index.stat().st_mtime, UTC)
    return [Check("dashboard", OK, f"{index.parent} built {built.strftime('%Y-%m-%d %H:%M')} UTC")]


def check_cli(ctx: DoctorContext) -> list[Check]:
    """The launcher (`make install-cli` -> ~/.local/bin/sova), not the venv's own `sova`
    that `uv run` puts on PATH while this very command runs."""
    found = ctx.shell.which_outside("sova", Path(sys.prefix))
    if found:
        return [Check("cli", OK, f"sova on PATH: {found}")]
    return [Check("cli", WARN, "`sova` launcher not on PATH", "make install-cli")]


def check_decisions(ctx: DoctorContext) -> list[Check]:
    """Repeated risk-engine rejections (S4): the same (strategy, symbol, action, check)
    refused >= 3 times in 24 h is a stuck strategy, not a working safety net."""
    from sova.worker.status import repeated_rejections

    try:
        with ctx.sessions() as session:
            rows = repeated_rejections(session)
    except Exception as exc:
        return [Check("decisions", SKIP, f"database not reachable: {type(exc).__name__}")]
    if not rows:
        return [Check("decisions", OK, "no decision rejected 3+ times in the last 24 h")]
    worst = rows[0]
    return [
        Check(
            "decisions",
            WARN,
            f"{len(rows)} repeated rejection(s); worst: {worst['strategy']} {worst['action']} "
            f"{worst['symbol']} {worst['count']}x by {worst['checks']}",
            "the strategy keeps proposing what risk refuses: fix the check or the strategy; "
            "`sova worker status` lists them",
        )
    ]


FOLLOWER_LISTED = 8  # symbols named on the row; the rest are counted


def check_follower(ctx: DoctorContext) -> list[Check]:
    """call_follower positions still open after their call's horizon ended (ledger B61):
    the exit was refused by risk, is waiting for a fill slot, or was never proposed."""
    from sova.strategies import call_follower

    try:
        with ctx.sessions() as session:
            rows = call_follower.overdue_readonly(session, now=ctx.now)
    except Exception as exc:
        return [Check("follower", SKIP, f"database unavailable ({type(exc).__name__})")]
    if rows is None:
        return [Check("follower", SKIP, "call_follower not set up (no strategy row / portfolio)")]
    if not rows:
        return [Check("follower", OK, "no call_follower position past its call's horizon")]
    # A horizon that ends while the market is closed is normal, not a warning: an approved
    # exit waits for the next fill slot (a weekend plus a holiday is under 96 h) and an
    # exit not yet proposed waits for the next paper run (under 24 h).
    waiting = [
        r
        for r in rows
        if ("waiting for a fill" in str(r["exit"]) and float(r["hours_past"]) < 96)
        or ("no exit decision" in str(r["exit"]) and float(r["hours_past"]) < 24)
    ]
    rows = [r for r in rows if r not in waiting]
    if not rows:
        return [
            Check(
                "follower",
                OK,
                f"{len(waiting)} position(s) past their horizon, exit waiting for the next "
                "market slot",
            )
        ]
    rows = sorted(rows, key=lambda r: -float(r["hours_past"]))
    parts = [
        f"{r['symbol']} {_age(float(r['hours_past']) * 3600)} overdue ({r['exit']})"
        for r in rows[:FOLLOWER_LISTED]
    ]
    more = f"; +{len(rows) - FOLLOWER_LISTED} more" if len(rows) > FOLLOWER_LISTED else ""
    return [
        Check(
            "follower",
            WARN,
            f"{len(rows)} position(s) past their call's horizon: " + "; ".join(parts) + more,
            "`sova worker status` lists each with its exit decision; a refused exit names "
            "the risk check (stale_data = no bar since the entry), a waiting one fills at "
            "the next market slot",
        )
    ]


def _anthropic_key_row(expires: str, where: str, today) -> Check:
    """OK, or WARN from 7 days before `SOVA_ANTHROPIC_KEY_EXPIRES` (the name and the date,
    never the value)."""
    from datetime import date

    detail = f"ANTHROPIC_API_KEY present ({where})"
    try:
        left = (date.fromisoformat(expires.strip()) - today).days if expires.strip() else None
    except ValueError:
        return Check(
            "anthropic key", WARN, f"{detail}; SOVA_ANTHROPIC_KEY_EXPIRES is not YYYY-MM-DD"
        )
    if left is None:
        return Check("anthropic key", OK, detail)
    if left > 7:
        return Check("anthropic key", OK, f"{detail}; expires {expires.strip()} ({left} days)")
    when = f"expires in {left} day(s)" if left >= 0 else f"expired {-left} day(s) ago"
    return Check(
        "anthropic key",
        WARN,
        f"{detail}; {when} ({expires.strip()}): chat then runs on the Bedrock backup",
        "create a new key at console.anthropic.com, replace ANTHROPIC_API_KEY and "
        "SOVA_ANTHROPIC_KEY_EXPIRES in .env, then make worker-restart",
    )


def check_calendars(ctx: DoctorContext) -> list[Check]:
    """Exchange calendars that are precomputed lists (XBOM for NSE / BSE) end on a fixed
    date. Past it the code treats every weekday as a session, so holidays are unknown
    (lessons/0024)."""
    from sova.knowledge import calendar

    today = ctx.now.date()
    out: list[Check] = []
    seen: set[str] = set()
    for market, spec in calendar.MARKETS.items():
        code = spec.calendar_code
        if code in seen:
            continue
        seen.add(code)
        try:
            cov = calendar.coverage_end(code)
        except Exception:
            cov = None
        if cov is None:
            continue
        left = (cov - today).days
        nxt = calendar.listed_holidays(code, (cov + timedelta(days=1)).year)
        if nxt is not None and nxt["complete"]:
            continue  # the seed file carries the year after the library's coverage
        listed = (
            f"; seed/holidays.yaml lists {len(nxt['days'])} day(s), not marked complete"
            if nxt is not None
            else ""
        )
        if left < 0:
            out.append(
                Check(
                    "calendar",
                    WARN,
                    f"{code} ({market}) holidays are recorded only through {cov}: every weekday "
                    "now counts as a session" + listed,
                    "fill backend/sova/knowledge/seed/holidays.yaml from the exchange circular "
                    "(or upgrade exchange-calendars when it carries the year); until then a "
                    "holiday shows up as a flat zero-volume bar, which fills already skip",
                )
            )
        elif left <= 45:
            out.append(
                Check(
                    "calendar",
                    WARN,
                    f"{code} ({market}) holidays are recorded only through {cov} ({left} days "
                    "left); after that every weekday counts as a session" + listed,
                    "fill backend/sova/knowledge/seed/holidays.yaml from the exchange circular "
                    "before that date (steps are in the file)",
                )
            )
    return out or [Check("calendar", OK, "exchange calendars cover the next 45 days")]


PROBES: list[Callable[[DoctorContext], list[Check]]] = [
    check_python,
    check_docker,
    check_containers,
    check_database,
    check_env,
    check_api_bind,
    check_llm,
    check_worker,
    check_data_dir,
    check_disk,
    check_jobs,
    check_budget,
    check_strategies,
    check_strategy_folders,
    check_decisions,
    check_follower,
    check_calendars,
    check_skills,
    check_dashboard,
    check_cli,
]


def run_doctor(ctx: DoctorContext, probes=None) -> list[Check]:
    checks: list[Check] = []
    for probe in probes or PROBES:
        try:
            checks.extend(probe(ctx))
        except Exception as exc:  # a broken probe is a finding, not a crash
            checks.append(
                Check(probe.__name__.removeprefix("check_"), FAIL, f"probe crashed: {exc!r}")
            )
    return checks


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.status == FAIL for c in checks) else 0


def render(checks: list[Check], *, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    width = max([len(c.name) for c in checks] + [5])
    lines = [f"sova doctor  ({now.strftime('%Y-%m-%d %H:%M:%S')} UTC)", ""]
    for c in checks:
        lines.append(f"{c.status:<5} {c.name:<{width}}  {c.detail}".rstrip())
        if c.hint and c.status != OK:
            lines.append(f"{'':<5} {'':<{width}}  fix: {c.hint}")
    counts = {s: sum(1 for c in checks if c.status == s) for s in (OK, WARN, FAIL, SKIP)}
    lines.append("")
    lines.append(
        f"{len(checks)} checks: {counts[OK]} ok, {counts[WARN]} warn, {counts[FAIL]} fail, "
        f"{counts[SKIP]} skipped" + ("  -> exit 1" if counts[FAIL] else "")
    )
    return "\n".join(lines)


def main(llm: bool = False, settings: Settings | None = None, out=print) -> int:
    ctx = DoctorContext(settings=settings or get_settings(), llm=llm)
    checks = run_doctor(ctx)
    out(render(checks, now=ctx.now))
    return exit_code(checks)
