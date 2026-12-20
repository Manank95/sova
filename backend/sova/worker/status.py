"""`sova worker status`: the heartbeat file (sova.worker.heartbeat) plus the last
`agent_runs` row per scheduled job, rendered for a terminal. Works with the database
down (the heartbeat part still prints) and without a heartbeat (the DB part still prints)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import and_, func, select

from sova.models import Agent, AgentRun
from sova.worker.heartbeat import (
    DEFAULT_MAX_AGE_S,
    heartbeat_age,
    heartbeat_time,
    is_fresh,
    problems_of,
)


def last_runs_per_job(session, limit: int = 60) -> list[dict]:
    """Latest run of every agent that has ever run on a schedule (the worker's jobs), newest
    first: key, status, started_at, finished_at, seconds, error."""
    latest = (
        select(AgentRun.agent_id, func.max(AgentRun.started_at).label("last_started"))
        .where(AgentRun.trigger == "schedule")
        .group_by(AgentRun.agent_id)
        .subquery()
    )
    stmt = (
        select(
            Agent.key, AgentRun.status, AgentRun.started_at, AgentRun.finished_at, AgentRun.error
        )
        .join(AgentRun, AgentRun.agent_id == Agent.id)
        .join(
            latest,
            and_(
                latest.c.agent_id == AgentRun.agent_id,
                latest.c.last_started == AgentRun.started_at,
            ),
        )
        .where(AgentRun.trigger == "schedule")
        .order_by(AgentRun.started_at.desc())
        .limit(limit)
    )
    rows = []
    for key, status, started, finished, error in session.execute(stmt):
        seconds = (finished - started).total_seconds() if finished and started else None
        rows.append(
            {
                "key": key,
                "status": status,
                "started_at": started,
                "finished_at": finished,
                "seconds": seconds,
                "error": error,
            }
        )
    return rows


def _fmt_ts(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_age(seconds: float | None) -> str:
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


def render(
    beat: dict | None,
    path: Path,
    last_runs: list[dict] | None,
    *,
    db_error: str | None = None,
    now: datetime | None = None,
    max_age_s: int = DEFAULT_MAX_AGE_S,
    next_limit: int = 12,
) -> tuple[str, bool]:
    """(text, healthy). `healthy` = the heartbeat is fresh AND the worker's own verdict in it
    is `ok` (no stalled scheduler, no job running > 3 h). A failed job is visible in the
    table but does not make the worker unhealthy."""
    now = now or datetime.now(UTC)
    out: list[str] = [f"worker status  (now {_fmt_ts(now)} UTC)", f"heartbeat   {path}"]
    healthy = False
    if beat is None:
        out.append(
            "  no heartbeat file: the worker has never run against this data/ directory, or it"
            " was started before heartbeats existed. Start it: `docker compose up -d worker`"
            " (primary) or `make worker` / `make worker-watchdog-install` (host venv)."
        )
    else:
        age = heartbeat_age(beat, now)
        fresh = is_fresh(beat, max_age_s, now)
        problems = problems_of(beat)
        healthy = fresh and not problems
        if not fresh:
            verdict = f"STALE (> {max_age_s} s): the worker is probably down"
        elif problems:
            verdict = "FRESH but UNHEALTHY (the worker reports a problem, see below)"
        else:
            verdict = "FRESH"
        out.append(
            f"  last beat  {_fmt_ts(heartbeat_time(beat))} UTC"
            f"  ({_fmt_age(age.total_seconds() if age else None)} ago)  {verdict}"
        )
        out.append(
            f"  process    pid {beat.get('pid')} on {beat.get('host')},"
            f" up since {_fmt_ts(beat.get('started_at'))} UTC ({_fmt_age(beat.get('uptime_s'))})"
            f", scheduler {'running' if beat.get('scheduler_running') else 'NOT running'}"
        )
        out.append(f"  database   {beat.get('db', 'unknown')} (as seen by the worker)")
        for problem in problems:
            out.append(f"  PROBLEM    {problem}")
        if not healthy:
            out.append(
                "  check: `docker compose ps worker` / `docker compose logs --tail 50 worker`,"
                " or `pgrep -af sova.worker.main` for a host-venv worker; the watchdog restarts"
                " an unhealthy compose worker (`make worker-restart` does it by hand)"
            )
        next_runs = [r for r in beat.get("next_runs", []) if r.get("at")]
        out.append("")
        out.append(f"next scheduled jobs (UTC; {len(beat.get('next_runs', []))} registered)")
        for row in next_runs[:next_limit]:
            out.append(f"  {_fmt_ts(row['at'])}  {row['job']}")
        if len(next_runs) > next_limit:
            out.append(f"  ... {len(next_runs) - next_limit} more")
    out.append("")
    out.append("last run per job (agent_runs, trigger=schedule)")
    if db_error:
        out.append(f"  database unreachable from here: {db_error}")
    elif not last_runs:
        out.append("  no scheduled runs recorded yet")
    else:
        width = max(len(r["key"]) for r in last_runs)
        out.append(f"  {'job':<{width}}  {'status':<9}  {'started (UTC)':<19}  {'took':>7}  note")
        for r in last_runs:
            note = (r.get("error") or "").replace("\n", " ")[:80]
            out.append(
                f"  {r['key']:<{width}}  {r['status']:<9}  {_fmt_ts(r['started_at']):<19}"
                f"  {_fmt_age(r['seconds']):>7}  {note}"
            )
    return "\n".join(out), healthy


def repeated_rejections(
    session, hours: int = 24, min_count: int = 3, now: datetime | None = None
) -> list[dict]:
    """Decisions the risk engine rejected again and again in the last `hours`: one row per
    (strategy, symbol, action, failing check) seen >= `min_count` times. The write path still
    records every rejection (the decisions table is the audit); this is the loud summary
    `sova worker status` and `sova doctor` show so a stuck exit is noticed in a day, not in
    25 (crypto_momentum's ETH/SOL closes, 66 identical rejections; lessons/0020, S4)."""
    from collections import Counter

    from sqlalchemy import select

    from sova.models import Decision, Instrument, Signal, Strategy

    now = now or datetime.now(UTC)
    since = now - timedelta(hours=hours)
    rows = session.execute(
        select(Decision, Instrument.symbol, Strategy.key)
        .join(Instrument, Instrument.id == Decision.instrument_id)
        .outerjoin(Signal, Signal.id == Decision.signal_id)
        .outerjoin(Strategy, Strategy.id == Signal.strategy_id)
        .where(
            Decision.status == "rejected",
            Decision.created_at >= since,
            Decision.created_at <= now,
        )
    ).all()
    counts: Counter = Counter()
    for d, symbol, strategy_key in rows:
        failed = sorted(
            c.get("check", "?") for c in (d.risk_checks or []) if not c.get("passed", True)
        )
        counts[(strategy_key or "?", symbol, d.action, ",".join(failed) or "?")] += 1
    return [
        {"strategy": k[0], "symbol": k[1], "action": k[2], "checks": k[3], "count": n}
        for k, n in sorted(counts.items(), key=lambda kv: -kv[1])
        if n >= min_count
    ]


def render_repeated_rejections(rows: list[dict], hours: int = 24) -> list[str]:
    if not rows:
        return []
    out = [f"REPEATED REJECTIONS (last {hours} h; the same decision refused again and again)"]
    for r in rows:
        out.append(
            f"  WARN {r['strategy']} {r['action']} {r['symbol']}: {r['count']}x rejected by "
            f"{r['checks']} - the strategy keeps asking and the risk engine keeps saying no"
        )
    return out
