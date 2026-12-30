"""Call follower — paper "learning mode" (owner decision 2026-11-21): every scored
directional call by a configured agent takes one small fixed-notional PAPER position,
held until the call's own horizon ends, so each call has a P&L next to its Brier score.

Nothing here is agent-specific. Config (`strategies.config`, defaults in `DEFAULTS`)
names the agents to follow, the notional per call, the optional confidence floor, the
caps (concurrent positions, positions per symbol, holding sessions), what to do with a
call on a symbol already held (`add` or `skip`) and three maps:

- `proxy_map`: predicted instrument that cannot be bought (future, index, FX pair) ->
  the ETF bought for an `up` call;
- `inverse_map`: instrument (or its proxy) -> the inverse ETF bought for a `down` call.
  The ledger and the simulator are long-only (a sell is capped by what is held), so a
  `down` call with no inverse mapping is recorded as NOT EXPRESSIBLE, never shorted;
- `entity_proxy`: entity name -> instrument, for calls registered on an entity.

A prediction that carries prices in its attrs (`stop_loss`, `target_price`,
`entry_limit` — the keys are config) gets them honoured on the PREDICTED instrument's
daily bars, in the call's direction: that is how `daily_picks` picks become tradable
without the advisory strategy ever emitting a signal (its scoreboard is untouched).

Every call the follower looks at ends in exactly one durable outcome, once:

- a buy signal -> the normal engine path (sizing, the real RiskEngine, order, fill).
  The signal carries `prediction_id`; an approved decision is "followed", a rejected one
  is "rejected by risk" with the failed checks on the decision row. A call with ANY
  decision is never proposed again (no double-following across ticks or restarts; an
  advisory transaction lock serialises overlapping jobs);
- or one `call_follower.skipped` audit row (object = the prediction) with an outcome
  (`not_expressible`, `duplicate_call`, `symbol_cap`, `capacity`, `entry_limit`,
  `horizon_too_short`, `below_confidence_floor`, `evidence_flagged`) and the reason.

Never followed, and not recorded: retrodiction-mode predictions (also under a sim
clock), `neutral` / `volatile` calls, agents outside `agents` or matching
`exclude_agents`, and calls older than `max_entry_delay_hours` (entering late measures a
different call).

Exits (each tagged with the call's `prediction_id`): the prediction's `horizon_end`,
`max_holding_sessions`, a stop or target from the prediction, or — under the wall clock
only — the prediction being withdrawn / invalidated. Leveraged instruments are opened
only while their market is open and sized at notional / leverage; the engine's
structural `max_holding_days` flatten closes them before the close and the report
attributes that close to the call.

Timing: `on_event` (the 15-minute `predictions.dispatch` job) acts on the predictions
citing the event and runs the exit checks; `on_schedule` (the generic `paper.run` tick)
runs the exit checks and sweeps every call the event path did not see. Orders decided
while a market is closed fill at the next `paper.fill` / `paper.fill.nse` slot.

A refused exit is re-proposed at most once per `exit_retry_hours` and listed by the
report as past its horizon; a deferred buy whose call ended before the fill is
cancelled. Until 2026-11-22 the simulator filled at the last stored close, which predates the call
(it now fills at the next session's open), so
the report also re-prices every entry at the first session open after the call.

`follow_report()` answers "would following these calls have made or lost money, net of
the simulator's fees": per source agent the calls followed / not expressible / skipped /
rejected by risk, and realised plus open P&L, attributed per call from the fills.
"""

from __future__ import annotations

import fnmatch
import hashlib
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from sova.execution import intraday
from sova.execution import portfolio as pf
from sova.execution.fx import FxCache
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext
from sova.knowledge import calendar as mcal
from sova.models import (
    Agent,
    AuditLog,
    Decision,
    Entity,
    Event,
    Fill,
    Instrument,
    Order,
    Portfolio,
    Prediction,
    PredictionEvidence,
    Signal,
    Strategy,
)
from sova.services import audit
from sova.strategies._calls_common import clock_is_live, horizon_label

KEY = "call_follower"
ACTOR = "strategy.call_follower"
SKIP_ACTION = "call_follower.skipped"
ACTED = ("approved", "executed")
DEAD_ORDER_STATUSES = ("cancelled", "rejected", "expired")
REVIEW_FLAGS = ("injection_flag", "needs_human_review")
ZERO = Decimal(0)

DEFAULTS: dict[str, Any] = {
    # Agents whose live directional predictions are followed (exact `agents.key`).
    "agents": [
        "research.synthesizer",
        "agent.daily_picks",
        "agent.macro_event",
        "theme.analyst",  # the theme layer's calls (intelligence/themes.py)
    ],
    # Never followed even if listed above (fnmatch patterns): forecast baselines and the
    # ETF operator's null baselines are yardsticks, not calls.
    "exclude_agents": ["forecast.*", "*.null_*"],
    "directions": ["up", "down"],  # neutral / volatile have no long-only expression
    # Fixed notional per call in the portfolio's base currency: 1% of a 100k book. The
    # engine converts foreign (INR) prices through the FX bar and fails closed without one.
    "notional_per_call": 1000.0,
    # No floor by default: the point is to learn from every call, the 0.45 ones included.
    "min_confidence": None,
    # x notional = the bucket the allocation must cover. Measured 2026-11-21 over 30 days:
    # swarm + picks, de-duplicated, hold 11 positions on average and 15 at most; plus up
    # to ~10 for the theme analyst (two calls a day, week-long horizons) and a few macro.
    "max_concurrent_positions": 30,
    "max_positions_per_symbol": 4,  # one per followed agent
    # A new same-direction call on a target already held: "add" opens another position
    # (up to max_positions_per_symbol), "skip" records the call as `symbol_cap`.
    "on_existing_position": "add",
    # An agent repeating itself: while its earlier call on the same instrument (or
    # entity) and direction is still open, the repeat is recorded as `duplicate_call`,
    # so one agent cannot fill a symbol's slots and crowd the other agents out.
    "one_per_agent_instrument_direction": True,
    # A refused exit (stale bar, paused strategy) is re-proposed at most once per this
    # many hours - one rejected decision per session, not one per 15-minute dispatch.
    "exit_retry_hours": 20,
    "max_holding_sessions": 10,  # market sessions since the fill, whatever the horizon
    "max_entry_delay_hours": 24,  # a call older than this is not entered late
    "min_hold_hours": 1.0,  # horizon must outlive the earliest possible fill by this much
    # Predicted instrument -> ETF bought for an `up` call (futures / indices / FX).
    "proxy_map": {
        "BZ=F": "BNO",
        "CL=F": "USO",
        "GC=F": "GLD",
        "ES=F": "SPY",
        "NQ=F": "QQQ",
        "RTY=F": "IWM",
        "DX-Y.NYB": "UUP",
        "^NSEI": "INDA",  # approximate: USD-quoted, US hours, carries USDINR
    },
    # Instrument (or its proxy) -> inverse ETF bought for a `down` call. Unleveraged
    # (-1x) where one exists; SOXX has only the 3x SOXS (max_holding_days 1).
    "inverse_map": {
        "SPY": "SH",
        "QQQ": "PSQ",
        "IWM": "RWM",
        "EEM": "EUM",
        "TLT": "TBF",
        "SOXX": "SOXS",
        "USDJPY=X": "FXY",  # USD/JPY down = yen up
    },
    "entity_proxy": {
        "US Dollar": "UUP",
        "Gold": "GLD",
        "Crude Oil": "USO",
        "Emerging Markets": "EEM",
    },
    "tradable_asset_classes": ["equity", "etf", "crypto"],
    "allow_leveraged": True,  # False: a leveraged target makes the call not expressible
    "scale_leveraged_notional": True,  # notional / leverage, so exposure stays ~1x
    # Prices a prediction may carry in `attrs` (first key present wins).
    "stop_attr_keys": ["stop_loss", "stop_price"],
    "target_attr_keys": ["target_price"],
    "entry_limit_attr_keys": ["entry_limit"],
    "entry_limit_tolerance_pct": 0.5,  # reference close may sit this far past the limit
    # "close": the daily close crossed the level (what a daily-bar simulator can act on);
    # "touch": the daily high/low reached it.
    "stop_trigger": "close",
    # Engine sizing: fractional units keep every call at the same notional whatever the
    # share price (a 600 USD ETF would otherwise be 600 or 1200, never 1000).
    "fractional_units": True,
    "bucket_pct": 30,  # fallback bucket when the allocator has no row (risk still refuses)
    "default_size_pct": 5,
    "asset_class": "etf",
}


# ------------------------------------------------------------------ pure helpers
@dataclass(frozen=True)
class Expression:
    """How a call is expressed long-only: `target` is None when it cannot be."""

    target: str | None
    reason: str
    via: str = "direct"  # direct | proxy | inverse
    leverage: float = 1.0


def leverage_of(constraints: dict[str, Any] | None) -> float:
    try:
        lev = float((constraints or {}).get("leveraged") or 1)
    except (TypeError, ValueError):
        lev = 1.0
    return lev if lev > 1 else 1.0


def resolve_expression(
    symbol: str | None,
    entity_name: str | None,
    direction: str,
    cfg: dict[str, Any],
    info: Callable[[str], dict[str, Any] | None],
) -> Expression:
    """Long-only expression of a call. `info(symbol)` returns the seeded instrument as
    {"asset_class", "constraints"} or None; an unseeded target is never created."""
    tradable = set(cfg.get("tradable_asset_classes") or [])
    proxy_map = cfg.get("proxy_map") or {}
    inverse_map = cfg.get("inverse_map") or {}

    def is_tradable(sym: str | None) -> bool:
        row = info(sym) if sym else None
        return row is not None and row.get("asset_class") in tradable

    underlying = symbol or (cfg.get("entity_proxy") or {}).get(entity_name or "")
    if not underlying:
        what = f"entity {entity_name!r}" if entity_name else "a call with no instrument"
        return Expression(None, f"{what} has no entity_proxy mapping")
    label = symbol or f"{entity_name} ({underlying})"
    if direction == "up":
        if is_tradable(underlying):
            target, via = underlying, "direct" if symbol else "proxy"
        else:
            target, via = proxy_map.get(underlying), "proxy"
            if target is None:
                row = info(underlying)
                kind = row.get("asset_class") if row else "unseeded instrument"
                return Expression(None, f"{label} is a {kind} with no proxy_map entry")
    elif direction == "down":
        target = inverse_map.get(underlying) or inverse_map.get(proxy_map.get(underlying, ""))
        via = "inverse"
        if target is None:
            return Expression(
                None, f"down call on {label}: no inverse_map entry (the book is long-only)"
            )
    else:
        return Expression(None, f"direction {direction!r} has no long-only expression")
    row = info(target)
    if row is None:
        return Expression(None, f"{via} target {target} for {label} is not a seeded instrument")
    if row.get("asset_class") not in tradable:
        return Expression(None, f"{via} target {target} is a {row.get('asset_class')}")
    lev = leverage_of(row.get("constraints"))
    if lev > 1 and not cfg.get("allow_leveraged", True):
        return Expression(None, f"{via} target {target} is leveraged x{lev:g}; allow_leveraged off")
    how = f"{label} {direction} -> buy {target}" + ("" if via == "direct" else f" ({via})")
    return Expression(target, how, via, lev)


def first_attr(attrs: dict[str, Any] | None, keys: Iterable[str]) -> Decimal | None:
    for key in keys or ():
        raw = (attrs or {}).get(key)
        if raw is None:
            continue
        try:
            val = Decimal(str(raw))
        except Exception:
            continue
        if val > 0:
            return val
    return None


def level_reason(
    direction: str,
    stop: Decimal | None,
    target: Decimal | None,
    high: Decimal,
    low: Decimal,
    close: Decimal,
    trigger: str = "close",
) -> str | None:
    """Stop / target check on the PREDICTED instrument's bar, in the call's direction
    (an `up` call is stopped below, a `down` call above). The stop wins a tie."""
    touch = trigger == "touch"
    up = direction == "up"
    adverse = (low if up else high) if touch else close
    favourable = (high if up else low) if touch else close
    if stop is not None and (adverse <= stop if up else adverse >= stop):
        return f"stop {stop} reached ({trigger} {adverse})"
    if target is not None and (favourable >= target if up else favourable <= target):
        return f"target {target} reached ({trigger} {favourable})"
    return None


def entry_limit_ok(
    direction: str, limit: Decimal | None, ref: Decimal | None, tolerance_pct: float
) -> tuple[bool, str]:
    """A call with an entry limit is followed only while the reference close has not run
    past it (above for `up`, below for `down`) by more than the tolerance."""
    if limit is None or ref is None:
        return True, ""
    tol = Decimal(str(tolerance_pct)) / 100
    if direction == "up":
        ok = ref <= limit * (1 + tol)
    else:
        ok = ref >= limit * (1 - tol)
    side = "above" if direction == "up" else "below"
    return ok, f"reference close {ref} is {side} the entry limit {limit} (+/-{tolerance_pct}%)"


def sell_pct(qty: Decimal, price_base: Decimal, bucket: Decimal, step: Decimal) -> float | None:
    """`size_pct_of_bucket` that makes the engine sell exactly `qty` units: the engine
    floors bucket x pct / price to `step`, so aim half a step above. None when the
    sale does not fit the (0, 100] the signal accepts."""
    if bucket <= 0 or price_base <= 0 or qty <= 0:
        return None
    pct = float((qty + step / 2) * price_base / bucket * 100)
    return pct if 0 < pct <= 100 else None


@dataclass
class _Call:
    prediction_id: uuid.UUID
    symbol: str
    order_status: str | None = None
    qty: Decimal = ZERO  # bought (filled)
    open_qty: Decimal = ZERO  # still held, after external closes
    opened_at: datetime | None = None
    exited: bool = False  # an approved exit decision exists
    order_id: uuid.UUID | None = None  # the buy order

    @property
    def pending(self) -> bool:
        return self.order_status == "new" and self.qty == 0


# ------------------------------------------------------------------- strategy
@register
class CallFollower(CodeStrategy):
    key = KEY
    name = "Call follower (learning mode): one small paper position per scored call"
    family = "ai"
    markets = ["US", "NSE", "CRYPTO"]
    default_config = DEFAULTS
    subscribes_to = ("prediction.registered",)

    # ------------------------------------------------------------ hooks
    def universe(self, ctx: StrategyContext) -> list[str]:
        cfg = self._cfg_all(ctx)
        mapped = [*cfg["proxy_map"].values(), *cfg["inverse_map"].values()]
        mapped += list(cfg["entity_proxy"].values())
        return list(dict.fromkeys([*(cfg.get("universe") or []), *mapped]))

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        if ctx.session is None:
            return []
        self._lock(ctx)
        exits = self._exits(ctx)
        return exits + self._entries(ctx, self._candidates(ctx), exits)

    def on_event(self, ctx: StrategyContext, event: Event) -> list[SignalSpec]:
        """`prediction.registered` woke us up: follow the calls citing this event and
        run the exit checks (the scheduled tick sweeps whatever this path misses)."""
        if event is None or ctx.session is None:
            return []
        cited = set(
            ctx.session.execute(
                select(PredictionEvidence.prediction_id).where(
                    PredictionEvidence.event_id == event.id
                )
            )
            .scalars()
            .all()
        )
        self._lock(ctx)
        exits = self._exits(ctx)
        if not cited:
            return exits
        return exits + self._entries(ctx, self._candidates(ctx, only_ids=cited), exits)

    # ---------------------------------------------------------- plumbing
    def _cfg_all(self, ctx: StrategyContext) -> dict[str, Any]:
        return {**self.default_config, **(ctx.strategy.config or {})}

    @staticmethod
    def _lock(ctx: StrategyContext) -> None:
        """Serialise overlapping jobs (dispatch and tick) for one strategy + portfolio
        until the transaction ends, so two of them cannot both see 'not followed yet'."""
        digest = hashlib.sha1(f"{KEY}:{ctx.strategy.id}:{ctx.portfolio.id}".encode()).digest()
        lock_key = int.from_bytes(digest[:8], "big", signed=True)
        ctx.session.execute(select(func.pg_advisory_xact_lock(lock_key)))

    @staticmethod
    def _info(ctx: StrategyContext) -> Callable[[str], dict[str, Any] | None]:
        cache: dict[str, dict[str, Any] | None] = ctx.__dict__.setdefault("_cf_info", {})

        def info(symbol: str) -> dict[str, Any] | None:
            if symbol not in cache:
                inst = pf.resolve_symbol(ctx.session, symbol)
                cache[symbol] = (
                    None
                    if inst is None
                    else {
                        "asset_class": inst.asset_class,
                        "constraints": inst.constraints or {},
                        "market": mcal.market_for(inst.symbol, inst.asset_class, inst.exchange),
                        "instrument": inst,
                    }
                )
            return cache[symbol]

        return info

    def _bucket(self, ctx: StrategyContext, cfg: dict[str, Any]) -> Decimal:
        """The bucket the engine will size against: the allocator's effective bucket,
        else `bucket_pct` of equity (the engine's own fallback)."""
        try:
            from sova.risk.allocation import Allocator

            val = Decimal(
                str(Allocator(ctx.session).bucket_notional(ctx.portfolio, ctx.strategy.id, ctx.now))
            )
        except Exception:
            val = ZERO
        if val > 0:
            return val
        try:
            equity = Decimal(pf.valuation(ctx.session, ctx.portfolio, ctx.now).equity)
        except Exception:
            equity = Decimal(ctx.portfolio.initial_capital)
        return equity * Decimal(str(cfg.get("bucket_pct", 10))) / 100

    def _last_bar(self, ctx: StrategyContext, symbol: str):
        bars = ctx.bars(symbol, 1, "1d")
        return bars[-1] if bars else None

    # -------------------------------------------------------- candidates
    def _candidates(
        self, ctx: StrategyContext, only_ids: set[uuid.UUID] | None = None
    ) -> list[tuple[Prediction, str]]:
        """Live directional predictions by the followed agents, registered within the
        entry window, still inside their horizon and without an outcome yet."""
        cfg = self._cfg_all(ctx)
        agents = [a for a in (cfg.get("agents") or []) if not _excluded(a, cfg)]
        if not agents:
            return []
        since = ctx.now - timedelta(hours=float(cfg["max_entry_delay_hours"]))
        stmt = (
            select(Prediction, Agent.key)
            .join(Agent, Agent.id == Prediction.agent_id)
            .where(
                Agent.key.in_(agents),
                Prediction.mode == "live",  # a retrodiction is never followed
                Prediction.direction.in_(list(cfg.get("directions") or [])),
                Prediction.registered_at <= ctx.now,
                Prediction.registered_at >= since,
                Prediction.horizon_end > ctx.now,
            )
            .order_by(Prediction.registered_at, Prediction.id)
        )
        if clock_is_live(ctx.now):  # a sim clock cannot know today's status
            stmt = stmt.where(Prediction.status == "open")
        if only_ids is not None:
            stmt = stmt.where(Prediction.id.in_(only_ids))
        rows = [(p, k) for p, k in ctx.session.execute(stmt).all()]
        if not rows:
            return []
        done = self._with_outcome(ctx, [p.id for p, _ in rows])
        return [(p, k) for p, k in rows if p.id not in done]

    def _with_outcome(self, ctx: StrategyContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """Predictions this strategy already proposed in this portfolio (a decision of
        any status exists) or already recorded as skipped."""
        session = ctx.session
        decided = set(
            session.execute(
                select(Signal.prediction_id)
                .join(Decision, Decision.signal_id == Signal.id)
                .where(
                    Signal.strategy_id == ctx.strategy.id,
                    Signal.action == "buy",
                    Signal.prediction_id.in_(ids),
                    Decision.portfolio_id == ctx.portfolio.id,
                )
            )
            .scalars()
            .all()
        )
        skipped = session.execute(
            select(AuditLog.object_id).where(
                AuditLog.action == SKIP_ACTION,
                AuditLog.object_type == "prediction",
                AuditLog.object_id.in_([str(i) for i in ids]),
                AuditLog.context["strategy_id"].astext == str(ctx.strategy.id),
                AuditLog.context["portfolio_id"].astext == str(ctx.portfolio.id),
            )
        ).scalars()
        return decided | {uuid.UUID(s) for s in skipped}

    def _skip(
        self,
        ctx: StrategyContext,
        pred: Prediction,
        agent_key: str,
        outcome: str,
        reason: str,
        symbol: str | None,
    ) -> None:
        audit.record(
            ctx.session,
            actor_kind="system",
            actor_id=ACTOR,
            action=SKIP_ACTION,
            object_type="prediction",
            object_id=str(pred.id),
            after={
                "outcome": outcome,
                "reason": reason[:500],
                "agent": agent_key,
                "symbol": symbol,
                "direction": pred.direction,
                "confidence": float(pred.confidence),
                "at": ctx.now.isoformat(),
            },
            context={
                "strategy": ctx.strategy.key,
                "strategy_id": str(ctx.strategy.id),
                "portfolio_id": str(ctx.portfolio.id),
            },
        )

    def _names(self, ctx: StrategyContext, pred: Prediction) -> tuple[str | None, str | None]:
        symbol = entity = None
        if pred.instrument_id is not None:
            inst = ctx.session.get(Instrument, pred.instrument_id)
            symbol = inst.symbol if inst is not None else None
        if pred.entity_id is not None:
            ent = ctx.session.get(Entity, pred.entity_id)
            entity = ent.name if ent is not None else None
        return symbol, entity

    @staticmethod
    def _evidence_flagged(ctx: StrategyContext, pred: Prediction) -> bool:
        events = (
            ctx.session.execute(
                select(Event)
                .join(PredictionEvidence, PredictionEvidence.event_id == Event.id)
                .where(PredictionEvidence.prediction_id == pred.id)
            )
            .scalars()
            .all()
        )
        return any(
            any(bool((ev.attrs or {}).get(flag)) for flag in REVIEW_FLAGS)
            or "needs_human_review" in (ev.tags or [])
            for ev in events
        )

    # ------------------------------------------------------------ entries
    def _entries(
        self,
        ctx: StrategyContext,
        candidates: list[tuple[Prediction, str]],
        exits: list[SignalSpec],
    ) -> list[SignalSpec]:
        if not candidates:
            return []
        cfg = self._cfg_all(ctx)
        info = self._info(ctx)
        calls = [c for cs in self._calls_by_symbol(ctx).values() for c in cs if _is_open(c)]
        leaving = {s.prediction_id for s in exits if s.prediction_id is not None}
        staying = [c for c in calls if c.prediction_id not in leaving]
        per_symbol = Counter(c.symbol for c in staying)
        open_count = sum(per_symbol.values())
        dedupe = bool(cfg.get("one_per_agent_instrument_direction", True))
        open_keys: set[tuple] = set()
        if dedupe:
            for c in staying:
                prior = ctx.session.get(Prediction, c.prediction_id)
                if prior is not None:
                    open_keys.add(_call_key(prior))
        bucket = self._bucket(ctx, cfg)
        notional = Decimal(str(cfg["notional_per_call"]))
        floor = cfg.get("min_confidence")
        cap_symbol = (
            1 if cfg.get("on_existing_position") == "skip" else int(cfg["max_positions_per_symbol"])
        )
        out: list[SignalSpec] = []
        for pred, agent_key in candidates:
            symbol, entity = self._names(ctx, pred)
            conf = float(pred.confidence)

            def skip(outcome: str, reason: str, _p=pred, _a=agent_key, _s=symbol) -> None:
                self._skip(ctx, _p, _a, outcome, reason, _s)

            if floor is not None and conf < float(floor):
                skip("below_confidence_floor", f"confidence {conf:.2f} < {float(floor):.2f}")
                continue
            if self._evidence_flagged(ctx, pred):
                skip("evidence_flagged", "an evidence event is flagged for human review")
                continue
            expr = resolve_expression(symbol, entity, pred.direction, cfg, info)
            if expr.target is None:
                skip("not_expressible", expr.reason)
                continue
            target = info(expr.target)
            market = target["market"]
            last = self._last_bar(ctx, expr.target)
            if last is None:
                skip("not_expressible", f"no daily bar for {expr.target}; cannot price it")
                continue
            open_now = ctx.is_open(market)
            if expr.leverage > 1 and not open_now:
                skip(
                    "not_expressible",
                    f"{expr.target} is leveraged x{expr.leverage:g} (one-session hold): it can "
                    f"only be opened while {market} is open",
                )
                continue
            limit = first_attr(pred.attrs, cfg.get("entry_limit_attr_keys"))
            if limit is not None and symbol:
                ref_bar = self._last_bar(ctx, symbol)
                ok, why = entry_limit_ok(
                    pred.direction,
                    limit,
                    Decimal(str(ref_bar.close)) if ref_bar is not None else None,
                    float(cfg["entry_limit_tolerance_pct"]),
                )
                if not ok:
                    skip("entry_limit", why)
                    continue
            earliest = ctx.now if open_now else _next_open(market, ctx.now)
            if pred.horizon_end < earliest + timedelta(hours=float(cfg["min_hold_hours"])):
                skip(
                    "horizon_too_short",
                    f"horizon ends {pred.horizon_end.isoformat(timespec='minutes')}, earliest "
                    f"{market} fill {earliest.isoformat(timespec='minutes')}",
                )
                continue
            if dedupe and _call_key(pred) in open_keys:
                skip(
                    "duplicate_call",
                    f"{agent_key} already has an open {pred.direction} call on "
                    f"{symbol or entity} in this book",
                )
                continue
            if per_symbol[expr.target] >= cap_symbol:
                skip(
                    "symbol_cap",
                    f"{per_symbol[expr.target]} open call(s) on {expr.target} "
                    f"(on_existing_position={cfg.get('on_existing_position')}, cap {cap_symbol})",
                )
                continue
            if open_count >= int(cfg["max_concurrent_positions"]):
                skip("capacity", f"max_concurrent_positions {cfg['max_concurrent_positions']}")
                continue
            scale = expr.leverage if cfg.get("scale_leveraged_notional", True) else 1.0
            size = notional / Decimal(str(scale))
            pct = float(size / bucket * 100) if bucket > 0 else 100.0
            pct = min(max(pct, 0.0001), 100.0)
            stop = first_attr(pred.attrs, cfg.get("stop_attr_keys"))
            tgt = first_attr(pred.attrs, cfg.get("target_attr_keys"))
            levels = "".join(
                f"; {name} {val} on {symbol}"
                for name, val in (("entry limit", limit), ("stop", stop), ("target", tgt))
                if val is not None
            )
            out.append(
                SignalSpec(
                    symbol=expr.target,
                    action="buy",
                    strength=round(min(max(conf, 0.0), 1.0), 2),
                    horizon=horizon_label(ctx.now, pred.horizon_end),
                    rationale=(
                        f"follow {agent_key} call {pred.id.hex[:8]}: {expr.reason}; confidence "
                        f"{conf:.2f}; {size:.0f} {ctx.portfolio.base_currency} notional; horizon "
                        f"ends {pred.horizon_end.isoformat(timespec='minutes')}{levels}"
                    ),
                    prediction_id=pred.id,
                    size_pct_of_bucket=pct,
                    stop_price=stop if expr.via == "direct" else None,
                    target_price=tgt if expr.via == "direct" else None,
                    expires_at=pred.horizon_end,
                )
            )
            per_symbol[expr.target] += 1
            open_count += 1
            open_keys.add(_call_key(pred))
        return out

    # -------------------------------------------------------------- exits
    def _calls_by_symbol(self, ctx: StrategyContext) -> dict[str, list[_Call]]:
        """Followed calls on every symbol this strategy holds or has a pending order in,
        with what each one bought and how much of it is still held."""
        cached = ctx.__dict__.get("_cf_calls")
        if cached is not None:
            return cached
        session, sid, pid = ctx.session, ctx.strategy.id, ctx.portfolio.id
        actual = pf.positions_by_symbol(session, ctx.portfolio, sid)
        pending = pf.pending_orders_by_symbol(session, ctx.portfolio, sid)
        symbols = sorted(set(actual) | set(pending))
        out: dict[str, list[_Call]] = {s: [] for s in symbols}
        if not symbols:
            ctx.__dict__["_cf_calls"] = out
            return out
        rows = session.execute(
            select(Signal.prediction_id, Signal.action, Instrument.symbol, Order.id, Order.status)
            .join(Decision, Decision.signal_id == Signal.id)
            .join(Instrument, Instrument.id == Signal.instrument_id)
            .outerjoin(Order, Order.decision_id == Decision.id)
            .where(
                Signal.strategy_id == sid,
                Signal.prediction_id.is_not(None),
                Decision.portfolio_id == pid,
                Decision.status.in_(ACTED),
                Instrument.symbol.in_(symbols),
            )
            .order_by(Decision.created_at, Decision.id)
        ).all()
        order_ids = [oid for _, action, _, oid, _ in rows if action == "buy" and oid is not None]
        fills: dict[uuid.UUID, tuple[Decimal, datetime | None]] = {}
        if order_ids:
            for oid, qty, first in session.execute(
                select(Fill.order_id, func.sum(Fill.quantity), func.min(Fill.filled_at))
                .where(Fill.order_id.in_(order_ids))
                .group_by(Fill.order_id)
            ).all():
                fills[oid] = (Decimal(qty), first)
        by_pred: dict[tuple[str, uuid.UUID], _Call] = {}
        for pred_id, action, symbol, oid, status in rows:
            call = by_pred.setdefault((symbol, pred_id), _Call(pred_id, symbol))
            if action == "buy":
                call.order_status, call.order_id = status, oid
                call.qty, call.opened_at = fills.get(oid, (ZERO, None))
            elif action in ("sell", "close") and status not in DEAD_ORDER_STATUSES:
                call.exited = True
        for (symbol, _), call in by_pred.items():
            out[symbol].append(call)
        for symbol, calls in out.items():
            # FIFO lots: whatever an outside close (engine flatten) sold came off the
            # oldest calls, so what is still held belongs to the newest ones.
            left = actual.get(symbol, ZERO)
            filled = [c for c in calls if c.qty > 0 and not c.exited]
            for call in sorted(filled, key=lambda c: c.opened_at, reverse=True):
                call.open_qty = min(call.qty, left)
                left -= call.open_qty
            calls.sort(key=lambda c: (c.opened_at is None, c.opened_at))
        ctx.__dict__["_cf_calls"] = out
        return out

    def _exit_reason(
        self, ctx: StrategyContext, cfg: dict[str, Any], call: _Call, live: bool
    ) -> tuple[str | None, Prediction | None]:
        pred = ctx.session.get(Prediction, call.prediction_id)
        if pred is None:
            return "linking prediction not found", None
        if ctx.now >= pred.horizon_end:
            return f"horizon_end {pred.horizon_end.isoformat(timespec='minutes')} reached", pred
        if live and pred.status in ("invalidated", "withdrawn"):
            return f"prediction {pred.status}", pred
        info = self._info(ctx)
        market = (info(call.symbol) or {}).get("market") or "US"
        if call.opened_at is not None:
            if market == "CRYPTO":  # 24/7: calendar days
                held = (ctx.now.date() - call.opened_at.date()).days
            else:
                held = intraday.sessions_held(market, call.opened_at, ctx.now)
            if held >= int(cfg["max_holding_sessions"]):
                return f"max_holding_sessions {cfg['max_holding_sessions']} reached ({held})", pred
        stop = first_attr(pred.attrs, cfg.get("stop_attr_keys"))
        tgt = first_attr(pred.attrs, cfg.get("target_attr_keys"))
        symbol, _ = self._names(ctx, pred)
        if (stop is None and tgt is None) or not symbol or call.opened_at is None:
            return None, pred
        bar = self._last_bar(ctx, symbol)
        ref = info(symbol)
        if bar is None or ref is None:
            return None, pred
        if mcal.bar_close_time(ref["market"], bar.ts) <= call.opened_at:
            return None, pred  # the bar closed before the position existed
        why = level_reason(
            pred.direction,
            stop,
            tgt,
            Decimal(str(bar.high)),
            Decimal(str(bar.low)),
            Decimal(str(bar.close)),
            str(cfg.get("stop_trigger", "close")),
        )
        return (f"{symbol} {why}" if why else None), pred

    def _recently_refused_exits(
        self, ctx: StrategyContext, cfg: dict[str, Any]
    ) -> tuple[set[uuid.UUID], set[str]]:
        """Calls (and swept symbols) whose exit was REJECTED within `exit_retry_hours`:
        the risk engine said no (stale bar, paused strategy ...) and asking again every
        dispatch would only add a rejected decision each time. The refusal itself is on
        the decision row and in `follow_report()["overdue"]`."""
        since = ctx.now - timedelta(hours=float(cfg.get("exit_retry_hours", 20)))
        rows = ctx.session.execute(
            select(Signal.prediction_id, Instrument.symbol)
            .join(Decision, Decision.signal_id == Signal.id)
            .join(Instrument, Instrument.id == Signal.instrument_id)
            .where(
                Signal.strategy_id == ctx.strategy.id,
                Signal.action.in_(("sell", "close")),
                Decision.portfolio_id == ctx.portfolio.id,
                Decision.status == "rejected",
                Decision.resolved_at > since,
                Decision.resolved_at <= ctx.now,
            )
        ).all()
        return (
            {pid for pid, _ in rows if pid is not None},
            {sym for pid, sym in rows if pid is None},
        )

    def _cancel_dead_buys(
        self, ctx: StrategyContext, symbol: str, waiting: list[_Call], live: bool
    ) -> None:
        """A buy still waiting for its fill slot whose call has ended (horizon passed,
        or - wall clock only - withdrawn / invalidated) is cancelled through the engine's
        pending-buy cancel, so it cannot fill after the fact and be sold a tick later."""
        dead: dict[uuid.UUID, tuple[_Call, str]] = {}
        for call in waiting:
            pred = ctx.session.get(Prediction, call.prediction_id)
            if pred is None:
                why = "linking prediction not found"
            elif ctx.now >= pred.horizon_end:
                why = f"horizon_end {pred.horizon_end.isoformat(timespec='minutes')} passed"
            elif live and pred.status in ("invalidated", "withdrawn"):
                why = f"prediction {pred.status}"
            else:
                continue
            if call.order_id is not None:
                dead[call.order_id] = (call, why)
        if not dead:
            return
        from sova.execution.engine import ExecutionEngine

        engine = ExecutionEngine(
            ctx.session,
            broker=None,  # nothing is submitted; orders of any broker are in scope
            risk_engine=None,
            use_allocator=False,
            portfolio=ctx.portfolio,
            now_fn=lambda: ctx.now,
            write_snapshot=False,
        )
        reasons = "; ".join(sorted({why for _, why in dead.values()}))
        done = engine._cancel_pending_buys(
            ctx.strategy,
            [symbol],
            ctx.now,
            f"call ended before the fill: {reasons}",
            order_ids=set(dead),
            phase="call_follower",
        )
        for oid in done:
            dead[oid][0].order_status = "cancelled"

    def _exits(self, ctx: StrategyContext) -> list[SignalSpec]:
        cfg = self._cfg_all(ctx)
        info = self._info(ctx)
        live = clock_is_live(ctx.now)
        by_symbol = self._calls_by_symbol(ctx)
        if not by_symbol:
            return []
        actual = pf.positions_by_symbol(ctx.session, ctx.portfolio, ctx.strategy.id)
        committed = pf.committed_positions_by_symbol(ctx.session, ctx.portfolio, ctx.strategy.id)
        step = Decimal("0.0001") if cfg.get("fractional_units") else Decimal(1)
        bucket: Decimal | None = None
        refused_calls, refused_sweeps = self._recently_refused_exits(ctx, cfg)
        out: list[SignalSpec] = []
        for symbol in sorted(by_symbol):
            calls = by_symbol[symbol]
            held = [c for c in calls if c.open_qty > 0]
            waiting = [c for c in calls if c.pending and not c.exited]
            if waiting:
                self._cancel_dead_buys(ctx, symbol, waiting, live)
                waiting = [c for c in waiting if c.pending]
            if not held and not waiting:
                # Nothing tracks what is left (a broker-rejected exit, rounding dust):
                # sweep it. `committed` already nets a sell that is still pending.
                if (
                    actual.get(symbol, ZERO) > 0
                    and committed.get(symbol, ZERO) > 0
                    and symbol not in refused_sweeps
                ):
                    out.append(
                        SignalSpec(
                            symbol=symbol,
                            action="close",
                            strength=1.0,
                            horizon="days",
                            rationale=f"exit {symbol}: no open call tracks this position (sweep)",
                        )
                    )
                continue
            due = []
            for call in held:
                if call.prediction_id in refused_calls:
                    continue  # its exit was refused this session; one decision is enough
                reason, pred = self._exit_reason(ctx, cfg, call, live)
                if reason:
                    due.append((call, reason, pred))
            staying = len(held) - len(due) + len(waiting)
            for i, (call, reason, pred) in enumerate(due):
                spec = SignalSpec(
                    symbol=symbol,
                    action="close",
                    strength=1.0,
                    horizon="days",
                    rationale=f"exit {symbol} (call {call.prediction_id.hex[:8]}): {reason}",
                    prediction_id=call.prediction_id if pred is not None else None,
                )
                if staying or i < len(due) - 1:  # other calls keep their share
                    inst = (info(symbol) or {}).get("instrument")
                    bar = self._last_bar(ctx, symbol)
                    if bucket is None:
                        bucket = self._bucket(ctx, cfg)
                    try:
                        price = (
                            pf.sizing_price_base(
                                ctx.session,
                                ctx.portfolio,
                                inst,
                                ctx.now,
                                price_fn=lambda s, _b=bar: Decimal(str(_b.close)),
                            )
                            if inst is not None and bar is not None
                            else None
                        )
                    except Exception:  # no FX bar: the engine would fail closed too
                        price = None
                    pct = sell_pct(call.open_qty, price, bucket, step) if price else None
                    if pct is None:
                        continue  # cannot size a partial sale now; retried next tick
                    spec.action, spec.size_pct_of_bucket = "sell", pct
                out.append(spec)
        return out


def _excluded(agent_key: str, cfg: dict[str, Any]) -> bool:
    return any(fnmatch.fnmatchcase(agent_key, pat) for pat in (cfg.get("exclude_agents") or []))


def _call_key(pred: Prediction) -> tuple:
    """Who called what, which way: the unit `duplicate_call` de-duplicates on."""
    return (pred.agent_id, pred.instrument_id or pred.entity_id, pred.direction)


def _is_open(call: _Call) -> bool:
    return not call.exited and (call.open_qty > 0 or call.pending)


def _next_open(market: str, now: datetime) -> datetime:
    try:
        return mcal.next_open(market, now)
    except Exception:  # calendar gap: do not let it block the call
        return now


# --------------------------------------------------------------------- reporting
@dataclass
class _Lot:
    prediction_id: uuid.UUID | None
    qty: Decimal
    price: Decimal


@dataclass
class CallPnl:
    """One followed call, from its fills (instrument currency until `to_base`)."""

    prediction_id: uuid.UUID | None
    symbol: str = ""
    currency: str = ""
    bought: Decimal = ZERO
    cost: Decimal = ZERO
    sold: Decimal = ZERO
    realized: Decimal = ZERO  # gross: (sell price - buy price) x quantity
    fees: Decimal = ZERO
    open_qty: Decimal = ZERO
    open_cost: Decimal = ZERO
    unrealized: Decimal | None = ZERO
    notes: list[str] = field(default_factory=list)
    fill_px: Decimal | None = None  # average simulator fill, instrument currency
    rate: Decimal | None = None  # instrument currency -> base
    instrument: Any = None

    @property
    def closed(self) -> bool:
        return self.bought > 0 and self.open_qty == 0


def attribute_fills(fills: Iterable[dict[str, Any]]) -> dict[uuid.UUID | None, CallPnl]:
    """Per-call P&L for ONE instrument from its fills in time order. Each fill is
    {"side", "qty", "price", "fee", "prediction_id"}. A buy opens a lot for its call; a
    sell tagged with a call closes that call's lots first, then the oldest (FIFO); an
    untagged sell (engine flatten, sweep) is FIFO. Fees stay with the call they hit."""
    lots: list[_Lot] = []
    out: dict[uuid.UUID | None, CallPnl] = {}
    for f in fills:
        qty, price, fee = Decimal(f["qty"]), Decimal(f["price"]), Decimal(f["fee"])
        pid = f.get("prediction_id")
        if f["side"] == "buy":
            call = out.setdefault(pid, CallPnl(pid))
            call.bought += qty
            call.cost += qty * price
            call.fees += fee
            lots.append(_Lot(pid, qty, price))
            continue
        order = [x for x in lots if x.prediction_id == pid] if pid is not None else []
        order += [x for x in lots if x not in order]
        left = qty
        for lot in order:
            if left <= 0:
                break
            take = min(lot.qty, left)
            if take <= 0:
                continue
            call = out.setdefault(lot.prediction_id, CallPnl(lot.prediction_id))
            call.sold += take
            call.realized += take * (price - lot.price)
            call.fees += fee * take / qty
            lot.qty -= take
            left -= take
    for lot in lots:
        if lot.qty > 0:
            call = out[lot.prediction_id]
            call.open_qty += lot.qty
            call.open_cost += lot.qty * lot.price
    return out


def reference_entry(
    session,
    instrument: Instrument | None,
    registered_at: datetime,
    now: datetime | None = None,
    bars: Sequence[Any] | None = None,
) -> tuple[Decimal, datetime, str] | None:
    """The entry a call could actually have got: the first stored daily bar of the traded
    instrument whose session OPENED after the prediction was registered — its open, or
    its close when the bar has no open. Returns (price, bar ts, "open" | "close") in the
    instrument's currency, or None while no such bar is stored. The simulator instead
    filled a deferred order at the last stored close until 2026-11-22 (now the next open), so
    the move the news had already caused is credited to the call; the report shows both.

    `bars` is the instrument's stored daily bars in `ts` order, when the caller has
    already read them (`follow_report` reads every instrument's in one query instead of
    one query per call); the same twelve bars are then looked at as the query would."""
    from sova.models import Bar

    if instrument is None:
        return None
    market = mcal.market_for(instrument.symbol, instrument.asset_class, instrument.exchange)
    floor = registered_at - timedelta(days=2)
    if bars is not None:
        candidates = [b for b in bars if b.ts > floor and (now is None or b.ts <= now)][:12]
    else:
        stmt = (
            select(Bar)
            .where(Bar.instrument_id == instrument.id, Bar.timeframe == "1d", Bar.ts > floor)
            .order_by(Bar.ts)
            .limit(12)
        )
        if now is not None:
            stmt = stmt.where(Bar.ts <= now)
        candidates = list(session.execute(stmt).scalars())
    for bar in candidates:
        opened = bar.ts
        if market != "CRYPTO":
            try:
                day = bar.ts.astimezone(intraday.market_tz(market)).date()
                win = intraday.session_for_day(market, day)
            except Exception:
                win = None
            if win is None:
                continue
            opened = win.open
        if opened <= registered_at:
            continue
        if bar.open is not None and Decimal(bar.open) > 0:
            return Decimal(bar.open), bar.ts, "open"
        return Decimal(bar.close), bar.ts, "close"
    return None


def _latest_daily_closes(session, instrument_ids: list, now: datetime) -> dict[Any, Decimal]:
    """instrument id -> close of its latest daily bar stamped at or before `now`
    (`portfolio.latest_close`, for many instruments at once)."""
    from sova.models import Bar

    if not instrument_ids:
        return {}
    rows = session.execute(
        select(Bar.instrument_id, Bar.close)
        .where(Bar.instrument_id.in_(instrument_ids), Bar.timeframe == "1d", Bar.ts <= now)
        .distinct(Bar.instrument_id)
        .order_by(Bar.instrument_id, Bar.ts.desc())
    )
    return {iid: Decimal(close) for iid, close in rows}


def _earliest_calls(pnl: dict, preds: dict) -> dict[Any, datetime]:
    """instrument id -> the earliest registration among the calls that bought it."""
    out: dict[Any, datetime] = {}
    for pred_id, call in pnl.items():
        inst = getattr(call, "instrument", None)
        if pred_id not in preds or inst is None or call.bought <= 0:
            continue
        at = preds[pred_id][0].registered_at
        out[inst.id] = min(out.get(inst.id, at), at)
    return out


def _daily_bars_since(session, earliest: dict[Any, datetime], now: datetime) -> dict[Any, list]:
    """instrument id -> its daily bars from two days before its earliest call up to
    `now`, in `ts` order: everything `reference_entry` can look at for those calls."""
    from sova.models import Bar

    if not earliest:
        return {}
    floor = min(earliest.values()) - timedelta(days=2)
    out: dict[Any, list] = {iid: [] for iid in earliest}
    for bar in session.execute(
        select(Bar)
        .where(
            Bar.instrument_id.in_(list(earliest)),
            Bar.timeframe == "1d",
            Bar.ts > floor,
            Bar.ts <= now,
        )
        .order_by(Bar.instrument_id, Bar.ts)
    ).scalars():
        out[bar.instrument_id].append(bar)
    return out


def overdue_positions(session, portfolio: Portfolio | None = None, now: datetime | None = None):
    """Positions of the follower still open after their call's horizon, with what
    happened to the exit (for `sova worker status` and the report)."""
    return follow_report(session, portfolio, now=now)["overdue"]


def overdue_for(session, portfolio: Portfolio, now: datetime | None = None):
    """`overdue_positions` of a portfolio the caller already holds; creates nothing."""
    return report_for(session, portfolio, now=now)["overdue"]


def overdue_readonly(session, now: datetime | None = None) -> list[dict[str, Any]] | None:
    """`overdue_positions` for `sova doctor`, which must not write: None when the
    strategy row or the default paper portfolio does not exist yet (`follow_report`
    would create the portfolio), else the overdue rows, most overdue first."""
    if session.execute(select(Strategy.id).where(Strategy.key == KEY)).first() is None:
        return None
    portfolio = session.execute(
        select(Portfolio)
        .where(
            Portfolio.name == pf.DEFAULT_PORTFOLIO_NAME,
            Portfolio.is_active.is_(True),
            Portfolio.mode == "paper",
        )
        .order_by(Portfolio.created_at)
        .limit(1)
    ).scalar_one_or_none()
    if portfolio is None:
        return None
    return report_for(session, portfolio, strategy_key=KEY, now=now)["overdue"]


def render_overdue(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return []
    out = ["CALL FOLLOWER: POSITIONS PAST THEIR HORIZON (exit not done)"]
    for r in rows:
        out.append(
            f"  WARN {r['symbol']} qty={r['quantity']:f} call {r['prediction_id'][:8]} "
            f"({r['agent']}): horizon ended {r['horizon_end'][:16]} ({r['hours_past']} h ago); "
            f"exit {r['exit']}" + (f" ({r['refusals']} refusal(s))" if r["refusals"] else "")
        )
    return out


def _blank_agent(agent: str) -> dict[str, Any]:
    return {
        "agent": agent,
        "calls": 0,
        "followed": 0,
        "not_expressible": 0,
        "skipped": 0,
        "rejected": 0,
        "unhandled": 0,
        "open": 0,
        "closed": 0,
        "wins": 0,
        "invested": ZERO,
        "realized": ZERO,
        "unrealized": ZERO,
        "fees": ZERO,
        "net": ZERO,
        "net_ref": ZERO,  # net with every entry re-priced at the call-time reference
        "entry_credit": ZERO,  # net - net_ref: what the pre-call fill price added
        "no_reference": 0,  # followed calls with no bar after the call yet
        "skip_reasons": Counter(),
        "rejected_checks": Counter(),
    }


def follow_report(
    session,
    portfolio: Portfolio | None = None,
    strategy_key: str = KEY,
    since: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Per source agent: calls followed / not expressible / otherwise skipped / rejected
    by risk, and the realised plus open P&L of the followed positions in the portfolio's
    base currency, net of the fees on the fills. Read-only. `since` filters on the
    prediction's `registered_at`. `calls` in the result has one row per call."""
    return report_for(
        session, portfolio or pf.ensure_default_portfolio(session), strategy_key, since, now
    )


def report_for(
    session,
    portfolio: Portfolio,
    strategy_key: str = KEY,
    since: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """`follow_report` for a portfolio the caller already holds. It creates nothing: a
    read path that has a principal (the Desk's attention list, a chat tool) calls this,
    so it can never reach the get-or-create of the default portfolio."""
    from datetime import UTC

    now = now or datetime.now(UTC)
    base = portfolio.base_currency
    row = session.execute(select(Strategy).where(Strategy.key == strategy_key)).scalar_one_or_none()
    report: dict[str, Any] = {
        "strategy": strategy_key,
        "status": row.status if row is not None else "missing",
        "portfolio": portfolio.name,
        "base_currency": base,
        "since": since.isoformat() if since else None,
        "as_of": now.isoformat(),
        "agents": [],
        "totals": _blank_agent("TOTAL"),
        "calls": [],
        "unattributed": {"realized": ZERO, "unrealized": ZERO, "fees": ZERO},
        "overdue": [],
        "notes": [],
    }
    if row is None:
        report["notes"].append(f"no strategies row for {strategy_key!r} (run `sova calls init`)")
        return _finish(report)
    sid, pid = row.id, portfolio.id
    outcomes: dict[uuid.UUID, dict[str, Any]] = {}

    # 1. proposals: one buy signal per call; any approved decision = followed
    for pred_id, status, checks, sym in session.execute(
        select(Signal.prediction_id, Decision.status, Decision.risk_checks, Instrument.symbol)
        .join(Decision, Decision.signal_id == Signal.id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            Signal.strategy_id == sid,
            Signal.action == "buy",
            Signal.prediction_id.is_not(None),
            Decision.portfolio_id == pid,
        )
        .order_by(Decision.created_at)
    ).all():
        cur = outcomes.setdefault(pred_id, {"outcome": "rejected", "target": sym, "detail": []})
        if status in ACTED:
            cur["outcome"], cur["detail"] = "followed", []
        elif cur["outcome"] != "followed":
            cur["detail"] = [c["check"] for c in (checks or []) if not c.get("passed")]

    # 2. skips recorded by the strategy
    for obj_id, after in session.execute(
        select(AuditLog.object_id, AuditLog.after).where(
            AuditLog.action == SKIP_ACTION,
            AuditLog.object_type == "prediction",
            AuditLog.context["strategy_id"].astext == str(sid),
            AuditLog.context["portfolio_id"].astext == str(pid),
        )
    ).all():
        after = after or {}
        outcomes.setdefault(
            uuid.UUID(obj_id),
            {
                "outcome": after.get("outcome") or "skipped",
                "target": None,
                "detail": [after.get("reason") or ""],
            },
        )

    # 3. per-call P&L from this strategy's fills, instrument by instrument
    fills_by_inst: dict[uuid.UUID, list[dict[str, Any]]] = {}
    instruments: dict[uuid.UUID, Instrument] = {}
    for fill, order, inst, pred_id in session.execute(
        select(Fill, Order, Instrument, Signal.prediction_id)
        .join(Order, Order.id == Fill.order_id)
        .join(Instrument, Instrument.id == Order.instrument_id)
        .join(Decision, Decision.id == Order.decision_id)
        .outerjoin(Signal, Signal.id == Decision.signal_id)
        .where(Order.strategy_id == sid, Order.portfolio_id == pid)
        .order_by(Fill.filled_at, Fill.id)
    ).all():
        instruments[inst.id] = inst
        fills_by_inst.setdefault(inst.id, []).append(
            {
                "side": order.side,
                "qty": fill.quantity,
                "price": fill.price,
                "fee": fill.fee,
                "prediction_id": pred_id,
            }
        )
    fx = FxCache(session, base, now)
    pnl: dict[uuid.UUID, CallPnl] = {}
    # The latest daily close of every traded instrument in one query (`pf.latest_close`
    # per instrument was one query each).
    marks = _latest_daily_closes(session, list(fills_by_inst), now)
    for inst_id, fills in fills_by_inst.items():
        inst = instruments[inst_id]
        rate, rate_note = fx.rate(inst.currency)
        mark = marks.get(inst_id)
        for pred_id, call in attribute_fills(fills).items():
            call.symbol, call.currency = inst.symbol, inst.currency
            if call.open_qty > 0:
                if mark is None:
                    call.unrealized = None
                    call.notes.append(f"no mark for {inst.symbol}")
                else:
                    call.unrealized = call.open_qty * Decimal(mark) - call.open_cost
            call.fill_px = call.cost / call.bought if call.bought > 0 else None
            call.rate, call.instrument = rate, inst
            if rate is None:
                report["notes"].append(f"{inst.symbol}: no {inst.currency} FX rate ({rate_note})")
                continue
            for name in ("cost", "realized", "fees", "open_cost", "unrealized"):
                val = getattr(call, name)
                if val is not None:
                    setattr(call, name, val * rate)
            if pred_id is None:
                un = report["unattributed"]
                un["realized"] += call.realized
                un["unrealized"] += call.unrealized or ZERO
                un["fees"] += call.fees
            else:
                pnl[pred_id] = call

    # 4. roll up by the agent that made the call
    preds: dict[uuid.UUID, tuple[Prediction, str]] = {}
    if outcomes:
        for pred, agent_key in session.execute(
            select(Prediction, Agent.key)
            .outerjoin(Agent, Agent.id == Prediction.agent_id)
            .where(Prediction.id.in_(list(outcomes)))
        ).all():
            preds[pred.id] = (pred, agent_key or "unknown")
    agents: dict[str, dict[str, Any]] = {}
    past_horizon: dict[uuid.UUID, dict[str, Any]] = {}
    first_seen: datetime | None = None
    # Daily bars for the reference entries, read once (one query per followed call
    # before: 74 of the report's 114 queries on 2026-12-20).
    ref_bars = _daily_bars_since(session, _earliest_calls(pnl, preds), now)
    for pred_id, cur in outcomes.items():
        if pred_id not in preds:
            continue
        pred, agent_key = preds[pred_id]
        first_seen = min(first_seen or pred.registered_at, pred.registered_at)
        if since is not None and pred.registered_at < since:
            continue
        a = agents.setdefault(agent_key, _blank_agent(agent_key))
        outcome = cur["outcome"]
        a["calls"] += 1
        call = pnl.get(pred_id)
        entry: dict[str, Any] = {
            "prediction_id": str(pred_id),
            "agent": agent_key,
            "direction": pred.direction,
            "confidence": float(pred.confidence),
            "registered_at": pred.registered_at.isoformat(),
            "horizon_end": pred.horizon_end.isoformat(),
            "outcome": outcome,
            "target": cur["target"],
            "detail": cur["detail"],
        }
        if outcome == "followed":
            a["followed"] += 1
            if call is not None and call.bought > 0:
                net = call.realized + (call.unrealized or ZERO) - call.fees
                a["open" if not call.closed else "closed"] += 1
                a["wins"] += 1 if call.closed and net > 0 else 0
                a["invested"] += call.cost
                a["realized"] += call.realized
                a["unrealized"] += call.unrealized or ZERO
                a["fees"] += call.fees
                a["net"] += net
                # Before 2026-11-22 the simulator filled at the last stored close (pre-call):
                # re-price the entry at what the call could have got (see reference_entry).
                ref = reference_entry(
                    session,
                    call.instrument,
                    pred.registered_at,
                    now,
                    bars=ref_bars.get(call.instrument.id) if call.instrument else None,
                )
                net_ref = credit = gap_pct = None
                if ref is not None and call.fill_px:
                    credit = call.bought * (ref[0] - call.fill_px) * call.rate
                    net_ref = net - credit
                    gap_pct = (ref[0] / call.fill_px - 1) * 100
                    a["net_ref"] += net_ref
                    a["entry_credit"] += credit
                else:
                    a["net_ref"] += net
                    a["no_reference"] += 1
                entry.update(
                    state="closed" if call.closed else "open",
                    invested=call.cost,
                    realized=call.realized,
                    unrealized=call.unrealized,
                    fees=call.fees,
                    net=net,
                    return_pct=(net / call.cost * 100) if call.cost > 0 else None,
                    fill_entry=call.fill_px,
                    ref_entry=ref[0] if ref else None,
                    ref_basis=f"{ref[2]} of {ref[1].date().isoformat()}" if ref else None,
                    entry_gap_pct=gap_pct,
                    entry_credit=credit,
                    net_ref=net_ref,
                )
                if not call.closed and pred.horizon_end < now:
                    past_horizon[pred_id] = {
                        "prediction_id": str(pred_id),
                        "agent": agent_key,
                        "symbol": call.symbol,
                        "quantity": call.open_qty,
                        "horizon_end": pred.horizon_end.isoformat(),
                        "hours_past": round((now - pred.horizon_end).total_seconds() / 3600, 1),
                        "exit": "no exit decision yet",
                        "failed_checks": [],
                        "refusals": 0,
                    }
            else:
                entry["state"] = "not filled"
        elif outcome == "rejected":
            a["rejected"] += 1
            a["rejected_checks"].update(cur["detail"])
        elif outcome == "not_expressible":
            a["not_expressible"] += 1
        else:
            a["skipped"] += 1
            a["skip_reasons"][outcome] += 1
        report["calls"].append(entry)

    # 4b. positions still open after their horizon: what happened to the exit
    if past_horizon:
        for pred_id, status, checks, resolved, order_status in session.execute(
            select(
                Signal.prediction_id,
                Decision.status,
                Decision.risk_checks,
                Decision.resolved_at,
                Order.status,
            )
            .join(Decision, Decision.signal_id == Signal.id)
            .outerjoin(Order, Order.decision_id == Decision.id)
            .where(
                Signal.strategy_id == sid,
                Signal.action.in_(("sell", "close")),
                Signal.prediction_id.in_(list(past_horizon)),
                Decision.portfolio_id == pid,
            )
            .order_by(Decision.resolved_at)
        ).all():
            item = past_horizon[pred_id]
            when = resolved.isoformat(timespec="minutes") if resolved else "?"
            if status == "rejected":
                item["refusals"] += 1
                item["failed_checks"] = [c["check"] for c in (checks or []) if not c.get("passed")]
                item["exit"] = f"refused {when} by {', '.join(item['failed_checks']) or '?'}"
            elif order_status == "new":
                item["exit"], item["failed_checks"] = (
                    f"approved {when}, waiting for a fill slot",
                    [],
                )
            else:
                item["exit"] = f"approved {when}, order {order_status or 'missing'}"
                item["failed_checks"] = []
        report["overdue"] = sorted(past_horizon.values(), key=lambda r: -r["hours_past"])

    # 5. calls the follower never saw (worker down, strategy not in paper, entry window)
    cfg = {**DEFAULTS, **(row.config or {})}
    window_start = since or first_seen
    if window_start is not None:
        followed_agents = [a for a in (cfg.get("agents") or []) if not _excluded(a, cfg)]
        for agent_key, n in session.execute(
            select(Agent.key, func.count(Prediction.id))
            .join(Agent, Agent.id == Prediction.agent_id)
            .where(
                Agent.key.in_(followed_agents),
                Prediction.mode == "live",
                Prediction.direction.in_(list(cfg.get("directions") or [])),
                Prediction.registered_at >= window_start,
                Prediction.registered_at <= now,
            )
            .group_by(Agent.key)
        ).all():
            a = agents.setdefault(agent_key, _blank_agent(agent_key))
            a["unhandled"] = max(int(n) - a["calls"], 0)

    totals = report["totals"]
    for a in sorted(agents.values(), key=lambda r: r["agent"]):
        for k, v in a.items():
            if k == "agent":
                continue
            if isinstance(v, Counter):
                totals[k].update(v)
            else:
                totals[k] += v
        report["agents"].append(a)
    return _finish(report)


def _finish(report: dict[str, Any]) -> dict[str, Any]:
    for a in [*report["agents"], report["totals"]]:
        a["return_pct"] = (a["net"] / a["invested"] * 100) if a["invested"] > 0 else None
        a["return_pct_ref"] = (a["net_ref"] / a["invested"] * 100) if a["invested"] > 0 else None
        a["skip_reasons"] = dict(a["skip_reasons"])
        a["rejected_checks"] = dict(a["rejected_checks"])
    report["calls"].sort(key=lambda c: c["registered_at"])
    return report


def expression_coverage(
    session,
    days: int = 30,
    config: dict[str, Any] | None = None,
    now: datetime | None = None,
    assume_seeded: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """What the configured maps can and cannot express for the followed agents' live
    directional calls of the last `days`: one row per (agent, instrument or entity,
    direction) with the count and the expression. Read-only. `assume_seeded` lets a
    caller ask "what if these instruments were seeded" ({symbol: {"asset_class": ...}})."""
    from datetime import UTC

    now = now or datetime.now(UTC)
    row = session.execute(select(Strategy).where(Strategy.key == KEY)).scalar_one_or_none()
    cfg = {**DEFAULTS, **((row.config if row is not None else None) or {}), **(config or {})}
    agents = [a for a in (cfg.get("agents") or []) if not _excluded(a, cfg)]
    extra = assume_seeded or {}
    cache: dict[str, dict[str, Any] | None] = {}

    def info(symbol: str) -> dict[str, Any] | None:
        if symbol not in cache:
            inst = pf.resolve_symbol(session, symbol)
            cache[symbol] = (
                {"asset_class": inst.asset_class, "constraints": inst.constraints or {}}
                if inst is not None
                else extra.get(symbol)
            )
        return cache[symbol]

    rows = session.execute(
        select(Agent.key, Instrument.symbol, Entity.name, Prediction.direction, func.count())
        .join(Agent, Agent.id == Prediction.agent_id)
        .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
        .outerjoin(Entity, Entity.id == Prediction.entity_id)
        .where(
            Agent.key.in_(agents),
            Prediction.mode == "live",
            Prediction.direction.in_(list(cfg.get("directions") or [])),
            Prediction.registered_at >= now - timedelta(days=days),
            Prediction.registered_at <= now,
        )
        .group_by(Agent.key, Instrument.symbol, Entity.name, Prediction.direction)
    ).all()
    out = []
    for agent_key, symbol, entity, direction, n in rows:
        expr = resolve_expression(symbol, None if symbol else entity, direction, cfg, info)
        out.append(
            {
                "agent": agent_key,
                "symbol": symbol or f"entity:{entity}",
                "direction": direction,
                "n": int(n),
                "target": expr.target,
                "via": expr.via if expr.target else None,
                "leverage": expr.leverage,
                "reason": expr.reason,
            }
        )
    out.sort(key=lambda r: (r["agent"], -r["n"], r["symbol"], r["direction"]))
    return out


def format_report(report: dict[str, Any], show_calls: bool = False) -> str:
    """Plain-text table of `follow_report()` for the CLI."""
    ccy = report["base_currency"]
    lines = [
        f"{report['strategy']} (status {report['status']}) on {report['portfolio']}, "
        f"P&L in {ccy} net of fees, as of {report['as_of'][:16]}"
        + (f", calls registered since {report['since'][:10]}" if report["since"] else ""),
        f"{'agent':<24} {'calls':>5} {'follow':>6} {'no-expr':>7} {'skip':>5} {'reject':>6} "
        f"{'open':>4} {'closed':>6} {'wins':>4} {'invested':>10} {'realized':>10} "
        f"{'open P&L':>10} {'fees':>8} {'net':>10} {'ret%':>6} {'net@ref':>10} "
        f"{'entry d':>8} {'unseen':>6}",
    ]
    for a in [*report["agents"], report["totals"]]:
        ret = f"{a['return_pct']:.2f}" if a["return_pct"] is not None else "-"
        lines.append(
            f"{a['agent']:<24} {a['calls']:>5} {a['followed']:>6} {a['not_expressible']:>7} "
            f"{a['skipped']:>5} {a['rejected']:>6} {a['open']:>4} {a['closed']:>6} "
            f"{a['wins']:>4} {a['invested']:>10.2f} {a['realized']:>10.2f} "
            f"{a['unrealized']:>10.2f} {a['fees']:>8.2f} {a['net']:>10.2f} {ret:>6} "
            f"{a['net_ref']:>10.2f} {a['entry_credit']:>+8.2f} {a['unhandled']:>6}"
        )
        if a["agent"] != "TOTAL":
            if a["skip_reasons"]:
                why = ", ".join(f"{k}={v}" for k, v in sorted(a["skip_reasons"].items()))
                lines.append(f"{'':<24} skipped: {why}")
            if a["rejected_checks"]:
                why = ", ".join(f"{k}={v}" for k, v in sorted(a["rejected_checks"].items()))
                lines.append(f"{'':<24} rejected by: {why}")
    if not report["agents"]:
        lines.append("  (no call has an outcome yet)")
    un = report["unattributed"]
    if any(un.values()):
        lines.append(
            f"not attributed to a call: realized {un['realized']:.2f}, open "
            f"{un['unrealized']:.2f}, fees {un['fees']:.2f}"
        )
    lines.append(
        "net = at the simulator's fills (next session open since 2026-11-22; before that the "
        "last stored close, which predates the call). net@ref = "
        "the same trades with each entry re-priced at the first session open after the call "
        "was registered. entry d = net - net@ref: P&L that came from the fill price, not the "
        "call."
        + (
            f" {report['totals']['no_reference']} followed call(s) have no bar after the call "
            "yet and count at the simulator's fill."
            if report["totals"]["no_reference"]
            else ""
        )
    )
    lines.extend(render_overdue(report["overdue"]))
    lines.append(
        "no-expr = no long-only instrument for the call; skip = caps / entry limit / horizon / "
        "flagged evidence; reject = sizing or risk engine said no; unseen = calls registered in "
        "the window that the follower never evaluated."
    )
    if show_calls:
        lines.append("calls:")
        for c in report["calls"]:
            tail = ""
            if c["outcome"] == "followed" and "net" in c:
                ret = f"{c['return_pct']:.2f}%" if c["return_pct"] is not None else "-"
                tail = f" {c['state']} net={c['net']:.2f} ({ret})"
                if c.get("net_ref") is not None:
                    tail += (
                        f" fill={c['fill_entry']:.4f} ref={c['ref_entry']:.4f} "
                        f"({c['entry_gap_pct']:+.2f}%, {c['ref_basis']}) net@ref={c['net_ref']:.2f}"
                    )
            elif c["outcome"] == "followed":
                tail = f" {c.get('state', '')}"
            elif c["detail"]:
                tail = f" [{'; '.join(str(d) for d in c['detail'])[:110]}]"
            lines.append(
                f"  {c['registered_at'][:16]} {c['agent']:<22} {c['direction']:<4} "
                f"conf={c['confidence']:.2f} {c['outcome']:<16} {c['target'] or '-':<8}{tail}"
            )
    for note in report["notes"]:
        lines.append(f"note: {note}")
    return "\n".join(lines)


def format_coverage(rows: list[dict[str, Any]]) -> str:
    total = sum(r["n"] for r in rows)
    ok = sum(r["n"] for r in rows if r["target"])
    lines = []
    for agent in sorted({r["agent"] for r in rows}):
        mine = [r for r in rows if r["agent"] == agent]
        n, good = sum(r["n"] for r in mine), sum(r["n"] for r in mine if r["target"])
        lines.append(f"{agent}: {good} of {n} calls expressible ({good / n:.0%})")
        for r in mine:
            how = (
                f"buy {r['target']} ({r['via']}"
                + (f", x{r['leverage']:g} session-only" if r["leverage"] > 1 else "")
                + ")"
                if r["target"]
                else f"NOT EXPRESSIBLE: {r['reason']}"
            )
            lines.append(f"  {r['n']:>3}  {r['symbol']:<24} {r['direction']:<5} {how}")
    share = f"{ok / total:.0%}" if total else "-"
    lines.append(f"total: {ok} of {total} calls expressible ({share})")
    return "\n".join(lines)
