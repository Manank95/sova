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

Plan delay (P5 M2). Calls, events and themes are the shared engine's output, and a plan
may read them `intelligence.delay_hours` late (`access.intelligence_delay`). For such a
caller an item of those kinds enters the feed when it becomes visible: its `at` stays
the true time, its `cursor` (its position in THIS caller's feed) is `at + delay`, and
the feed is ordered and paged by that position. Otherwise a delayed item would arrive
hours behind a cursor that the caller's live items (fills, decisions) keep moving, and
would never be delivered.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from sova.api.v1 import wording
from sova.api.v1.access import Principal, intelligence_delay
from sova.api.v1.schemas import ActivityItem, ActivityPage, RunningJob
from sova.models import (
    Agent,
    AgentRun,
    AuditLog,
    Decision,
    Event,
    Fill,
    Instrument,
    Order,
    Prediction,
    Signal,
    Strategy,
    Theme,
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
    "portfolio.reserve_changed",
    "risk_limit.",
    "user.",
    "order.cancelled",
    "corporate_action.",
    "theme.",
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


def _item(at: datetime, shift: timedelta | None = None, **fields) -> ActivityItem:
    """`shift` is the caller's plan delay for this kind of item: the item's place in the
    feed is `at + shift`, the moment the caller may first see it."""
    return ActivityItem(at=at, cursor=encode_cursor(at + shift if shift else at), **fields)


def _pos(item: ActivityItem) -> datetime:
    """Where an item sits in the caller's feed (equal to `at` unless delayed)."""
    return decode_cursor(item.cursor) or item.at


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
    session: Session,
    since: datetime,
    until: datetime | None,
    newest: bool,
    shift: timedelta | None = None,
    cutoff: datetime | None = None,
) -> list[ActivityItem]:
    """`cutoff` is the caller's plan delay as an instant: a score written after it is
    not visible, so a registered call's status reads as it stood then."""
    from sova.api.v1.calls import listed, seen_status

    out: list[ActivityItem] = []
    base = (
        select(Prediction, Agent.name, Agent.key, Instrument.symbol, Strategy.key)
        .outerjoin(Agent, Agent.id == Prediction.agent_id)
        .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
        .outerjoin(Strategy, Strategy.id == Prediction.strategy_id)
        .where(Prediction.mode == "live", listed())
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
    for pred, name, agent, symbol, strategy in session.execute(
        _ordered(registered, Prediction.registered_at, newest)
    ):
        out.append(
            _item(
                pred.registered_at,
                shift,
                id=f"prediction.registered:{pred.id}",
                kind="prediction.registered",
                title=f"{wording.title_of(name, agent)}: {symbol or pred.market or '—'} "
                f"{pred.direction}, {wording.chance(str(pred.confidence))}",
                detail=_clip(wording.claim(pred.claim)),
                status=seen_status(pred, cutoff),
                symbol=symbol,
                market=pred.market,
                refs={"prediction": str(pred.id)},
                strategy=strategy,
                topics=["calls"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    for pred, name, agent, symbol, strategy in session.execute(
        _ordered(scored, Prediction.scored_at, newest)
    ):
        hit = (pred.outcome or {}).get("hit")
        verdict = "hit" if hit else ("unscorable" if pred.status != "scored" else "miss")
        said = {"hit": "was right", "miss": "was wrong"}.get(verdict, "could not be checked")
        out.append(
            _item(
                pred.scored_at,
                shift,
                id=f"prediction.scored:{pred.id}",
                kind="prediction.scored",
                title=f"{wording.title_of(name, agent)} {said}: {symbol or pred.market or '—'} "
                f"{pred.direction}",
                detail=_clip(wording.claim(pred.claim)),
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
        select(Decision, Instrument.symbol, Strategy.key, Strategy.name)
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
    for d, symbol, strategy, name in session.execute(_ordered(stmt, Decision.created_at, newest)):
        failed = [c.get("check", "?") for c in (d.risk_checks or []) if not c.get("passed", True)]
        verdict = "refused" if d.status == "rejected" else "approved"
        title = f"{wording.title_of(name, strategy)}: {d.action} {symbol}, {verdict}"
        if failed:
            title += f" because {wording.refusals(failed)}"
        out.append(
            _item(
                d.created_at,
                id=f"decision:{d.id}",
                kind="decision.rejected" if d.status == "rejected" else "decision.approved",
                title=title,
                # The reason quotes notional and sizing; a hide-amounts viewer gets none of it.
                detail="" if hide_amounts else _clip(wording.reason(d.reason)),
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
        select(Order, Instrument.symbol, Strategy.key, Strategy.name)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .outerjoin(Strategy, Strategy.id == Order.strategy_id)
        .where(Order.placed_at > since, Order.portfolio_id.in_(portfolio_ids))
    )
    fills = (
        select(Fill, Order, Instrument.symbol, Instrument.currency, Strategy.key, Strategy.name)
        .join(Order, Order.id == Fill.order_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .outerjoin(Strategy, Strategy.id == Order.strategy_id)
        .where(Fill.filled_at > since, Order.portfolio_id.in_(portfolio_ids))
    )
    if until is not None:
        orders = orders.where(Order.placed_at <= until)
        fills = fills.where(Fill.filled_at <= until)
    for o, symbol, strategy, name in session.execute(_ordered(orders, Order.placed_at, newest)):
        size = "" if hide_amounts else f" {_qty(o.quantity)}"
        out.append(
            _item(
                o.placed_at,
                id=f"order:{o.id}",
                kind="order.placed",
                title=f"{wording.title_of(name, strategy)}: order to {o.side}{size} {symbol} sent",
                detail="" if o.order_type == "market" else f"{o.order_type} order",
                status=o.status,
                strategy=strategy,
                symbol=symbol,
                refs={"order": str(o.id)},
                topics=["portfolio"] + ([f"strategy:{strategy}"] if strategy else []),
            )
        )
    for f, o, symbol, currency, strategy, name in session.execute(
        _ordered(fills, Fill.filled_at, newest)
    ):
        size = "" if hide_amounts else f" {_qty(f.quantity)}"
        out.append(
            _item(
                f.filled_at,
                id=f"fill:{f.id}",
                kind="fill",
                title=f"{wording.title_of(name, strategy)}: "
                f"{'bought' if o.side == 'buy' else 'sold'}{size} {symbol} "
                f"at {wording.number(str(f.price))} {currency}",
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
        AuditLog.ts > since,
        or_(*[AuditLog.action.like(f"{x}%") for x in AUDIT_PREFIXES]),
        # The review's own kinds (`_review`) are not listed twice.
        AuditLog.action.notin_(list(REVIEW_ACTIONS)),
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


# P5 M3: what an agent drafted for the owner and what the owner decided about it, and
# research the owner queued. Read from the audit rows those steps write; admin only.
REVIEW_ACTIONS = {
    "proposal.drafted": ("proposal.drafted", "Proposal drafted", ["review"]),
    "proposal.accepted": ("proposal.accepted", "Proposal accepted", ["review", "desk"]),
    "proposal.rejected": ("proposal.rejected", "Proposal rejected", ["review"]),
    "research.queued": ("research.queued", "Research queued", ["jobs"]),
    # P5 M5: the self-improvement loop.
    "skill.staged": ("skill.staged", "Skill version staged", ["review"]),
    "skill.activated": ("skill.activated", "Skill version activated", ["review", "calls"]),
    "skill.rejected": ("skill.rejected", "Skill version rejected", ["review"]),
    "review.weekly": ("review.weekly", "Weekly review", ["review", "jobs"]),
}


def _review_detail(kind: str, after: dict) -> str:
    """Ours only: keys, versions and counts, never the reviewer's words."""
    if kind.startswith("skill."):
        return f"{after.get('skill') or ''} v{after.get('version') or '?'}".strip()
    if kind == "review.weekly":
        return (
            f"{after.get('skill_versions', 0)} skill version(s), {after.get('params', 0)} "
            f"parameter and {after.get('allocations', 0)} allocation proposal(s); "
            f"{after.get('refused', 0)} refused by the policy"
        )
    return str(after.get("summary") or after.get("action") or after.get("kind") or "")


def _review(
    session: Session, since: datetime, until: datetime | None, newest: bool
) -> list[ActivityItem]:
    stmt = select(AuditLog).where(AuditLog.ts > since, AuditLog.action.in_(list(REVIEW_ACTIONS)))
    if until is not None:
        stmt = stmt.where(AuditLog.ts <= until)
    out: list[ActivityItem] = []
    for row in session.execute(_ordered(stmt, AuditLog.ts, newest)).scalars():
        kind, label, topics = REVIEW_ACTIONS[row.action]
        after = row.after or {}
        # Ours only: the action and the ids. The agent's reason and any headline stay in
        # the proposal itself, which the Review screen renders as untrusted text.
        what = _review_detail(kind, after)
        ref_key = {
            "research.queued": "research_run",
            "skill.staged": "skill_version",
            "skill.activated": "skill_version",
            "skill.rejected": "skill_version",
            "review.weekly": "run",
        }.get(kind, "proposal")
        out.append(
            _item(
                row.ts,
                id=f"{kind}:{row.id}",
                kind=kind,
                title=label,
                detail=_clip(what, 160),
                refs={ref_key: str(row.object_id), "audit": str(row.id)},
                topics=topics,
            )
        )
    return out


# P5 M4: the caller's own owner notes. From the audit rows memories.py writes, of THIS
# user only (`context.for_user`); the item names the note by kind and scope, never by its
# text, which the Review screen renders as untrusted.
MEMORY_ACTIONS = {
    "memory.proposed": ("memory.proposed", "Note proposed"),
    "memory.accepted": ("memory.accepted", "Note accepted"),
    "memory.rejected": ("memory.rejected", "Note rejected"),
    "memory.created": ("memory.changed", "Note added"),
    "memory.edited": ("memory.changed", "Note edited"),
    "memory.restored": ("memory.changed", "Note restored"),
    "memory.deleted": ("memory.deleted", "Note deleted"),
}


def _memories(
    session: Session, p: Principal, since: datetime, until: datetime | None, newest: bool
) -> list[ActivityItem]:
    stmt = select(AuditLog).where(
        AuditLog.ts > since,
        AuditLog.action.in_(list(MEMORY_ACTIONS)),
        AuditLog.object_type == "memory",
        AuditLog.context["for_user"].astext == p.user.id,
    )
    if until is not None:
        stmt = stmt.where(AuditLog.ts <= until)
    out: list[ActivityItem] = []
    for row in session.execute(_ordered(stmt, AuditLog.ts, newest)).scalars():
        kind, label = MEMORY_ACTIONS[row.action]
        after = row.after or {}
        what = " · ".join(str(after.get(k)) for k in ("kind", "scope") if after.get(k))
        out.append(
            _item(
                row.ts,
                id=f"{kind}:{row.id}",
                kind=kind,
                title=label,
                detail=_clip(what, 120),
                status=str(after.get("status") or "") or None,
                refs={"memory": str(row.object_id), "audit": str(row.id)},
                topics=["review"],
            )
        )
    return out


def _events(
    session: Session,
    since: datetime,
    until: datetime | None,
    newest: bool,
    floor: float,
    shift: timedelta | None = None,
) -> list[ActivityItem]:
    """Events triage scored at or above the ticker floor. The title is ours; the
    headline goes in `detail`, as text."""
    stmt = select(
        Event.id, Event.title, Event.importance, Event.event_type, Event.triaged_at, Event.attrs
    ).where(
        Event.triaged_at > since,
        # A Decimal, like the column: a float is compared as double precision and no
        # index on `importance` can serve it.
        Event.importance >= Decimal(str(floor)),
        Event.created_by_kind == "system",
        ~Event.attrs.has_key("duplicate_of"),
    )
    if until is not None:
        stmt = stmt.where(Event.triaged_at <= until)
    out: list[ActivityItem] = []
    for e in session.execute(_ordered(stmt, Event.triaged_at, newest)):
        attrs = e.attrs or {}
        symbols = (attrs.get("triage") or {}).get("affected_symbols") or []
        flagged = bool(attrs.get("injection_flag"))
        out.append(
            _item(
                e.triaged_at,
                shift,
                id=f"event.triaged:{e.id}",
                kind="event.triaged",
                title=f"News scored {float(e.importance) * 100:.0f} of 100"
                + (" - flagged for review" if flagged else ""),
                detail=_clip(e.title),
                status="needs_human_review" if flagged else "triaged",
                symbol=str(symbols[0])[:32] if symbols else None,
                refs={"event": str(e.id)},
                topics=["news"],
                needs_human_review=flagged,
            )
        )
    return out


def _stamp(value) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    return ts if ts is None or ts.tzinfo else ts.replace(tzinfo=UTC)


def _themes(
    session: Session,
    since: datetime,
    until: datetime | None,
    newest: bool,
    shift: timedelta | None = None,
    cutoff: datetime | None = None,
) -> list[ActivityItem]:
    """A theme analysed, re-activated or merged away, from the stamps on the theme row
    (`last_analysed_at`, `attrs.reactivated_at`, `attrs.merged_at`). The row keeps only
    the latest of each, which is all a live feed needs. Only themes with a stamp inside
    the window are read (the stream asks every two seconds); under a plan delay a theme
    is named by the title the caller may read."""
    from sova.api.v1.calls import theme_titles

    out: list[ActivityItem] = []
    # ISO stamps in UTC sort like the instants they name; a second of slack covers a
    # stamp written without microseconds, and the exact test is redone below.
    edge = (since - timedelta(seconds=1)).isoformat()
    stmt = select(
        Theme.id, Theme.title, Theme.stage, Theme.last_analysed_at, Theme.created_at, Theme.attrs
    ).where(
        or_(
            Theme.last_analysed_at > since,
            Theme.attrs["reactivated_at"].astext > edge,
            Theme.attrs["merged_at"].astext > edge,
        )
    )
    if cutoff is not None:
        stmt = stmt.where(Theme.created_at <= cutoff)
    rows = session.execute(stmt).all()
    titles = theme_titles(session, [(t.id, t.title, t.last_analysed_at) for t in rows], cutoff)
    for t in rows:
        attrs = t.attrs or {}
        into = attrs.get("merged_into")
        for what, at, title, status in (
            ("analysed", t.last_analysed_at, f"Theme reviewed: {t.stage or 'not rated'}", None),
            ("reactivated", _stamp(attrs.get("reactivated_at")), "Theme is active again", None),
            ("merged", _stamp(attrs.get("merged_at")), f"Theme merged into {into}", "merged"),
        ):
            if at is None or at <= since or (until is not None and at > until):
                continue
            out.append(
                _item(
                    at,
                    shift,
                    id=f"theme.{what}:{t.id}:{encode_cursor(at)}",
                    kind="theme.updated",
                    title=title,
                    detail=_clip(titles[t.id]),
                    status=status or what,
                    refs={"theme": str(t.id)},
                    topics=["themes"],
                )
            )
    out.sort(key=lambda i: i.at)
    return out[-MAX_LIMIT:] if newest else out[:MAX_LIMIT]


def _allowed(p: Principal, kind: str) -> bool:
    if kind.startswith("memory."):
        return p.has_memory
    if kind.startswith(("run.", "proposal.", "research.", "skill.")) or kind in (
        "audit",
        "review.weekly",
    ):
        return p.is_admin
    if kind.startswith("prediction."):
        return p.can_see("calls")
    if kind.startswith("event."):
        return p.can_see("news")
    if kind.startswith("theme."):
        return p.can_see("themes")
    return p.can_see("positions")


def collect(
    session: Session,
    p: Principal,
    since: datetime,
    until: datetime | None = None,
    kinds: tuple[str, ...] | None = None,
    newest: bool = False,
    now: datetime | None = None,
    dated: bool = False,
) -> list[ActivityItem]:
    """Every item whose place in the caller's feed is after `since` (and up to `until`),
    oldest first. Trading rows are limited to the portfolios the principal can read; runs,
    calls, events and themes belong to the shared engine, and the last three follow the
    caller's plan delay (module docstring). `newest` makes each source keep its latest
    rows when it has more than MAX_LIMIT in the window.

    `dated` is for a read of a stretch of time as it happened (the Desk timeline of a
    day), not a cursor read: a delayed caller then gets the engine's items of exactly
    that stretch, at their own times, up to their cutoff - not the items that became
    visible to them in it, which belong to the day before."""
    from sova.config import get_settings

    def wants(*prefixes: str) -> bool:
        return not kinds or any(k.startswith(prefixes) for k in kinds)

    try:
        delay = intelligence_delay(p)
        intelligence = True
    except (TypeError, ValueError, OverflowError):  # unreadable: hide the engine's output
        delay, intelligence = None, False
    # The engine's rows are read `delay` earlier and never past the caller's cutoff.
    engine_since, engine_until, shift, cutoff = since, until, delay, None
    if delay:
        cutoff = (now or datetime.now(UTC)) - delay  # statuses read as they stood then
        if dated:
            shift = None
            engine_until = min(until, cutoff) if until is not None else cutoff
        else:
            engine_since = since - delay
            engine_until = min(until - delay, cutoff) if until is not None else cutoff
    engine_window = (engine_since, engine_until, newest)

    items: list[ActivityItem] = []
    if p.is_admin and wants("run."):
        items += _runs(session, since, until, newest)
    if p.is_admin and wants("audit"):
        items += _audit(session, since, until, newest)
    if p.is_admin and wants("proposal.", "research.", "skill.", "review."):
        items += _review(session, since, until, newest)
    if p.has_memory and wants("memory."):
        items += _memories(session, p, since, until, newest)
    if intelligence and p.can_see("calls") and wants("prediction."):
        items += _predictions(session, *engine_window, shift=shift, cutoff=cutoff)
    if intelligence and p.can_see("news") and wants("event."):
        floor = float(get_settings().news_ticker_min_importance)
        items += _events(session, *engine_window, floor, shift=shift)
    if intelligence and p.can_see("themes") and wants("theme."):
        items += _themes(session, *engine_window, shift=shift, cutoff=cutoff)
    if p.can_see("positions") and p.portfolio_ids:
        scope = (since, until, newest, p.portfolio_ids, p.hide_amounts)
        if wants("decision."):
            items += _decisions(session, *scope)
        if wants("order.", "fill"):
            items += _orders_and_fills(session, *scope)
    items = [i for i in items if _allowed(p, i.kind) and (not kinds or i.kind in kinds)]
    items.sort(key=lambda i: (_pos(i), i.id))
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
        found = collect(session, p, now - DEFAULT_WINDOW, kinds=kinds, newest=True, now=now)
        items = found[-limit:]
        return ActivityPage(
            items=items, next_cursor=encode_cursor(_pos(items[-1]) if items else now)
        )
    items = collect(session, p, cursor - OVERLAP, kinds=kinds, now=now)
    behind = [i for i in items if _pos(i) <= cursor]
    ahead = [i for i in items if _pos(i) > cursor]
    if len(ahead) > limit:
        edge = _pos(ahead[limit - 1])
        ahead = [i for i in ahead if _pos(i) <= edge]
    newest = _pos(ahead[-1]) if ahead else cursor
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
    items = collect(session, p, since, until, kinds=TRADING_KINDS, newest=True, now=now, dated=True)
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
