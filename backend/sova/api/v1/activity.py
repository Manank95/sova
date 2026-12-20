"""One ordered feed of what the agents, strategies and the owner did (P5 plan §5.1).

Assembled on read from rows the worker already writes; nothing is stored for it. Every
item names the query groups a screen should refetch (`topics`), so the dashboard updates
itself after a fill without knowing which job caused it.

Two properties of the underlying rows shape the reader:
- Rows written in one transaction share one timestamp (`now()` is the transaction start),
  so a page is never cut in the middle of a timestamp.
- A long job commits rows stamped minutes earlier, after the cursor has moved past them.
  Every read therefore looks `OVERLAP` behind the cursor and each item carries a stable
  `id`; the stream drops ids it has sent, a polling client drops ids it has shown.

Titles are plain text built from our own fields (symbols, keys, statuses). `detail` may
carry model- or news-derived text and is always rendered as text by the client.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal
from sova.api.v1.schemas import ActivityItem, ActivityPage, RunningJob
from sova.models import (
    Agent,
    AgentRun,
    AuditLog,
    Decision,
    Fill,
    Instrument,
    Order,
    Prediction,
    Signal,
    Strategy,
)

OVERLAP = timedelta(minutes=10)
DEFAULT_WINDOW = timedelta(hours=24)
MAX_LIMIT = 500
QUIET_AGENTS = ("system.heartbeat",)
# Audit actions worth a line in the feed; fills, orders and decisions have their own rows.
AUDIT_PREFIXES = (
    "strategy.status_changed",
    "strategy.config_changed",
    "strategy.promote",
    "strategy.paused",
    "strategy.flattened",
    "strategy.created",
    "allocation.",
    "risk_limit.",
    "user.",
    "order.cancelled",
    "corporate_action.",
    "theme.",
    "memory.",
    "skill.",
)
TRADING_KINDS = (
    "decision.approved",
    "decision.rejected",
    "order.placed",
    "fill",
    "prediction.registered",
    "prediction.scored",
)


class BadCursor(ValueError):
    """`after` is not a cursor this API issued."""


def encode_cursor(ts: datetime) -> str:
    # "Z", not "+00:00": a "+" that a caller forgets to URL-encode arrives as a space.
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def decode_cursor(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise BadCursor(f"not a cursor: {value!r}") from exc
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _item(at: datetime, **fields) -> ActivityItem:
    return ActivityItem(at=at, cursor=encode_cursor(at), **fields)


def _clip(text: str | None, n: int = 240) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _qty(value) -> str:
    return f"{value:f}".rstrip("0").rstrip(".") if value is not None else ""


def _ordered(stmt, column, newest: bool):
    """Oldest first after a cursor (nothing may be skipped); newest first for "the latest N"
    reads, so the per-source limit drops old rows, never new ones."""
    return stmt.order_by(column.desc() if newest else column).limit(MAX_LIMIT)


def _runs(
    session: Session, since: datetime, until: datetime | None, newest: bool
) -> list[ActivityItem]:
    out: list[ActivityItem] = []
    base = select(AgentRun, Agent.key).join(Agent, Agent.id == AgentRun.agent_id)
    base = base.where(Agent.key.notin_(QUIET_AGENTS))
    started = base.where(AgentRun.started_at > since)
    finished = base.where(AgentRun.finished_at > since)
    if until is not None:
        started = started.where(AgentRun.started_at <= until)
        finished = finished.where(AgentRun.finished_at <= until)
    for run, key in session.execute(_ordered(started, AgentRun.started_at, newest)):
        out.append(
            _item(
                run.started_at,
                id=f"run.started:{run.id}",
                kind="run.started",
                title=f"{key} started",
                detail=run.trigger,
                status=run.status,
                refs={"run": str(run.id)},
                topics=["jobs"],
            )
        )
    for run, key in session.execute(_ordered(finished, AgentRun.finished_at, newest)):
        failed = run.status == "failed"
        seconds = (run.finished_at - run.started_at).total_seconds()
        cost = f", ${float(run.cost_usd):.3f}" if run.cost_usd else ""
        out.append(
            _item(
                run.finished_at,
                id=f"run.finished:{run.id}",
                kind="run.failed" if failed else "run.finished",
                title=f"{key} {run.status} in {seconds:.0f}s{cost}",
                detail=_clip(run.error) if failed else "",
                status=run.status,
                refs={"run": str(run.id)},
                topics=["jobs", "desk"] if failed else ["jobs"],
            )
        )
    return out


def _predictions(
    session: Session, since: datetime, until: datetime | None, newest: bool
) -> list[ActivityItem]:
    out: list[ActivityItem] = []
    base = (
        select(Prediction, Agent.key, Instrument.symbol, Strategy.key)
        .outerjoin(Agent, Agent.id == Prediction.agent_id)
        .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
        .outerjoin(Strategy, Strategy.id == Prediction.strategy_id)
        .where(Prediction.mode == "live")
    )
    registered = base.where(Prediction.registered_at > since)
    scored = base.where(Prediction.scored_at > since)
    if until is not None:
        registered = registered.where(Prediction.registered_at <= until)
        scored = scored.where(Prediction.scored_at <= until)
    # `strategy:<key>` only for a call the strategy registered itself. A follower
    # (call_follower) acts on other agents' calls; which one it will follow is decided at
    # its next run, so that link is not knowable here and its page refetches on its own
    # decision items instead.
    for pred, agent, symbol, strategy in session.execute(
        _ordered(registered, Prediction.registered_at, newest)
    ):
        out.append(
            _item(
                pred.registered_at,
                id=f"prediction.registered:{pred.id}",
                kind="prediction.registered",
                title=f"{agent or 'unknown'} called {symbol or pred.market or '—'} "
                f"{pred.direction} at {float(pred.confidence):.2f}",
                detail=_clip(pred.claim),
                status=pred.status,
                symbol=symbol,
                market=pred.market,
                refs={"prediction": str(pred.id)},
                strategy=strategy,
                topics=["calls"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    for pred, agent, symbol, strategy in session.execute(
        _ordered(scored, Prediction.scored_at, newest)
    ):
        hit = (pred.outcome or {}).get("hit")
        verdict = "hit" if hit else ("unscorable" if pred.status != "scored" else "miss")
        brier = f", Brier {float(pred.brier):.3f}" if pred.brier is not None else ""
        out.append(
            _item(
                pred.scored_at,
                id=f"prediction.scored:{pred.id}",
                kind="prediction.scored",
                title=f"{agent or 'unknown'} {symbol or pred.market or '—'} "
                f"{pred.direction}: {verdict}{brier}",
                detail=_clip(pred.claim),
                status=verdict,
                symbol=symbol,
                market=pred.market,
                refs={"prediction": str(pred.id)},
                strategy=strategy,
                # A scored call is no longer open: the Desk's open-calls count changed.
                topics=["calls", "desk"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    return out


def _decisions(
    session: Session,
    since: datetime,
    until: datetime | None,
    newest: bool,
    portfolio_ids: tuple,
    hide_amounts: bool,
) -> list[ActivityItem]:
    stmt = (
        select(Decision, Instrument.symbol, Strategy.key)
        .join(Instrument, Instrument.id == Decision.instrument_id)
        .outerjoin(Signal, Signal.id == Decision.signal_id)
        .outerjoin(Strategy, Strategy.id == Signal.strategy_id)
        .where(
            Decision.created_at > since,
            Decision.portfolio_id.in_(portfolio_ids),
            Decision.status.in_(("approved", "executed", "rejected")),
        )
    )
    if until is not None:
        stmt = stmt.where(Decision.created_at <= until)
    out: list[ActivityItem] = []
    for d, symbol, strategy in session.execute(_ordered(stmt, Decision.created_at, newest)):
        failed = [c.get("check", "?") for c in (d.risk_checks or []) if not c.get("passed", True)]
        verdict = "rejected" if d.status == "rejected" else "approved"
        title = f"{strategy or 'manual'}: {d.action.upper()} {symbol} {verdict}"
        if failed:
            title += f" ({', '.join(failed)})"
        out.append(
            _item(
                d.created_at,
                id=f"decision:{d.id}",
                kind="decision.rejected" if d.status == "rejected" else "decision.approved",
                title=title,
                # The reason quotes notional and sizing; a hide-amounts viewer gets none of it.
                detail="" if hide_amounts else _clip(d.reason),
                status=d.status,
                strategy=strategy,
                symbol=symbol,
                refs={"decision": str(d.id)},
                topics=["desk"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    return out


def _orders_and_fills(
    session: Session,
    since: datetime,
    until: datetime | None,
    newest: bool,
    portfolio_ids: tuple,
    hide_amounts: bool,
) -> list[ActivityItem]:
    out: list[ActivityItem] = []
    orders = (
        select(Order, Instrument.symbol, Strategy.key)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .outerjoin(Strategy, Strategy.id == Order.strategy_id)
        .where(Order.placed_at > since, Order.portfolio_id.in_(portfolio_ids))
    )
    fills = (
        select(Fill, Order, Instrument.symbol, Instrument.currency, Strategy.key)
        .join(Order, Order.id == Fill.order_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .outerjoin(Strategy, Strategy.id == Order.strategy_id)
        .where(Fill.filled_at > since, Order.portfolio_id.in_(portfolio_ids))
    )
    if until is not None:
        orders = orders.where(Order.placed_at <= until)
        fills = fills.where(Fill.filled_at <= until)
    for o, symbol, strategy in session.execute(_ordered(orders, Order.placed_at, newest)):
        size = "" if hide_amounts else f" {_qty(o.quantity)}"
        out.append(
            _item(
                o.placed_at,
                id=f"order:{o.id}",
                kind="order.placed",
                title=f"{strategy or 'manual'}: {o.side.upper()}{size} {symbol} order placed",
                detail=o.order_type,
                status=o.status,
                strategy=strategy,
                symbol=symbol,
                refs={"order": str(o.id)},
                topics=["portfolio"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    for f, o, symbol, currency, strategy in session.execute(
        _ordered(fills, Fill.filled_at, newest)
    ):
        size = "" if hide_amounts else f" {_qty(f.quantity)}"
        out.append(
            _item(
                f.filled_at,
                id=f"fill:{f.id}",
                kind="fill",
                title=f"{strategy or 'manual'}: {o.side.upper()}{size} {symbol} "
                f"filled at {_qty(f.price)} {currency}",
                status="filled",
                strategy=strategy,
                symbol=symbol,
                refs={"fill": str(f.id), "order": str(o.id)},
                topics=["portfolio", "desk"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    return out


def _audit(
    session: Session, since: datetime, until: datetime | None, newest: bool
) -> list[ActivityItem]:
    stmt = select(AuditLog).where(
        AuditLog.ts > since, or_(*[AuditLog.action.like(f"{x}%") for x in AUDIT_PREFIXES])
    )
    if until is not None:
        stmt = stmt.where(AuditLog.ts <= until)
    out: list[ActivityItem] = []
    for row in session.execute(_ordered(stmt, AuditLog.ts, newest)).scalars():
        target = " ".join(x for x in (row.object_type, row.object_id) if x)
        out.append(
            _item(
                row.ts,
                id=f"audit:{row.id}",
                kind="audit",
                title=f"{row.action}{' — ' + target if target else ''}",
                detail=f"by {row.actor_kind}{' ' + row.actor_id if row.actor_id else ''}",
                refs={"audit": str(row.id)},
                topics=["desk", "portfolio", "review"],
            )
        )
    return out


def _allowed(p: Principal, kind: str) -> bool:
    if kind.startswith("run.") or kind == "audit":
        return p.is_admin
    if kind.startswith("prediction."):
        return p.can_see("calls")
    return p.can_see("positions")


def collect(
    session: Session,
    p: Principal,
    since: datetime,
    until: datetime | None = None,
    kinds: tuple[str, ...] | None = None,
    newest: bool = False,
) -> list[ActivityItem]:
    """Every item stamped after `since` (and up to `until`) this principal may see,
    oldest first. Trading rows are limited to the portfolios the principal can read; runs
    and calls belong to the shared engine. `newest` makes each source keep its latest
    rows when it has more than MAX_LIMIT in the window."""

    def wants(*prefixes: str) -> bool:
        return not kinds or any(k.startswith(prefixes) for k in kinds)

    items: list[ActivityItem] = []
    if p.is_admin and wants("run."):
        items += _runs(session, since, until, newest)
    if p.is_admin and wants("audit"):
        items += _audit(session, since, until, newest)
    if p.can_see("calls") and wants("prediction."):
        items += _predictions(session, since, until, newest)
    if p.can_see("positions") and p.portfolio_ids:
        scope = (since, until, newest, p.portfolio_ids, p.hide_amounts)
        if wants("decision."):
            items += _decisions(session, *scope)
        if wants("order.", "fill"):
            items += _orders_and_fills(session, *scope)
    items = [i for i in items if _allowed(p, i.kind) and (not kinds or i.kind in kinds)]
    items.sort(key=lambda i: (i.at, i.id))
    return items


def page(
    session: Session,
    p: Principal,
    after: str | None,
    limit: int = 100,
    kinds: tuple[str, ...] | None = None,
    now: datetime | None = None,
) -> ActivityPage:
    """The feed after a cursor. Without a cursor: the newest `limit` items of the last
    24 hours. With one: every item of the OVERLAP window behind it (late commits; the
    reader drops ids it has seen) plus up to `limit` items newer than it, cut only between
    timestamps - so the cursor always moves while anything newer exists. Raises BadCursor."""
    now = now or datetime.now(UTC)
    limit = max(1, min(int(limit), MAX_LIMIT))
    cursor = decode_cursor(after)
    if cursor is None:
        items = collect(session, p, now - DEFAULT_WINDOW, kinds=kinds, newest=True)[-limit:]
        return ActivityPage(items=items, next_cursor=encode_cursor(items[-1].at if items else now))
    items = collect(session, p, cursor - OVERLAP, kinds=kinds)
    behind = [i for i in items if i.at <= cursor]
    ahead = [i for i in items if i.at > cursor]
    if len(ahead) > limit:
        edge = ahead[limit - 1].at
        ahead = [i for i in ahead if i.at <= edge]
    newest = ahead[-1].at if ahead else cursor
    return ActivityPage(items=behind + ahead, next_cursor=encode_cursor(newest))


def timeline(
    session: Session, p: Principal, day: str | None, now: datetime | None = None
) -> list[ActivityItem]:
    """Trading activity (calls, decisions, orders, fills) of one UTC day, or of the last
    24 hours when no day is given; newest first."""
    now = now or datetime.now(UTC)
    if day:
        start = datetime.combine(date.fromisoformat(day), time.min, tzinfo=UTC)
        since, until = start - timedelta(microseconds=1), start + timedelta(days=1)
    else:
        since, until = now - DEFAULT_WINDOW, None
    items = collect(session, p, since, until, kinds=TRADING_KINDS, newest=True)
    return list(reversed(items))


def running(
    session: Session, now: datetime | None = None, max_age: timedelta = timedelta(hours=6)
) -> list[RunningJob]:
    """Runs in flight. A run 'running' for longer than `max_age` is a stranded row
    (lessons/0024), reported by the doctor, not shown as live work."""
    now = now or datetime.now(UTC)
    rows = session.execute(
        select(AgentRun, Agent.key)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            AgentRun.status == "running",
            AgentRun.started_at > now - max_age,
            Agent.key.notin_(QUIET_AGENTS),
        )
        .order_by(AgentRun.started_at)
    )
    return [
        RunningJob(
            run_id=str(run.id),
            agent=key,
            trigger=run.trigger,
            started_at=run.started_at,
            seconds=(now - run.started_at).total_seconds(),
            parent_run_id=str(run.parent_run_id) if run.parent_run_id else None,
        )
        for run, key in rows
    ]
