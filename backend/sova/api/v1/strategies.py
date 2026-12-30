"""One strategy in full: header, performance, positions, decisions, orders, calls, config
history, backtests and its written spec (P5 plan §6.2).

Read-only. P&L is `ledger.strategy_pnl`, the bucket is the allocator's, calibration is
`scorer.calibration_table`: the same functions the engine, the risk engine and the CLI
use. Mutations (pause, resume, flatten, allocation) live in `controls.py`.

The spec is a file under `docs/strategies/`. The strategy key in the URL is first matched
to a `strategies` row, and the file is then picked from a listing of that one directory
by name, so no path is ever built from request text.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from sova.api.v1 import history
from sova.api.v1 import portfolio as views
from sova.api.v1.access import Principal, ledger_text, money, visible_before
from sova.api.v1.desk import OPEN_ORDER_STATUSES, _last_decisions, _pct
from sova.api.v1.rows import clamp, decode_cursor, encode_cursor
from sova.api.v1.schemas import (
    BacktestRow,
    CalibrationBin,
    CallStats,
    ConfigChange,
    Performance,
    PositionsOut,
    PredictionRow,
    StrategyCalls,
    StrategyConfig,
    StrategyControls,
    StrategyDetail,
    StrategyEvidence,
    StrategyPnlOut,
    StrategySpec,
)
from sova.config import REPO_ROOT, Settings
from sova.execution import manifest
from sova.execution import portfolio as ledger
from sova.models import (
    Agent,
    AuditLog,
    Backtest,
    Decision,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    Prediction,
    Signal,
    Strategy,
)

# Drafts without a folder yet: the owner's private ones, then the shared documents.
SPEC_DIRS = (REPO_ROOT / "private" / "drafts", REPO_ROOT / "docs" / "strategies")
CONFIG_ACTIONS = (
    "strategy.config_changed",
    "strategy.status_changed",
    "strategy.promote_forced",
    "strategy.created",
    "strategy.auto_paper_trade",
    "strategy.elicited",
    "strategy.paused",
    "strategy.flattened",
)
# Backtest metrics a hide-amounts viewer may see: ratios and counts, never money.
BACKTEST_OPEN_METRICS = (
    "total_return_pct",
    "sharpe",
    "max_drawdown_pct",
    "hit_rate",
    "trades",
    "sessions",
    "closed_lots",
    "signals",
    "approved",
    "rejected",
    "sharpe_vs_buy_hold",
    "sharpe_vs_random",
    "excess_return_vs_buy_hold_pct",
)
PAUSE_ACTION = "strategy.status_changed"


def get_strategy(session: Session, key: str) -> Strategy:
    # `strategies.key` is 100 characters; anything longer (or carrying a NUL, which
    # Postgres refuses) names no strategy: a 404, never a database error.
    if not key or len(key) > 100 or "\x00" in key:
        raise HTTPException(status_code=404, detail="no such strategy")
    row = session.execute(select(Strategy).where(Strategy.key == key)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such strategy")
    return row


# ---------------------------------------------------------------------- next run
def scheduled_jobs(settings: Settings) -> dict[str, datetime]:
    """job key -> next fire time, from the worker's heartbeat file ({} when there is no
    worker: the dashboard then shows no next run rather than a guess)."""
    from sova.worker import heartbeat as hb

    beat = hb.read_heartbeat(hb.heartbeat_path(settings)) or {}
    out: dict[str, datetime] = {}
    for row in beat.get("next_runs") or []:
        try:
            out[str(row["job"])] = datetime.fromisoformat(str(row["at"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def next_run(strategy: Strategy, jobs: dict[str, datetime]) -> datetime | None:
    """The earliest scheduled job that runs this strategy, if any maps to it."""
    if not jobs or strategy.status not in ("paper", "live"):
        return None
    folder = manifest.manifests().get(strategy.key)
    own = {*(job.job for job in folder.schedule), *folder.runs_in} if folder else set()
    times = [at for job, at in jobs.items() if job in own]
    if "paper.run" in jobs:
        from sova.execution.registry import available
        from sova.worker.execution_jobs import owns_its_jobs

        cls = available().get(strategy.key)
        if cls is not None and owns_its_jobs(strategy, cls) is None:
            times.append(jobs["paper.run"])
    return min(times) if times else None


# ------------------------------------------------------------------------ controls
def paused_from(session: Session, strategy: Strategy) -> str | None:
    """The status this strategy held before it was paused, read from the NEWEST status
    audit row and only if that row is the pause itself (owner CLI, dashboard, or the risk
    engine's loss-limit kill rule). An older pause does not count: if the newest status
    change is anything else, the row was set to 'paused' some other way and what it
    should return to is not known, so None (resume is then refused)."""
    if strategy.status != "paused":
        return None
    newest = (
        session.execute(
            select(AuditLog)
            .where(
                AuditLog.object_type == "strategy",
                AuditLog.object_id == str(strategy.id),
                AuditLog.action.in_((PAUSE_ACTION, "strategy.paused")),
            )
            .order_by(AuditLog.ts.desc(), AuditLog.id.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    if newest is None or (newest.after or {}).get("status") != "paused":
        return None
    return (newest.before or {}).get("status")


def queued_orders(session: Session, portfolio: Portfolio, strategy: Strategy) -> dict[str, int]:
    """side -> orders of the strategy that have not reached a broker ('new', no broker
    id): what a pause or a flatten will cancel (buys) or leave to fill (sells)."""
    counts = dict(
        session.execute(
            select(Order.side, func.count())
            .where(
                Order.portfolio_id == portfolio.id,
                Order.strategy_id == strategy.id,
                Order.status == "new",
                Order.broker_order_id.is_(None),
            )
            .group_by(Order.side)
        ).all()
    )
    return {"buy": int(counts.get("buy", 0)), "sell": int(counts.get("sell", 0))}


def controls_for(
    session: Session, portfolio: Portfolio, strategy: Strategy, positions_open: int
) -> StrategyControls:
    before = paused_from(session, strategy)
    queued = queued_orders(session, portfolio, strategy)
    blocked = None
    if strategy.status == "paused" and before != "paper":
        blocked = (
            "it was not paused from 'paper' (no audited pause found)"
            if before is None
            else f"it was paused from '{before}'; only a return to paper is offered here"
        )
    return StrategyControls(
        can_pause=strategy.status in ("paper", "live"),
        can_resume=strategy.status == "paused" and before == "paper",
        # Flatten also cancels queued buys, so a strategy holding nothing yet but with
        # entries waiting for the open can still be made flat.
        can_flatten=positions_open > 0 or queued["buy"] > 0,
        pending_buys=queued["buy"],
        pending_sells=queued["sell"],
        paused_from=before,
        resume_blocked=blocked,
    )


# -------------------------------------------------------------------------- detail
def _spec_file(strategy: Strategy) -> Path | None:
    """The strategy's document: the one in its folder, else (a draft that has no folder yet)
    one from a listing of the drafts by name."""
    folder = manifest.manifests().get(strategy.key)
    if folder is not None:
        own = folder.path(folder.spec)
        return own if own.is_file() else None
    files: dict[str, Path] = {}
    for place in SPEC_DIRS:
        if place.is_dir():
            for f in place.iterdir():
                if f.is_file() and f.suffix == ".md":
                    files.setdefault(f.stem, f)
    stored = Path(str((strategy.config or {}).get("spec_path") or "")).stem
    for stem in (
        strategy.key.replace("_", "-"),
        f"{strategy.key}-spec",
        stored,
    ):
        if stem and stem in files:
            return files[stem]
    return None


def detail(
    session: Session,
    p: Principal,
    portfolio: Portfolio,
    key: str,
    settings: Settings,
    now: datetime | None = None,
) -> StrategyDetail:
    from sova.worker.status import repeated_rejections

    s = get_strategy(session, key)
    b = views.book(session, portfolio, now)
    now, base = b.now, b.base
    see_positions, see_calls = p.can_see("positions"), p.can_see("calls")
    mine = [m for m in b.marks if m.position.strategy_id == s.id]
    flags: list[str] = []
    pnl = ledger.strategy_pnl(session, portfolio, s.id, now, marks=b.marks)
    cutoff = visible_before(p, now)
    allocator = views.SharedAllocator(session, portfolio, cutoff)
    view = views.allocation_view(session, p, b, allocator).get(s.id)
    alloc = view[0] if view else None
    bucket = (
        Decimal(portfolio.initial_capital) * Decimal(str(alloc.target_pct)) / 100 if alloc else None
    )
    day = None
    try:
        by = ledger.daily_pnl_by_strategy(session, portfolio, now)
        day = by[s.id].total if s.id in by else Decimal("0")
    except ledger.LedgerError as exc:
        flags.append(f"day P&L unavailable: {ledger_text(p, exc)}")
    if s.status == "paused":
        flags.append("paused")
    # repeated_rejections reads every portfolio, so it is the admin's view only (as on
    # the Desk); a family viewer's flags come from their own portfolio's rows.
    if p.is_admin and any(r["strategy"] == s.key for r in repeated_rejections(session)):
        flags.append("repeated risk rejections")
    if any(m.mark_source == "cost" for m in mine):
        flags.append("position carried at cost")
    trades, first_trade = session.execute(
        select(func.count(Fill.id), func.min(Fill.filled_at))
        .select_from(Fill)
        .join(Order, Order.id == Fill.order_id)
        .where(Order.portfolio_id == portfolio.id, Order.strategy_id == s.id)
    ).one()
    pending = session.execute(
        select(func.count())
        .select_from(Order)
        .where(
            Order.portfolio_id == portfolio.id,
            Order.strategy_id == s.id,
            Order.status.in_(OPEN_ORDER_STATUSES),
        )
    ).scalar_one()
    stats = allocator.call_stats(s.key)
    from sova.api.v1.calls import open_calls_clause

    open_calls = session.execute(
        select(func.count())
        .select_from(Prediction)
        .where(*_calls_of(s), *open_calls_clause(cutoff))
    ).scalar_one()
    backtests = session.execute(
        select(func.count()).select_from(Backtest).where(Backtest.strategy_id == s.id)
    ).scalar_one()
    return StrategyDetail(
        key=s.key,
        name=s.name,
        family=s.family,
        markets=list(s.markets or []),
        status=s.status,
        is_custom=s.is_custom,
        allocation=alloc,
        pnl=StrategyPnlOut(
            realized=money(p, pnl.realized, base),
            unrealized=money(p, pnl.unrealized, base),
            fees=money(p, pnl.buy_fees, base),
            total=money(p, pnl.total, base),
            return_on_bucket_pct=_pct(pnl.total, bucket),
        ),
        day_pnl=money(p, day, base) if day is not None else None,
        positions_open=len(mine) if see_positions else None,
        pending_orders=int(pending) if see_positions else None,
        last_decision=_last_decisions(session, portfolio).get(s.id) if see_positions else None,
        next_run=next_run(s, scheduled_jobs(settings)),
        evidence=StrategyEvidence(
            scored_calls=(stats["n"] if stats else 0) if see_calls else None,
            open_calls=int(open_calls) if see_calls else None,
            hit_rate=stats["hit_rate"] if stats and see_calls else None,
            brier=stats["mean_brier"] if stats and see_calls else None,
            paper_trades=int(trades) if see_positions else None,
            closed_lots=pnl.closed_lots if see_positions else None,
            first_trade_at=first_trade if see_positions else None,
            backtests=int(backtests),
        ),
        controls=controls_for(session, portfolio, s, len(mine))
        if p.is_admin and not p.viewing_as
        else None,
        flags=flags,
        spec_available=_spec_file(s) is not None,
    )


def performance(
    session: Session,
    p: Principal,
    portfolio: Portfolio,
    key: str,
    range_key: str,
    now: datetime | None = None,
) -> Performance:
    from sova.risk.allocation import Allocator

    s = get_strategy(session, key)
    now = now or datetime.now(UTC)
    allocator = Allocator(session)
    row = allocator._base_row(s.id, allocator._rows(portfolio.id, now))
    denominator = (
        Decimal(portfolio.initial_capital) * Decimal(row.target_pct) / 100
        if row is not None and row.target_pct
        else None
    )
    out = history.strategy_performance(session, p, portfolio, s, denominator, range_key, now)
    out.notes.append(_baseline_note(session, s, out.benchmark))
    return out


def _baseline_note(session: Session, s: Strategy, benchmark: str | None) -> str:
    """Why `baselines` is empty. The null twins (`null_buy_hold`, `null_random`) exist
    only inside backtests, which store summary figures and no per-day series, and they
    have never traded on paper; so there is no stored curve to draw. The benchmark line
    of this chart is the price-return buy-and-hold over the same range."""
    has_summary = session.execute(
        select(func.count())
        .select_from(Backtest)
        .where(Backtest.strategy_id == s.id, Backtest.metrics.has_key("baselines"))
    ).scalar_one()
    where = (
        "its backtests store the null baselines as summary figures only (Backtests tab: "
        "total return and Sharpe of buy-and-hold and of the seeded random strategy)"
        if has_summary
        else "no backtest of it stores a null baseline"
    )
    line = f"; the {benchmark} line is buy-and-hold over this range" if benchmark else ""
    return f"no null-baseline series is stored for this strategy: {where}{line}"


def positions(session: Session, p: Principal, portfolio: Portfolio, key: str) -> PositionsOut:
    s = get_strategy(session, key)
    return views.positions(session, p, portfolio, group="none", strategy_id=s.id)


# ---------------------------------------------------------------------------- calls
def _calls_of(s: Strategy) -> tuple:
    """A strategy's calls: predictions it registered, and predictions its signals acted
    on (call_follower trades other agents' calls and registers none of its own)."""
    followed = select(Signal.prediction_id).where(
        Signal.strategy_id == s.id, Signal.prediction_id.is_not(None)
    )
    return (or_(Prediction.strategy_id == s.id, Prediction.id.in_(followed)),)


def prediction_rows(
    session: Session, rows: list[Prediction], cutoff: datetime | None = None
) -> list[PredictionRow]:
    """`cutoff` is the caller's plan delay (`access.visible_before`): a score written
    after it is not shown and the call reads as it stood then (`calls.seen_status`)."""
    from sova.api.v1.calls import seen_status
    from sova.intelligence.scorer import is_steered

    seen = {r.id: seen_status(r, cutoff) for r in rows}
    agents = dict(session.execute(select(Agent.id, Agent.key)).all())
    strategies = dict(session.execute(select(Strategy.id, Strategy.key)).all())
    symbols = {}
    ids = [r.instrument_id for r in rows if r.instrument_id]
    if ids:
        symbols = dict(
            session.execute(
                select(Instrument.id, Instrument.symbol).where(Instrument.id.in_(ids))
            ).all()
        )
    return [
        PredictionRow(
            id=str(r.id),
            registered_at=r.registered_at,
            agent=agents.get(r.agent_id),
            strategy=strategies.get(r.strategy_id),
            symbol=symbols.get(r.instrument_id),
            market=r.market,
            direction=r.direction,
            confidence=float(r.confidence),
            horizon_end=r.horizon_end,
            status=seen[r.id],
            mode=r.mode,
            claim=r.claim,
            hit=bool((r.outcome or {}).get("hit")) if seen[r.id] == "scored" else None,
            brier=float(r.brier) if r.brier is not None and seen[r.id] == "scored" else None,
            skill_version_id=str(r.skill_version_id) if r.skill_version_id else None,
            steered=is_steered(r.attrs),
        )
        for r in rows
    ]


def _calls_and_trades(session: Session, s: Strategy, cutoff: datetime | None):
    """The strategy's own scored calls against the closed positions bought on them."""
    from sova.api.v1.schemas import CallsAndTrades
    from sova.intelligence.scorer import record_clause

    scored = select(Prediction.id, Prediction.outcome["hit"].astext == "true").where(
        Prediction.strategy_id == s.id,
        Prediction.mode == "live",
        Prediction.status == "scored",
        record_clause(session),
    )
    if cutoff is not None:
        scored = scored.where(Prediction.scored_at <= cutoff)
    came_true = {ident: bool(hit) for ident, hit in session.execute(scored)}
    results = dict(
        session.execute(
            select(Signal.prediction_id, func.sum(Lot.realized_pnl))
            .join(Decision, Decision.signal_id == Signal.id)
            .join(Order, Order.decision_id == Decision.id)
            .join(Fill, Fill.order_id == Order.id)
            .join(Lot, Lot.open_fill_id == Fill.id)
            .where(Signal.strategy_id == s.id, Lot.closed_at.is_not(None))
            .group_by(Signal.prediction_id)
        ).all()
    )
    traded = [ident for ident in came_true if ident in results]
    if not traded:
        return None
    return CallsAndTrades(
        traded=len(traded),
        traded_came_true=sum(came_true[i] for i in traded),
        made_money=sum(results[i] > 0 for i in traded),
        not_traded=len(came_true) - len(traded),
        not_traded_came_true=sum(hit for i, hit in came_true.items() if i not in results),
    )


def _earlier_calls(session: Session, s: Strategy, cutoff: datetime | None) -> int:
    from sova.intelligence.scorer import record_clause

    stmt = select(func.count()).where(
        Prediction.strategy_id == s.id,
        Prediction.mode == "live",
        Prediction.status == "scored",
        ~record_clause(session),
    )
    if cutoff is not None:
        stmt = stmt.where(Prediction.scored_at <= cutoff)
    return session.execute(stmt).scalar_one()


def _call_stats(key: str, row: dict | None) -> CallStats | None:
    if row is None:
        return None
    return CallStats(agent=key, scored=row["n"], hit_rate=row["hit_rate"], brier=row["mean_brier"])


def calls(
    session: Session,
    key: str,
    cursor: str | None = None,
    limit: int | None = None,
    p: Principal | None = None,
) -> StrategyCalls:
    """Predictions are global rows (not portfolio-scoped): the `calls` section decides.
    With a principal whose plan delays intelligence, calls and scores newer than the
    cutoff are left out (`access.visible_before`)."""
    from sqlalchemy import tuple_

    from sova.intelligence.scorer import calibration_table

    s = get_strategy(session, key)
    n = clamp(limit)
    cutoff = visible_before(p) if p is not None else None
    stmt = select(Prediction).where(*_calls_of(s), Prediction.mode == "live")
    if cutoff is not None:
        stmt = stmt.where(Prediction.registered_at <= cutoff)
    at = decode_cursor(cursor)
    if at is not None:
        stmt = stmt.where(tuple_(Prediction.registered_at, Prediction.id) < tuple_(*at))
    rows = list(
        session.execute(
            stmt.order_by(Prediction.registered_at.desc(), Prediction.id.desc()).limit(n + 1)
        ).scalars()
    )
    nxt = None
    if len(rows) > n:
        rows = rows[:n]
        nxt = encode_cursor(rows[-1].registered_at, rows[-1].id)
    stats = next(
        (
            r
            for r in calibration_table(session, group_by="strategy", as_of=cutoff)
            if r["strategy"] == s.key
        ),
        None,
    )
    whole = next(
        (
            r
            for r in calibration_table(session, group_by="agent", as_of=cutoff)
            if stats and r["agent"] == s.key and r["n"] > stats["n"]
        ),
        None,
    )
    return StrategyCalls(
        key=s.key,
        stats=_call_stats(s.key, stats),
        agent_stats=_call_stats(s.key, whole),
        earlier=_earlier_calls(session, s, cutoff),
        trades=_calls_and_trades(session, s, cutoff)
        if p is None or p.can_see("positions")
        else None,
        mean_confidence=stats["mean_confidence"] if stats else None,
        calibration=[CalibrationBin(**b) for b in stats["reliability"]] if stats else [],
        items=prediction_rows(session, rows, cutoff),
        next_cursor=nxt,
    )


# ------------------------------------------------------- config, backtests and spec
# Config keys whose VALUE is money or a size. Strategy config is an open dictionary (each
# strategy adds its own keys), so an allowlist would hide every new threshold by default
# and still miss nothing a denylist catches; the names, though, are regular: a key that
# holds an amount says so. Percentages and basis points are ratios and stay.
AMOUNT_KEY = re.compile(
    r"(notional|usd|dollar|capital|cash|qty|quantity|amount|equity|budget|size|lots?|crore)",
    re.IGNORECASE,
)
RATIO_KEY = re.compile(r"(_pct|_bps|_ratio|_x|_frac(tion)?)$", re.IGNORECASE)
_REPO = str(REPO_ROOT)


def _is_amount_key(key: str) -> bool:
    return bool(AMOUNT_KEY.search(key)) and not RATIO_KEY.search(key)


def _clean_text(text: str) -> str | None:
    """A string safe to show: repository paths made relative, any other absolute path
    dropped (None). The config records where a spec was elicited from as a full path
    under the operator's home directory; nobody reading a dashboard needs the host's
    layout or a user name."""
    text = text.replace(_REPO + "/", "").replace(_REPO, ".")
    looks_absolute = text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:[\\/]", text)
    if looks_absolute and (len(text) > 1 and " " not in text.split("/")[1]):
        return None
    return re.sub(r"(/local)?/home/[^/\s]+", "~", text)


def redact(value: Any, hide_amounts: bool) -> Any:
    """A config value (or an audit before / after) for this viewer, recursively: absolute
    paths go for everyone, amount-like keys for a hide-amounts viewer."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if hide_amounts and _is_amount_key(str(key)):
                continue
            item = redact(item, hide_amounts)
            if item is _DROP:
                continue
            out[key] = item
        return out
    if isinstance(value, list):
        return [x for x in (redact(item, hide_amounts) for item in value) if x is not _DROP]
    if isinstance(value, str):
        cleaned = _clean_text(value)
        return _DROP if cleaned is None else cleaned
    return value


_DROP = object()


def config(session: Session, p: Principal, key: str, limit: int = 100) -> StrategyConfig:
    s = get_strategy(session, key)
    rows = session.execute(
        select(AuditLog)
        .where(
            AuditLog.object_type == "strategy",
            AuditLog.object_id == str(s.id),
            AuditLog.action.in_(CONFIG_ACTIONS),
        )
        .order_by(AuditLog.ts.desc(), AuditLog.id.desc())
        .limit(limit)
    ).scalars()
    hide = p.hide_amounts

    def side(value: dict | None) -> dict | None:
        return redact(value, hide) if value is not None else None

    return StrategyConfig(
        key=s.key,
        config=redact(dict(s.config or {}), hide),
        history=[
            ConfigChange(
                audit_id=r.id,
                at=r.ts,
                actor=r.actor_id or r.actor_kind,
                action=r.action,
                before=side(r.before),
                after=side(r.after),
                # Free text: blank for a hide-amounts viewer, paths cleaned for everyone.
                reason=(
                    "" if hide else (_clean_text(str((r.context or {}).get("reason") or "")) or "")
                ),
            )
            for r in rows
        ],
    )


def backtests(session: Session, p: Principal, key: str, limit: int = 50) -> list[BacktestRow]:
    s = get_strategy(session, key)
    rows = session.execute(
        select(Backtest)
        .where(Backtest.strategy_id == s.id)
        .order_by(Backtest.finished_at.desc().nulls_last(), Backtest.started_at.desc())
        .limit(limit)
    ).scalars()

    def metrics(m: dict[str, Any]) -> dict[str, Any]:
        if not p.hide_amounts:
            return dict(m)
        return {k: v for k, v in m.items() if k in BACKTEST_OPEN_METRICS}

    return [
        BacktestRow(
            id=str(r.id),
            status=r.status,
            started_at=r.started_at,
            finished_at=r.finished_at,
            period_start=r.period_start,
            period_end=r.period_end,
            metrics=metrics(r.metrics or {}),
            params=dict(r.params or {}) if not p.hide_amounts else {},
            skill_version_id=str(r.skill_version_id) if r.skill_version_id else None,
        )
        for r in rows
    ]


def _shown(key: str, path: Path) -> str:
    """The document's place without the machine's own path (a private folder may be anywhere)."""
    if path.is_relative_to(REPO_ROOT):
        return str(path.relative_to(REPO_ROOT))
    return f"{key}/{path.name}"


def spec(session: Session, key: str) -> StrategySpec:
    s = get_strategy(session, key)
    path = _spec_file(s)
    if path is None:
        raise HTTPException(status_code=404, detail="this strategy has no written spec")
    return StrategySpec(
        key=s.key,
        path=_shown(s.key, path),
        markdown=path.read_text(encoding="utf-8", errors="replace"),
    )


def strategy_id_for(session: Session, key: str | None) -> uuid.UUID | None:
    return get_strategy(session, key).id if key else None
