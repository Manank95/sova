"""Fund controls: the few things the owner may change from the dashboard (P5 plan §5).

Every function here is reached only through `AdminWrite` (a human admin acting as
themselves, never while previewing another user), takes a `reason`, runs under an
`Idempotency-Key`, writes `audit_log` with the admin as the actor and returns the audit
id. Each one does what the owner's CLI command does, by calling the same function:

| Endpoint                    | Same as                          | Calls                        |
|-----------------------------|----------------------------------|------------------------------|
| POST strategies/{k}/pause   | `sova paper promote --to paused` | same status write and audit  |
| POST strategies/{k}/resume  | (back to `paper` only)           | same status write and audit  |
| POST strategies/{k}/flatten | `sova paper flatten <k>`         | `cli._paper_engine`, flatten |
| PUT allocations/{k}         | `sova allocate set`              | `cli.set_owner_allocation`   |

What these can never do, by construction: set a status to `live`, move a strategy out of
`draft` / `backtest` (promotion stays `make promote`, with its evidence gate), place an
opening order for the fund (flatten only emits closes), touch the owner reserve, or read a
credential. The owner's own manual account takes orders elsewhere (`manual_routes.py`).

ADMIN-GUARDED, NOT ELIGIBLE FOR ANY AGENT TOOL REGISTRY: `set_bounds` (allocation min /
max / loss / profit limits) and `set_risk_limit`. They change what the deterministic risk
layer will refuse, so they must not be callable by chat, by an MCP client or by any agent,
and nothing may propose them. On top of the rules above they require the value the screen
showed (`expected`; a mismatch is 409, so a stale screen cannot overwrite a newer change)
and the name typed back (`confirm`), and they put old -> new in both the audit row and the
response. `paper_mode` and the `orders.mode = 'paper'` CHECK (ADR-0005) are not limits and
are not editable here or anywhere.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal
from sova.api.v1.schemas import (
    BoundsBody,
    LimitOverride,
    MutationResult,
    ReasonBody,
    RiskLimitBody,
    RiskLimitChange,
    RiskLimitOut,
    RiskLimitRow,
    RiskLimitsOut,
    TargetBody,
)
from sova.api.v1.strategies import get_strategy, paused_from
from sova.execution import portfolio as ledger
from sova.models import (
    Allocation,
    AuditLog,
    IdempotencyKey,
    Instrument,
    Order,
    Portfolio,
    RiskLimit,
    Strategy,
)
from sova.risk.allocation import Allocator
from sova.services import audit

KEY_PATTERN = re.compile(r"[A-Za-z0-9._:\-]{8,200}")
KEY_REUSED = "idempotency_key_reused"
PAUSE_REASON = "owner pause (dashboard)"
ROUTE_MAX = 200  # idempotency_keys.route; a longer path names nothing that exists
KEY_TTL = timedelta(days=7)
PCT_Q = Decimal("0.001")  # allocations.*_pct are Numeric(6, 3)
OPEN_ORDERS = ("new", "submitted", "partially_filled")
TRADING = ("paper", "live")
FLATTEN_REASON = "owner flatten (dashboard)"
BUDGET_TOLERANCE = Decimal("0.5")  # the slack `sova allocate set` allows before it warns
HUNDRED = Decimal("100")

# Every limit the risk engine reads from `risk_limits`: the JSON field it looks for, the
# unit, and the BAND a value must fall in. Anything else is rejected, so a row the engine
# would ignore (and silently fall back to its default) can never be written.
#
# The band keeps each check meaningful. The lower bound is a value at which normal paper
# trading still passes (never 0: a zero cap is "stop trading", which is what pause is
# for). The upper bound is about four times the engine default and always below the
# point where the check can no longer fail (a 100 % position cap, a breaker that never
# trips, a week-old bar). Widening a band is a code change, on purpose: it is a decision
# about what the risk layer is for, not a setting.
LIMIT_SPECS: dict[str, tuple[str, str, str, float, float]] = {
    "max_position_pct": ("Largest single position", "pct", "pct", 1, 40),
    "instrument_exposure_pct": ("One instrument across strategies", "pct", "pct", 2, 80),
    "theme_exposure_pct": ("One sector / tag / asset class", "pct", "pct", 5, 90),
    "news_theme_exposure_pct": ("One intelligence theme", "pct", "pct", 2, 60),
    "news_theme_count_affected": (
        "Count a theme's affected list toward its cap (0 = calls only, 1 = also the list)",
        "pct",
        "flag",
        0,
        1,
    ),
    "currency_exposure_pct": ("One non-base currency", "pct", "pct", 5, 90),
    "liquidity_pct_adv": ("Entry size as % of 20-day average volume", "pct", "pct", 0.5, 20),
    "liquidity_crypto_notional_usd": ("Crypto entry notional", "usd", "usd", 1_000, 25_000),
    "daily_loss_breaker_pct": ("Daily loss that halts buying", "pct", "pct", 0.5, 12),
    "stale_data_hours": ("Oldest bar a trade may rest on", "hours", "hours", 24, 120),
}
NOT_EDITABLE = [
    "paper_mode: the paper-only gate (ADR-0005) is not a limit",
    "orders.mode: the database accepts only 'paper' orders (ADR-0005)",
    "reserved_capital: the owner reserve is set with `sova allocate reserve`, never here",
    "strategy_status, instrument_constraints, strategy_bucket: structural checks, no number",
]


# ----------------------------------------------------------------------- idempotency
def idempotent(
    session: Session,
    p: Principal,
    key: str | None,
    route: str,
    body: BaseModel,
    fn: Callable[[], MutationResult],
) -> MutationResult:
    """Run `fn` once per `Idempotency-Key`. The key row is inserted first, inside a
    savepoint with the effect, so: a repeat finds the stored answer and changes nothing;
    two requests racing on one key serialise on the primary key; and a request that
    fails leaves neither a key nor half an effect behind."""
    if not key:
        raise HTTPException(status_code=400, detail="an Idempotency-Key header is required")
    if not KEY_PATTERN.fullmatch(key):
        raise HTTPException(
            status_code=400,
            detail="Idempotency-Key must be 8-200 characters of letters, digits and . _ : -",
        )
    if len(route) > ROUTE_MAX:  # an over-long strategy or limit key: nothing by that name
        raise HTTPException(status_code=404, detail="no such strategy or limit")
    # Old keys go first, in the same transaction: a retry arrives within seconds, so a
    # week is ample, and the table stays small without a job of its own.
    session.execute(
        delete(IdempotencyKey).where(IdempotencyKey.created_at < datetime.now(UTC) - KEY_TTL)
    )
    digest = _digest(route, body)
    with session.begin_nested():
        inserted = session.execute(
            pg_insert(IdempotencyKey)
            .values(key=key, actor=p.actor.id, route=route, response={})
            .on_conflict_do_nothing()
            .returning(IdempotencyKey.key)
        ).first()
        if inserted is not None:
            result = fn()
            session.flush()
            session.execute(
                update(IdempotencyKey)
                .where(IdempotencyKey.key == key)
                .values(response={"request": digest, "result": result.model_dump(mode="json")})
            )
            return result
    answer = replayed(session, p, key, route, body)
    if answer is None:
        raise HTTPException(
            status_code=409, detail="a request with this Idempotency-Key is still in progress"
        )
    return answer


def _digest(route: str, body: BaseModel) -> str:
    text = route + "\n" + json.dumps(body.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def replayed(
    session: Session, p: Principal, key: str | None, route: str, body: BaseModel
) -> MutationResult | None:
    """The stored answer to a key already used, or None. A handler that must ask an outside
    source before it can act calls this first: the retry of a request that went through has to
    get its answer even while that source is down."""
    stored = session.execute(
        select(IdempotencyKey.actor, IdempotencyKey.route, IdempotencyKey.response).where(
            IdempotencyKey.key == (key or "")
        )
    ).first()
    if stored is None or "result" not in (stored.response or {}):
        return None
    digest = _digest(route, body)
    if stored.actor != p.actor.id or stored.route != route or stored.response["request"] != digest:
        # A stable prefix the client can match. Honest about what is known: the earlier
        # request under this key was applied; this one was not looked at.
        raise HTTPException(
            status_code=422,
            detail=f"{KEY_REUSED}: this key was already used for a different request; the "
            "earlier request may have been applied - reload before retrying",
        )
    return MutationResult(**{**stored.response["result"], "replayed": True})


def _audit(
    session: Session,
    p: Principal,
    action: str,
    object_type: str,
    object_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    reason: str,
    **context: Any,
) -> int:
    entry = audit.record(
        session,
        "user",
        action,
        actor_id=p.actor.id,
        object_type=object_type,
        object_id=object_id,
        before=before,
        after=after,
        context={"via": "api", "reason": reason.strip(), **context},
    )
    session.flush()
    return entry.id


# ------------------------------------------------------------ pause, resume, flatten
def _set_status(
    session: Session, p: Principal, s: Strategy, status: str, reason: str, **also: Any
) -> MutationResult:
    """The status write of `sova paper promote --to <status>`: the row and one
    `strategy.status_changed` audit entry with before / after. Only ever called with
    'paused', or with 'paper' for a strategy that was paused from 'paper'."""
    if status not in ("paused", "paper"):  # never 'live', never a promotion
        raise HTTPException(status_code=422, detail="this status cannot be set from the API")
    before = s.status
    s.status = status
    session.flush()
    audit_id = _audit(
        session,
        p,
        "strategy.status_changed",
        "strategy",
        str(s.id),
        {"status": before},
        {"status": status, **also},
        reason,
    )
    return MutationResult(
        audit_id=audit_id,
        detail=f"{s.key}: {before} -> {status}",
        before={"status": before},
        after={"status": status, **also},
    )


def pause(
    session: Session,
    p: Principal,
    key: str,
    body: ReasonBody,
    portfolio: Portfolio | None = None,
    now: datetime | None = None,
) -> MutationResult:
    """Stop a strategy from entering: status 'paused', and every buy of it that has not
    reached a broker is cancelled.

    This is stricter than `sova paper promote --to paused`, which writes the status only.
    The status stops NEW proposals (the risk engine's `strategy_status` check), but a buy
    already approved and deferred to the next open is filled by `fill_pending`, which
    does not look at the status. From a screen, "paused" has to mean "nothing more goes
    in", so the queued buys are cancelled here through the engine's own cancel path (an
    `order.cancelled` audit row each), as flatten does. Queued sells are left alone: an
    exit already on its way should complete. Positions are kept; flatten closes them.
    The engine and the risk engine's own loss-limit pause are unchanged."""
    from sova import cli
    from sova.api.v1.access import portfolio_for

    s = get_strategy(session, key)
    if s.status not in TRADING:
        raise HTTPException(
            status_code=409,
            detail=f"only a trading strategy can be paused; {s.key} is '{s.status}'",
        )
    portfolio = portfolio or portfolio_for(session, p)
    now = now or datetime.now(UTC)
    buys = _pending_buys(session, portfolio, s)
    cancelled = []
    if buys:
        engine = cli._paper_engine(session, portfolio, "sim", now, False)
        cancelled = engine._cancel_pending_buys(
            s, sorted({sym for _, sym in buys}), now, PAUSE_REASON, phase="pause"
        )
    left = len(_pending_buys(session, portfolio, s))  # queued through another broker
    sells = session.execute(
        select(func.count())
        .select_from(Order)
        .where(
            Order.portfolio_id == portfolio.id,
            Order.strategy_id == s.id,
            Order.side == "sell",
            Order.status == "new",
            Order.broker_order_id.is_(None),
        )
    ).scalar_one()
    result = _set_status(
        session,
        p,
        s,
        "paused",
        body.reason,
        buys_cancelled=len(cancelled),
        buys_left=left,
        sells_queued=int(sells),
        cancelled_order_ids=[str(x) for x in cancelled],
    )
    parts = [f"{len(cancelled)} queued buy(s) cancelled"]
    if left:
        parts.append(f"{left} buy(s) queued through another broker were NOT cancelled")
    if sells:
        parts.append(f"{sells} queued sell(s) left to fill")
    result.detail += "; " + "; ".join(parts)
    return result


def resume(session: Session, p: Principal, key: str, body: ReasonBody) -> MutationResult:
    """Back to the status the strategy was paused from, and only if that was 'paper'.
    A strategy that is draft, staged, backtest or retired is not "resumed" into trading:
    that is a promotion, and promotion is the owner's CLI command with its evidence gate."""
    s = get_strategy(session, key)
    if s.status != "paused":
        raise HTTPException(
            status_code=409, detail=f"only a paused strategy can be resumed; it is '{s.status}'"
        )
    before = paused_from(session, s)
    if before != "paper":
        raise HTTPException(
            status_code=409,
            detail=(
                "no audited pause from 'paper' was found for this strategy"
                if before is None
                else f"it was paused from '{before}'"
            )
            + "; use `sova paper promote` (the gated owner command) instead",
        )
    return _set_status(session, p, s, "paper", body.reason)


def _pending_buys(session: Session, portfolio: Portfolio, s: Strategy) -> list[tuple[Order, str]]:
    """The strategy's buys that have not reached a broker ('new', no broker id)."""
    return list(
        session.execute(
            select(Order, Instrument.symbol)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(
                Order.portfolio_id == portfolio.id,
                Order.strategy_id == s.id,
                Order.side == "buy",
                Order.status == "new",
                Order.broker_order_id.is_(None),
            )
        ).all()
    )


def flatten(
    session: Session,
    p: Principal,
    portfolio: Portfolio,
    key: str,
    body: ReasonBody,
    now: datetime | None = None,
) -> MutationResult:
    """Make one strategy flat: what `sova paper flatten <key>` does, and one thing more.

    1. Every buy of the strategy that has not reached a broker is cancelled, in ANY
       symbol, through the engine's own cancel path (`order.cancelled` audit row each).
       The engine's flatten cancels only the buys of symbols it is closing, so a buy
       queued in a name the strategy does not hold yet would otherwise fill at the next
       open and leave the "flat" strategy with a new position.
    2. Every open position that does not already have a close on its way is closed by
       `engine.flatten` (signal -> decision -> order; the sim broker fills now when the
       market is open and defers to the next open when it is closed). The risk engine is
       not consulted for a structural close, as on the CLI.

    A strategy with only queued buys is flattened by step 1 alone. 409 when there is
    nothing to do: no position and no queued buy, or every position already has its
    close queued ("already flattening"). Only cancels and closes are ever emitted."""
    from sova import cli

    s = get_strategy(session, key)
    now = now or datetime.now(UTC)
    held = {sym for sym, q in ledger.positions_by_symbol(session, portfolio, s.id).items() if q > 0}
    closing = set(
        session.execute(
            select(Instrument.symbol)
            .join(Order, Order.instrument_id == Instrument.id)
            .where(
                Order.portfolio_id == portfolio.id,
                Order.strategy_id == s.id,
                Order.side == "sell",
                Order.status.in_(OPEN_ORDERS),
            )
        ).scalars()
    )
    targets = sorted(held - closing)
    buys = _pending_buys(session, portfolio, s)
    if not targets and not buys:
        raise HTTPException(
            status_code=409,
            detail=f"{s.key} is already flattening: every position has a close queued"
            if held
            else f"{s.key} has no open positions and no queued buys: nothing to flatten",
        )
    engine = cli._paper_engine(session, portfolio, "sim", now, False)
    cancelled = (
        engine._cancel_pending_buys(s, sorted({sym for _, sym in buys}), now, FLATTEN_REASON)
        if buys
        else []
    )
    left = _pending_buys(session, portfolio, s)  # queued through another broker's engine
    report = engine.flatten(s, now=now, reason=FLATTEN_REASON, symbols=targets) if targets else None
    after = {
        "positions": len(targets),
        "closed": report.filled if report else 0,
        "queued": report.pending if report else 0,
        "refused": report.rejected if report else 0,
        "unfilled": report.unfilled if report else 0,
        "already_closing": sorted(held & closing),
        "buys_cancelled": len(cancelled),
        "buys_left": len(left),
        "order_ids": [str(x) for x in report.order_ids] if report else [],
        "decision_ids": [str(x) for x in report.decision_ids] if report else [],
        "cancelled_order_ids": [str(x) for x in cancelled],
    }
    audit_id = _audit(
        session,
        p,
        "strategy.flattened",
        "strategy",
        str(s.id),
        None,
        after,
        body.reason,
        portfolio_id=str(portfolio.id),
    )
    parts = [
        f"{len(targets)} position(s): {after['closed']} closed, {after['queued']} queued for "
        f"the next open, {after['refused']} refused",
        f"{len(cancelled)} queued buy(s) cancelled",
    ]
    if left:
        parts.append(f"{len(left)} buy(s) queued through another broker were NOT cancelled")
    if after["already_closing"]:
        parts.append(f"{len(after['already_closing'])} position(s) already had a close queued")
    return MutationResult(audit_id=audit_id, detail=f"{s.key}: " + "; ".join(parts), after=after)


# ----------------------------------------------------------------------- allocations
def _dec(value: Any) -> Decimal | None:
    """A percentage at the scale the column stores (0.001), so what is validated and
    compared is what will be written."""
    return None if value is None else Decimal(str(value)).quantize(PCT_Q)


def _same(a: Any, b: Any) -> bool:
    a, b = _dec(a), _dec(b)
    return (a is None and b is None) or (a is not None and b is not None and a == b)


def _pct3(value: Any) -> str | None:
    """As the column stores it (Numeric(6, 3)), so before and after read alike."""
    return None if value is None else str(Decimal(str(value)).quantize(Decimal("0.001")))


def _bounds(row: Allocation) -> dict[str, Any]:
    return {
        "target_pct": _pct3(row.target_pct),
        "min_pct": _pct3(row.min_pct),
        "max_pct": _pct3(row.max_pct),
        "loss_limit_pct": _pct3(row.loss_limit_pct),
        "profit_limit_pct": _pct3(row.profit_limit_pct),
    }


def _owner_row(session: Session, portfolio: Portfolio, s: Strategy, now: datetime) -> Allocation:
    """The owner's base row for a strategy (the allocator's own definition: the latest
    row not written by a rebalance), or 409 when there is none or it is a locked bucket."""
    allocator = Allocator(session)
    current = allocator.current_rows(portfolio, now).get(s.id)
    base = allocator._base_row(s.id, allocator._rows(portfolio.id, now))
    if current is None or base is None:
        raise HTTPException(
            status_code=409,
            detail=f"{s.key} has no allocation yet; `sova paper init` creates the first one",
        )
    if current.is_user_reserved or base.is_user_reserved:
        raise HTTPException(
            status_code=409, detail="this bucket is owner-reserved and cannot be changed here"
        )
    return base


def _owner_targets_sum(session: Session, portfolio: Portfolio) -> Decimal:
    """Owner targets of the trading strategies: the figure `sova allocate set` compares
    with the budget outside the reserve."""
    return Decimal(
        session.execute(
            select(func.coalesce(func.sum(Allocation.target_pct), 0))
            .join(Strategy, Strategy.id == Allocation.strategy_id)
            .where(
                Allocation.portfolio_id == portfolio.id,
                Allocation.effective_to.is_(None),
                Allocation.set_by_kind != "system",
                Strategy.status.in_(TRADING),
            )
        ).scalar_one()
    )


def set_target(
    session: Session, p: Principal, portfolio: Portfolio, key: str, body: TargetBody
) -> MutationResult:
    """`sova allocate set <key> --target-pct N`, with two things the CLI leaves to the
    owner's eye made into checks: the target must sit inside the stored [min, max], and
    raising it may not push the trading strategies' targets past what is outside the
    reserve. The stored bounds are kept (the CLI resets them to 0..2x target; here they
    belong to the admin-guarded bounds endpoint). One `allocation.changed` audit row,
    written by `cli.set_owner_allocation` with the admin as the actor."""
    from sova import cli

    s = get_strategy(session, key)
    now = datetime.now(UTC)
    base = _owner_row(session, portfolio, s, now)
    target = Decimal(str(body.target_pct)).quantize(Decimal("0.001"))
    lo, hi = base.min_pct, base.max_pct
    if (lo is not None and target < lo) or (hi is not None and target > hi):
        raise HTTPException(
            status_code=422,
            detail=f"target {target}% is outside the stored bounds {lo}..{hi}%",
        )
    old = Decimal(base.target_pct)
    if target == old:
        raise HTTPException(status_code=409, detail=f"the target is already {old}%")
    notes = ""
    if s.status in TRADING:
        budget = Allocator(session).budget_pct(portfolio, now)
        total = _owner_targets_sum(session, portfolio) - old + target
        if target > old and total > budget + BUDGET_TOLERANCE:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"targets of the trading strategies would sum to {total:.1f}% but only "
                    f"{budget:.1f}% is outside the reserve; lower another strategy first"
                ),
            )
        if total > budget:
            notes = (
                f"; targets now sum to {total:.1f}% against {budget:.1f}% outside the "
                "reserve, so every bucket is scaled down pro rata"
            )
    before = _bounds(base)
    _, alloc = cli.set_owner_allocation(
        session,
        portfolio,
        s,
        float(target),
        actor_id=p.actor.id,
        via="api",
        reason=body.reason,
        keep_bounds=True,
    )
    if lo is not None and hi is not None:  # the bounds this request was checked against
        alloc.min_pct, alloc.max_pct = lo, hi
    session.flush()
    after = _bounds(alloc)
    # The one audit row is the one `set_owner_allocation` wrote, with the admin as actor.
    audit_id = session.execute(
        select(func.max(AuditLog.id)).where(
            AuditLog.action == "allocation.changed", AuditLog.object_id == str(alloc.id)
        )
    ).scalar_one()
    return MutationResult(
        audit_id=audit_id,
        detail=f"{s.key}: target {old}% -> {target}%" + notes,
        before=before,
        after=after,
    )


def set_bounds(
    session: Session, p: Principal, portfolio: Portfolio, key: str, body: BoundsBody
) -> MutationResult:
    """ADMIN-GUARDED (module docstring): the owner's min / max and loss / profit limits
    for one strategy. Writes a new owner row with the same target and closes the rows in
    force, exactly as a target change does, so the history table shows it."""
    s = get_strategy(session, key)
    if body.confirm != s.key:
        raise HTTPException(status_code=422, detail="type the strategy key to confirm")
    now = datetime.now(UTC)
    base = _owner_row(session, portfolio, s, now)
    current = {
        "min_pct": base.min_pct,
        "max_pct": base.max_pct,
        "loss_limit_pct": base.loss_limit_pct,
        "profit_limit_pct": base.profit_limit_pct,
    }
    expected = body.expected.model_dump()
    stale = [k for k in current if not _same(current[k], expected[k])]
    if stale:
        raise HTTPException(
            status_code=409,
            detail="the stored limits changed since this screen loaded ("
            + ", ".join(f"{k} is {current[k]}" for k in stale)
            + "); reload and try again",
        )
    lo, hi = _dec(body.min_pct), _dec(body.max_pct)
    target = Decimal(base.target_pct)
    if lo > hi:
        raise HTTPException(status_code=422, detail="min_pct must not exceed max_pct")
    if not lo <= target <= hi:
        raise HTTPException(
            status_code=422,
            detail=f"the current target {target}% must stay inside the bounds; change it first",
        )
    sent = body.model_fields_set
    loss = _dec(body.loss_limit_pct) if "loss_limit_pct" in sent else base.loss_limit_pct
    profit = _dec(body.profit_limit_pct) if "profit_limit_pct" in sent else base.profit_limit_pct
    for name, value in (("loss_limit_pct", loss), ("profit_limit_pct", profit)):
        if value is not None and value < PCT_Q:
            raise HTTPException(
                status_code=422,
                detail=f"{name} must be at least {PCT_Q} % when set (it is stored to 3 places); "
                "send null to clear it",
            )
    before = _bounds(base)
    for row in session.execute(
        select(Allocation).where(
            Allocation.portfolio_id == portfolio.id,
            Allocation.strategy_id == s.id,
            Allocation.effective_from <= now,
        )
    ).scalars():
        if row.effective_to is None or row.effective_to > now:
            row.effective_to = now
    alloc = Allocation(
        portfolio_id=portfolio.id,
        strategy_id=s.id,
        target_pct=target,
        min_pct=lo,
        max_pct=hi,
        loss_limit_pct=loss,
        profit_limit_pct=profit,
        is_user_reserved=False,
        set_by_kind="user",
        set_by_id=p.actor.id,
        effective_from=now,
        rationale="owner bounds via the dashboard",
    )
    session.add(alloc)
    session.flush()
    after = _bounds(alloc)
    audit_id = _audit(
        session,
        p,
        "allocation.bounds_changed",
        "allocation",
        str(alloc.id),
        before,
        after,
        body.reason,
        strategy=s.key,
        portfolio_id=str(portfolio.id),
        guarded=True,
    )
    return MutationResult(
        audit_id=audit_id,
        detail=f"{s.key}: bounds {before['min_pct']}..{before['max_pct']}% -> {lo}..{hi}%",
        before=before,
        after=after,
    )


# ----------------------------------------------------------------------- risk limits
def _limit_rows(session: Session, portfolio: Portfolio) -> dict[tuple[str, bool], RiskLimit]:
    """(key, is portfolio-scoped) -> the newest active row, as the engine would pick."""
    out: dict[tuple[str, bool], RiskLimit] = {}
    for row in session.execute(
        select(RiskLimit)
        .where(
            RiskLimit.is_active.is_(True),
            (RiskLimit.portfolio_id == portfolio.id) | (RiskLimit.portfolio_id.is_(None)),
        )
        .order_by(RiskLimit.created_at.desc(), RiskLimit.id)
    ).scalars():
        out.setdefault((row.key, row.portfolio_id is not None), row)
    return out


def _number(raw: dict[str, Any] | None, field: str) -> float | None:
    try:
        return float(raw[field]) if raw and raw.get(field) is not None else None
    except (TypeError, ValueError):
        return None


def _row_out(row: RiskLimit | None, field: str) -> RiskLimitRow | None:
    if row is None:
        return None
    return RiskLimitRow(
        id=str(row.id),
        value=_number(row.value, field),
        raw=dict(row.value or {}),
        set_by_kind=row.set_by_kind,
        set_by=row.set_by_id,
        set_at=row.created_at,
    )


def risk_limits(session: Session, portfolio: Portfolio, history: int = 100) -> RiskLimitsOut:
    """Every limit in force with who set it and when, the engine's default beside it,
    and the change history. `effective` is read through the risk engine itself."""
    from sova.risk.engine import DEFAULTS, RiskEngine

    engine = RiskEngine(session)
    rows = _limit_rows(session, portfolio)
    # `stale_data_hours` is the one limit a strategy's own config replaces (the engine
    # reads `config.stale_data_hours` first), so the limit shown here does not bind those.
    overrides = {
        "stale_data_hours": [
            LimitOverride(strategy=key, value=float(value))
            for key, value in session.execute(
                select(Strategy.key, Strategy.config["stale_data_hours"].as_float())
                .where(
                    Strategy.config.has_key("stale_data_hours"),
                    Strategy.config["stale_data_hours"].as_string().is_not(None),
                    Strategy.status.notin_(("retired", "draft")),
                )
                .order_by(Strategy.key)
            )
            if value is not None
        ]
    }
    limits = []
    for key, (label, field, unit, lo, hi) in LIMIT_SPECS.items():
        scoped, shared = rows.get((key, True)), rows.get((key, False))
        # As the engine chooses: a portfolio row shadows the global one even when it
        # lacks the field (the default then applies).
        chosen = scoped or shared
        source = "default"
        if chosen is not None and _number(chosen.value, field) is not None:
            source = "portfolio" if chosen is scoped else "global"
        limits.append(
            RiskLimitOut(
                key=key,
                label=label,
                field=field,
                unit=unit,
                min=lo,
                max=hi,
                default=float(DEFAULTS[key]),
                effective=float(engine._limit(portfolio.id, key, field)),
                source=source,
                global_row=_row_out(shared, field),
                portfolio_row=_row_out(scoped, field),
                global_shadowed=shared is not None and scoped is not None,
                overridden_by=overrides.get(key, []),
            )
        )
    changes = session.execute(
        select(AuditLog)
        .where(AuditLog.action.like("risk_limit.%"))
        .order_by(AuditLog.ts.desc(), AuditLog.id.desc())
        .limit(history)
    ).scalars()
    return RiskLimitsOut(
        portfolio=portfolio.name,
        limits=limits,
        history=[
            RiskLimitChange(
                audit_id=r.id,
                at=r.ts,
                actor=r.actor_id or r.actor_kind,
                key=r.object_id or "",
                scope=str((r.context or {}).get("scope") or ""),
                before=r.before,
                after=r.after,
                reason=str((r.context or {}).get("reason") or ""),
            )
            for r in changes
        ],
        not_editable=NOT_EDITABLE,
    )


def _engine_default(key: str) -> Decimal:
    from sova.risk.engine import DEFAULTS

    return DEFAULTS[key]


def _limit_value(key: str, value: Any) -> tuple[str, float]:
    """(field, number) for a value the engine will understand, else 422."""
    if key == "paper_mode":
        raise HTTPException(
            status_code=422,
            detail="paper_mode is not a limit: the paper-only gate (ADR-0005) is not editable",
        )
    if key not in LIMIT_SPECS:
        raise HTTPException(
            status_code=422,
            detail=f"unknown risk limit '{key}'; known: {', '.join(sorted(LIMIT_SPECS))}",
        )
    _, field, unit, lo, hi = LIMIT_SPECS[key]
    if isinstance(value, dict):
        if set(value) != {field}:
            raise HTTPException(
                status_code=422,
                detail=f"the risk engine reads {{'{field}': number}} for {key}, nothing else",
            )
        value = value[field]
    number = float(value)
    if unit == "flag":
        if number not in (0.0, 1.0):
            raise HTTPException(status_code=422, detail=f"{key} is a switch: 0 or 1")
    elif not math.isfinite(number) or not lo <= number <= hi:
        raise HTTPException(
            status_code=422,
            detail=f"{key} must be between {lo:g} and {hi:g} (engine default "
            f"{float(_engine_default(key)):g}): outside that band the check either blocks "
            "normal trading or can no longer fail. Widening the band is a code change.",
        )
    return field, number


def set_risk_limit(
    session: Session, p: Principal, portfolio: Portfolio, key: str, body: RiskLimitBody
) -> MutationResult:
    """ADMIN-GUARDED (module docstring): one risk limit, for every portfolio (`global`)
    or for the admin's own (`portfolio`). The previous active rows of that key and scope
    are switched off and a new row is written, so the table itself is the history."""
    field, number = _limit_value(key, body.value)
    if body.confirm != key:
        raise HTTPException(status_code=422, detail="type the limit key to confirm")
    scoped = body.portfolio_scope == "portfolio"
    current = _limit_rows(session, portfolio).get((key, scoped))
    in_force = _number(current.value if current else None, field)
    if not _same(in_force, body.expected):
        raise HTTPException(
            status_code=409,
            detail=f"{key} ({body.portfolio_scope}) is "
            + ("not set" if in_force is None else f"{in_force:g}")
            + " now, not what this screen showed; reload and try again",
        )
    owner_scope = (
        RiskLimit.portfolio_id == portfolio.id if scoped else RiskLimit.portfolio_id.is_(None)
    )
    session.execute(
        update(RiskLimit)
        .where(RiskLimit.key == key, RiskLimit.is_active.is_(True), owner_scope)
        .values(is_active=False)
    )
    value = {field: int(number) if number == int(number) else number}
    row = RiskLimit(
        portfolio_id=portfolio.id if scoped else None,
        key=key,
        value=value,
        is_active=True,
        set_by_kind="user",
        set_by_id=p.actor.id,
        created_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    # What the engine uses now. A global change does nothing for a portfolio that has its
    # own row: say so instead of reporting a success that changed no behaviour.
    from sova.risk.engine import RiskEngine

    effective = float(RiskEngine(session)._limit(portfolio.id, key, field))
    shadowed = not scoped and (key, True) in _limit_rows(session, portfolio)
    before = {"value": dict(current.value) if current else None, "scope": body.portfolio_scope}
    after = {
        "value": value,
        "scope": body.portfolio_scope,
        "risk_limit_id": str(row.id),
        "effective": effective,
        "shadowed": shadowed,
    }
    audit_id = _audit(
        session,
        p,
        "risk_limit.changed",
        "risk_limit",
        key,
        before,
        after,
        body.reason,
        scope=body.portfolio_scope,
        portfolio_id=str(portfolio.id) if scoped else None,
        guarded=True,
    )
    return MutationResult(
        audit_id=audit_id,
        detail=f"{key} ({body.portfolio_scope}): "
        + ("engine default" if in_force is None else f"{in_force:g}")
        + f" -> {number:g}"
        + (
            f"; shadowed by the portfolio row: {portfolio.name} still uses {effective:g}"
            if shadowed
            else f"; in effect for {portfolio.name}: {effective:g}"
        ),
        before=before,
        after=after,
    )


# ------------------------------------------------------------------- strategy parameters
def set_strategy_param(
    session: Session,
    p: Principal,
    key: str,
    param: str,
    value: Any,
    expected: Any,
    reason: str,
    **context: Any,
) -> MutationResult:
    """One strategy parameter (P5 M5), the only config write the API has. Reached ONLY by
    accepting a `param` proposal of the weekly review (`proposals.accept`): never a route
    of its own, never a tool, never proposable from chat (tests/test_tools_registry.py).

    Checks again, at accept time, everything the review checked when it drafted: the key
    is in `review_policy.PARAMS` for this strategy and not a forbidden kind of key, the
    value is a number inside its bounds and keeps the strategy's ordering rules
    (`skip_days` below `lookback_days`), and `expected` - the value the owner's screen
    showed - is still the value in force (409 otherwise, lessons/0028). Any status other
    than `paper` is refused. Writes `strategies.config[param]` and one
    `strategy.config_changed` audit row with the admin as actor and before / after, the
    shape every earlier config change in the log has. Only a strategy in `paper`."""
    from sova.execution.registry import available
    from sova.intelligence import review_policy

    s = get_strategy(session, key)
    # The row is locked before its config is read: two parameter proposals of one strategy
    # accepted at once would otherwise each write the whole config and one would be lost.
    s = session.execute(
        select(Strategy)
        .where(Strategy.id == s.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if s.status != "paper":
        raise HTTPException(
            status_code=409,
            detail=f"only a strategy in paper has its parameters changed from here; it is "
            f"'{s.status}'",
        )
    cls = available().get(s.key)
    defaults = dict(getattr(cls, "default_config", {}) or {}) if cls else {}
    config = dict(s.config or {})
    current = review_policy.current_value(config, defaults, param)
    try:
        new = review_policy.check_param(s.key, param, value, {**defaults, **config})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not _same_value(current, expected):
        raise HTTPException(
            status_code=409,
            detail=f"{s.key}.{param} is {current!r} now, not the {expected!r} this screen "
            "showed; reload and try again",
        )
    if _same_value(current, new):
        raise HTTPException(status_code=409, detail=f"{s.key}.{param} is already {new!r}")
    s.config = {**config, param: new}
    session.flush()
    audit_id = _audit(
        session,
        p,
        "strategy.config_changed",
        "strategy",
        str(s.id),
        {param: current},
        {param: new},
        reason,
        strategy=s.key,
        **context,
    )
    return MutationResult(
        audit_id=audit_id,
        detail=f"{s.key}: {param} {current!r} -> {new!r}",
        before={param: current},
        after={param: new},
    )


def _same_value(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return a == b
