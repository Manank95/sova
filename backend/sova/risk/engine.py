"""Deterministic risk engine (design §9). Plain code, no LLM in the loop, by design:
agents PROPOSE decisions; this engine disposes. Its verdicts are recorded on the
Decision row (risk_checks) and in the audit log, and it cannot be overridden by
any agent (only the owner may change risk_limits).

Every row of §9 is one `RiskCheckResult`; the verdict is "all pass". Nothing is
weighed or averaged. A check that lacks the data it needs FAILS CLOSED with a
detail saying what was missing - the only deliberate exceptions are the three
strategy-scoped checks (`strategy_bucket`, `strategy_loss_limit`,
`strategy_status`), which report "not applicable" for owner/manual proposals
that carry no `strategy_id` (NULL strategy = owner position, see Position).

Money is measured off Sova's own ledger only (`sova.execution.portfolio`: fills,
lots, positions and the latest bars) - never off a broker account (Alpaca paper
reports 4x margin buying power, which must never size anything).
`ProposedTrade.notional` is in the instrument's quote currency unless
`notional_currency` says otherwise; the engine converts to the portfolio's base
currency with the latest FX bar as of `now` and fails closed when there is none.

`evaluate()` is PURE: it reads and returns verdicts, nothing else. Verdicts that
call for a state change (pausing a strategy that breached its loss limit, latching
the daily-loss breaker for the rest of the session) carry a `side_effect` and are
applied only when the execution engine calls `apply_side_effects()` (or
`approves(..., enforce=True)`) after a real proposal - dry runs and what-ifs never
mutate anything.

Thresholds live in `risk_limits` (portfolio-specific wins over global, newest
wins ties) as `{"pct": X}` / `{"hours": X}` JSON; defaults are in `DEFAULTS`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.execution import portfolio as pf
from sova.execution.fx import FxCache, FxRateMissing
from sova.knowledge import calendar as mcal
from sova.models import AuditLog, Bar, Entity, Instrument, Lot, Portfolio, RiskLimit, Strategy
from sova.providers.base import LiveTradingLockedError
from sova.risk.allocation import (
    DEPLOYABLE_STATUSES,
    Allocator,
    Valuation,
    latest_bar,
    mark_positions,
    portfolio_cash,
    recent_bars,
)
from sova.services import audit

log = logging.getLogger(__name__)

DEFAULT_MAX_POSITION_PCT = Decimal("10")
DEFAULTS: dict[str, Decimal] = {
    "max_position_pct": DEFAULT_MAX_POSITION_PCT,
    "instrument_exposure_pct": Decimal("20"),
    "theme_exposure_pct": Decimal("30"),
    "currency_exposure_pct": Decimal("40"),
    "liquidity_pct_adv": Decimal("5"),
    "liquidity_crypto_notional_usd": Decimal("5000"),  # per entry; venue ADV is meaningless
    "daily_loss_breaker_pct": Decimal("3"),
    "stale_data_hours": Decimal("30"),
}
LIQUIDITY_ADV_WINDOW = 20  # daily bars averaged for ADV
CRUDE_COMPLEX = frozenset({"CL=F", "BZ=F", "USO", "BNO", "XLE"})
# Asset classes where the class itself is a concentration theme (equities/ETFs are
# far too broad to cap at 30% as one theme; sectors do that job via entity tags).
THEMED_ASSET_CLASSES = frozenset({"crypto", "commodity", "future", "forex"})
CHECKS = (
    "paper_mode",
    "max_position_pct",
    "reserved_capital",
    "strategy_bucket",
    "instrument_exposure",
    "theme_exposure",
    "currency_exposure",
    "instrument_constraints",
    "liquidity",
    "daily_loss_breaker",
    "strategy_loss_limit",
    "strategy_status",
    "stale_data",
)
ACTOR_ID = "risk.engine"
BREAKER_ACTION = "risk.daily_loss_breaker.tripped"  # audit row = per-portfolio latch
ZERO = Decimal("0")
HUNDRED = Decimal("100")
_MARKET_TZ = {
    "US": ZoneInfo("America/New_York"),
    "NSE": ZoneInfo("Asia/Kolkata"),
    "BSE": ZoneInfo("Asia/Kolkata"),
    "MCX": ZoneInfo("Asia/Kolkata"),
}


@dataclass
class RiskCheckResult:
    check: str
    passed: bool
    detail: str
    # A state change this verdict calls for (see RiskEngine.apply_side_effects); never
    # applied by evaluate() itself. Excluded from equality so tests compare verdicts.
    side_effect: dict[str, Any] | None = field(default=None, compare=False, repr=False)

    def as_json(self) -> dict[str, Any]:
        return {"check": self.check, "passed": self.passed, "detail": self.detail}


@dataclass
class ProposedTrade:
    """`notional` is in the instrument's quote currency (quantity × price when both are
    given) unless `notional_currency` names another currency (e.g. the portfolio base
    when the caller sized in base money via `portfolio.sizing_price_base`); the engine
    converts to the portfolio base currency for every capital-relative check. Fields
    after `mode` are optional so Phase-0 callers keep working."""

    portfolio_id: Any
    symbol: str
    side: str
    notional: Decimal
    mode: str = "paper"
    strategy_id: Any | None = None
    instrument_id: Any | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None
    notional_currency: str | None = None


@dataclass
class _Context:
    proposal: ProposedTrade
    now: datetime
    portfolio: Portfolio | None
    instrument: Instrument | None
    entity: Entity | None
    strategy: Strategy | None
    market: str | None
    capital: Decimal
    fx: FxCache | None
    rate: Decimal | None
    rate_note: str
    notional_base: Decimal | None
    valuations: list[Valuation]
    position_qty: Decimal
    closing: bool
    delta_base: Decimal | None  # signed change in gross exposure (base ccy) if executed


# ------------------------------------------------------------------ calendar helpers
def _last_session_close(market: str, now: datetime) -> datetime:
    """Most recent completed session close at or before `now` (24/7 markets close daily
    at 00:00 UTC in exchange_calendars, which gives crypto a natural daily cadence)."""
    probe = now - timedelta(days=1)
    close = mcal.next_close(market, probe)
    for _ in range(20):
        if close <= now:
            break
        probe -= timedelta(days=1)
        close = mcal.next_close(market, probe)
    else:
        raise RuntimeError(f"no {market} session close found in the 20 days before {now}")
    while True:
        nxt = mcal.next_close(market, close)
        if nxt <= close or nxt > now:
            return close
        close = nxt


def _known_at(market: str, bar: Bar) -> datetime:
    """When the bar's price became knowable (daily bars are stamped at session START)."""
    tf = (bar.timeframe or "1d").lower()
    if tf.endswith("m") and tf[:-1].isdigit():
        return bar.ts + timedelta(minutes=int(tf[:-1]))
    if tf.endswith("h") and tf[:-1].isdigit():
        return bar.ts + timedelta(hours=int(tf[:-1]))
    if tf.endswith("wk"):
        return bar.ts + timedelta(days=7)
    return mcal.bar_close_time(market, bar.ts)


def _sessions_held(market: str, opened_at: datetime, now: datetime) -> int:
    """Completed sessions since the lot's open day (open Fri, now Mon -> 1)."""
    start = opened_at.astimezone(UTC).date() + timedelta(days=1)
    end = now.astimezone(UTC).date()
    if start > end:
        return 0
    return len(mcal.sessions_between(market, start, end))


def _parse_hhmm(value: str) -> time:
    hh, mm = value.split(":")
    return time(int(hh), int(mm))


def themes_for(instrument: Instrument, entity: Entity | None) -> set[str]:
    """Sector/theme keys an instrument belongs to, for cross-strategy aggregation."""
    themes: set[str] = set()
    if (instrument.symbol or "").upper() in CRUDE_COMPLEX:
        themes |= {"theme:crude", "tag:energy"}
    if instrument.asset_class in THEMED_ASSET_CLASSES:
        themes.add(f"asset:{instrument.asset_class}")
    meta_tags = instrument.meta.get("tags") if isinstance(instrument.meta, dict) else None
    if isinstance(meta_tags, list):
        themes |= {f"tag:{t}" for t in meta_tags}
    if entity is not None:
        themes.add(f"entity:{entity.kind}:{entity.name}")
        themes |= {f"tag:{t}" for t in (entity.tags or [])}
    return themes


class RiskEngine:
    def __init__(
        self,
        session: Session,
        allocator: Allocator | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ):
        self._session = session
        self._allocator = allocator or Allocator(session)
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    # ------------------------------------------------------------------ public
    def evaluate(
        self, proposal: ProposedTrade, now: datetime | None = None
    ) -> list[RiskCheckResult]:
        """Run every check. A LiveTradingLockedError is raised (not returned) for
        live-mode proposals: that is a hard stop, not a scoreable check (ADR-0005)."""
        if proposal.mode != "paper":
            raise LiveTradingLockedError(
                "Risk engine received a non-paper proposal; live trading is gated."
            )
        if proposal.side not in ("buy", "sell"):
            raise ValueError(f"unknown side {proposal.side!r}")
        now = now or self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        ctx = self._context(proposal, now)
        results = [RiskCheckResult("paper_mode", True, "execution mode is paper")]
        for name in CHECKS[1:]:
            fn = getattr(self, f"_check_{name}")
            try:
                results.append(fn(ctx))
            except Exception as exc:  # a broken check must never approve by accident
                log.exception("risk check %s crashed", name)
                results.append(
                    RiskCheckResult(name, False, f"check error: {type(exc).__name__}: {exc}")
                )
        return results

    def approves(
        self, proposal: ProposedTrade, now: datetime | None = None, enforce: bool = False
    ) -> tuple[bool, list[RiskCheckResult]]:
        """Verdict + results. `enforce=True` also applies the side effects the verdict
        calls for (pause a breached strategy, latch the daily breaker) - the execution
        engine sets it for real proposals; what-ifs and dry runs leave it False."""
        results = self.evaluate(proposal, now)
        if enforce:
            self.apply_side_effects(results, proposal, now)
        return all(r.passed for r in results), results

    def apply_side_effects(
        self,
        results: list[RiskCheckResult],
        proposal: ProposedTrade | None = None,
        now: datetime | None = None,
    ) -> list[str]:
        """Apply the state changes that failed checks call for. Idempotent: a strategy
        already paused or a breaker already latched today is left alone. Each change
        writes an audit row (actor_kind 'risk_engine'). Returns the actions taken."""
        now = now or self._now_fn()
        actions: list[str] = []
        for r in results:
            eff = r.side_effect  # checks attach one only when the state change is due
            if not eff:
                continue
            kind = eff.get("kind")
            if kind == "pause_strategy":
                strategy = self._session.get(Strategy, eff["strategy_id"])
                if strategy is None or strategy.status == "paused":
                    continue
                before = strategy.status
                strategy.status = "paused"
                self._session.flush()
                audit.record(
                    self._session,
                    actor_kind="risk_engine",
                    actor_id=ACTOR_ID,
                    action="strategy.paused",
                    object_type="strategy",
                    object_id=str(strategy.id),
                    before={"status": before},
                    after={
                        "status": "paused",
                        "loss_pct": eff.get("loss_pct"),
                        "loss_limit_pct": eff.get("loss_limit_pct"),
                    },
                    context={
                        "portfolio_id": eff.get("portfolio_id"),
                        "proposal_symbol": proposal.symbol if proposal else None,
                    },
                )
                actions.append(f"strategy.paused:{strategy.key}")
            elif kind == "latch_daily_loss_breaker":
                if self.breaker_latch(eff["portfolio_id"], now) is not None:
                    continue
                audit.record(
                    self._session,
                    actor_kind="risk_engine",
                    actor_id=ACTOR_ID,
                    action=BREAKER_ACTION,
                    object_type="portfolio",
                    object_id=str(eff["portfolio_id"]),
                    after={
                        "pnl": eff.get("pnl"),
                        "loss_pct": eff.get("loss_pct"),
                        "limit_pct": eff.get("limit_pct"),
                    },
                    context={
                        "session_date": eff["session_date"],
                        "proposal_symbol": proposal.symbol if proposal else None,
                    },
                )
                self._session.flush()
                actions.append(f"daily_loss_breaker.latched:{eff['session_date']}")
        return actions

    def breaker_latch(self, portfolio_id: Any, now: datetime) -> AuditLog | None:
        """The audit row that latched the daily-loss breaker for `now`'s UTC session
        date, if any. The latch lives in the DB (not in memory) so every process and
        every evaluation sees the same tripped state until the next session."""
        day = now.astimezone(UTC).date().isoformat()
        return self._session.execute(
            select(AuditLog)
            .where(
                AuditLog.action == BREAKER_ACTION,
                AuditLog.object_type == "portfolio",
                AuditLog.object_id == str(portfolio_id),
                AuditLog.context["session_date"].astext == day,
            )
            .order_by(AuditLog.ts.desc(), AuditLog.id.desc())
            .limit(1)
        ).scalar_one_or_none()

    @staticmethod
    def explain(results: list[RiskCheckResult]) -> str:
        failed = [r for r in results if not r.passed]
        verdict = (
            f"APPROVED ({len(results)}/{len(results)} checks passed)"
            if not failed
            else f"REJECTED ({len(failed)} of {len(results)} checks failed)"
        )
        width = max((len(r.check) for r in results), default=10)
        lines = [f"verdict: {verdict}"]
        for r in results:
            lines.append(f"  {'PASS' if r.passed else 'FAIL'} {r.check:<{width}}  {r.detail}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ limits
    def _limit_value(self, portfolio_id: Any, key: str) -> dict[str, Any] | None:
        # Portfolio-specific limit wins over global (portfolio_id IS NULL);
        # ties broken by recency so the newest active limit is authoritative.
        rows = (
            self._session.execute(
                select(RiskLimit)
                .where(
                    RiskLimit.key == key,
                    RiskLimit.is_active.is_(True),
                    (RiskLimit.portfolio_id == portfolio_id) | (RiskLimit.portfolio_id.is_(None)),
                )
                .order_by(RiskLimit.created_at.desc())
            )
            .scalars()
            .all()
        )
        specific = next((r for r in rows if r.portfolio_id is not None), None)
        chosen = specific or (rows[0] if rows else None)
        return chosen.value if chosen else None

    def _limit(self, portfolio_id: Any, key: str, field: str = "pct") -> Decimal:
        value = self._limit_value(portfolio_id, key)
        if value and value.get(field) is not None:
            return Decimal(str(value[field]))
        return DEFAULTS[key]

    # ----------------------------------------------------------------- context
    def _resolve_instrument(self, proposal: ProposedTrade) -> Instrument | None:
        if proposal.instrument_id is not None:
            return self._session.get(Instrument, proposal.instrument_id)
        return self._session.execute(
            select(Instrument)
            .where(Instrument.symbol == proposal.symbol, Instrument.is_active.is_(True))
            .order_by(Instrument.exchange.desc())
            .limit(1)
        ).scalar_one_or_none()

    def _context(self, proposal: ProposedTrade, now: datetime) -> _Context:
        portfolio = self._session.get(Portfolio, proposal.portfolio_id)
        instrument = self._resolve_instrument(proposal)
        entity = (
            self._session.get(Entity, instrument.entity_id)
            if instrument is not None and instrument.entity_id is not None
            else None
        )
        strategy = (
            self._session.get(Strategy, proposal.strategy_id)
            if proposal.strategy_id is not None
            else None
        )
        market = (
            mcal.market_for(instrument.symbol, instrument.asset_class, instrument.exchange or "")
            if instrument is not None
            else None
        )
        capital = Decimal(portfolio.initial_capital) if portfolio is not None else ZERO
        fx = FxCache(self._session, portfolio.base_currency, now) if portfolio is not None else None
        rate, rate_note = (None, "portfolio not found")
        if fx is not None and (instrument is not None or proposal.notional_currency):
            # the caller may have sized in another currency (e.g. the base, via
            # portfolio.sizing_price_base); default is the instrument's quote currency
            ccy = proposal.notional_currency or instrument.currency
            rate, rate_note = fx.rate(ccy)
            if proposal.notional_currency and instrument is not None:
                rate_note = f"notional in {ccy}; {rate_note}"
        elif fx is not None:
            rate_note = "instrument not found"
        notional_base = Decimal(proposal.notional) * rate if rate is not None else None
        valuations = (
            mark_positions(self._session, portfolio, fx, now) if portfolio is not None else []
        )

        position_qty = ZERO
        delta_base = notional_base
        closing = False
        if instrument is not None:
            mine = next(
                (
                    v
                    for v in valuations
                    if v.instrument.id == instrument.id
                    and v.position.strategy_id == proposal.strategy_id
                ),
                None,
            )
            if mine is not None:
                position_qty = mine.quantity
                direction = 1 if proposal.side == "buy" else -1
                closing = (position_qty > 0) != (direction > 0)
                if closing:
                    held = mine.exposure_base
                    delta_base = (
                        -min(notional_base, held)
                        if notional_base is not None and held is not None
                        else None
                    )
        return _Context(
            proposal=proposal,
            now=now,
            portfolio=portfolio,
            instrument=instrument,
            entity=entity,
            strategy=strategy,
            market=market,
            capital=capital,
            fx=fx,
            rate=rate,
            rate_note=rate_note,
            notional_base=notional_base,
            valuations=valuations,
            position_qty=position_qty,
            closing=closing,
            delta_base=delta_base,
        )

    # ------------------------------------------------------------------ checks
    @staticmethod
    def _missing(ctx: _Context, check: str) -> RiskCheckResult | None:
        """Common fail-closed preconditions: portfolio, capital, instrument, FX."""
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.capital <= 0:
            return RiskCheckResult(check, False, "portfolio has no capital configured")
        if ctx.instrument is None:
            return RiskCheckResult(
                check, False, f"instrument not found for symbol {ctx.proposal.symbol!r}"
            )
        if ctx.notional_base is None or ctx.delta_base is None:
            return RiskCheckResult(
                check,
                False,
                f"cannot convert {ctx.instrument.currency} notional to "
                f"{ctx.portfolio.base_currency}: {ctx.rate_note}",
            )
        return None

    def _check_max_position_pct(self, ctx: _Context) -> RiskCheckResult:
        check = "max_position_pct"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.capital <= 0:
            return RiskCheckResult(check, False, "portfolio has no capital configured")
        if ctx.notional_base is None:
            return RiskCheckResult(check, False, f"cannot value proposal: {ctx.rate_note}")
        max_pct = self._limit(ctx.portfolio.id, check)
        pct = ctx.notional_base / ctx.capital * HUNDRED
        return RiskCheckResult(
            check, pct <= max_pct, f"proposal is {pct:.2f}% of capital (limit {max_pct}%)"
        )

    def _check_reserved_capital(self, ctx: _Context) -> RiskCheckResult:
        check = "reserved_capital"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        reserve = Decimal(ctx.portfolio.reserved_capital)
        if ctx.proposal.side == "sell":
            pass
        if ctx.notional_base is None:
            return RiskCheckResult(check, False, f"cannot value proposal: {ctx.rate_note}")
        cash, note = portfolio_cash(self._session, ctx.portfolio, ctx.fx, ctx.now)
        if cash is None:
            return RiskCheckResult(check, False, f"cash unknown: {note}")
        after = cash - ctx.notional_base
        return RiskCheckResult(
            check,
            after >= reserve,
            f"cash {cash:.2f} -> {after:.2f} after trade; owner reserve {reserve:.2f}",
        )

    def _check_strategy_bucket(self, ctx: _Context) -> RiskCheckResult:
        check = "strategy_bucket"
        if ctx.proposal.strategy_id is None:
            return RiskCheckResult(
                check, True, "not applicable: owner/manual proposal (no strategy)"
            )
        if ctx.strategy is None:
            return RiskCheckResult(check, False, f"strategy {ctx.proposal.strategy_id} not found")
        if (missing := self._missing(ctx, check)) is not None:
            return missing
        bucket = self._allocator.bucket(ctx.portfolio, ctx.strategy.id, ctx.now)
        if bucket.notional <= 0:
            return RiskCheckResult(
                check, False, f"strategy has no deployable bucket: {bucket.note}"
            )
        exposure = self._allocator.strategy_exposure(ctx.portfolio, ctx.strategy.id, ctx.valuations)
        if exposure is None:
            return RiskCheckResult(check, False, "strategy exposure cannot be valued (missing FX)")
        after = exposure + ctx.delta_base
        passed = ctx.closing or after <= bucket.notional
        return RiskCheckResult(
            check,
            passed,
            f"strategy exposure {exposure:.2f} -> {after:.2f} vs bucket {bucket.notional:.2f} "
            f"({bucket.note})" + ("; closing trade" if ctx.closing else ""),
        )

    def _check_instrument_exposure(self, ctx: _Context) -> RiskCheckResult:
        check = "instrument_exposure"
        if (missing := self._missing(ctx, check)) is not None:
            return missing
        current = ZERO
        for v in ctx.valuations:
            if v.instrument.id != ctx.instrument.id:
                continue
            if v.exposure_base is None:
                return RiskCheckResult(check, False, f"cannot value existing position: {v.fx_note}")
            current += v.exposure_base
        cap_pct = self._limit(ctx.portfolio.id, "instrument_exposure_pct")
        cap = cap_pct / HUNDRED * ctx.capital
        after = current + ctx.delta_base
        return RiskCheckResult(
            check,
            ctx.closing or after <= cap,
            f"{ctx.instrument.symbol} exposure across strategies {current:.2f} -> {after:.2f} "
            f"({after / ctx.capital * HUNDRED:.2f}% of capital; cap {cap_pct}%)",
        )

    def _check_theme_exposure(self, ctx: _Context) -> RiskCheckResult:
        check = "theme_exposure"
        if (missing := self._missing(ctx, check)) is not None:
            return missing
        themes = themes_for(ctx.instrument, ctx.entity) or {f"instrument:{ctx.instrument.symbol}"}
        totals: dict[str, Decimal] = dict.fromkeys(themes, ZERO)
        for v in ctx.valuations:
            ent = (
                self._session.get(Entity, v.instrument.entity_id)
                if v.instrument.entity_id is not None
                else None
            )
            shared = themes & themes_for(v.instrument, ent)
            if v.instrument.id == ctx.instrument.id:
                shared = set(themes)
            if not shared:
                continue
            if v.exposure_base is None:
                return RiskCheckResult(
                    check, False, f"cannot value {v.instrument.symbol}: {v.fx_note}"
                )
            for t in shared:
                totals[t] += v.exposure_base
        cap_pct = self._limit(ctx.portfolio.id, "theme_exposure_pct")
        cap = cap_pct / HUNDRED * ctx.capital
        worst_theme, worst = max(totals.items(), key=lambda kv: kv[1])
        after = worst + ctx.delta_base
        return RiskCheckResult(
            check,
            ctx.closing or after <= cap,
            f"theme {worst_theme!r} exposure {worst:.2f} -> {after:.2f} "
            f"({after / ctx.capital * HUNDRED:.2f}% of capital; cap {cap_pct}%; "
            f"themes {sorted(themes)})",
        )

    def _check_currency_exposure(self, ctx: _Context) -> RiskCheckResult:
        check = "currency_exposure"
        if ctx.portfolio is None or ctx.capital <= 0 or ctx.instrument is None:
            return self._missing(ctx, check)
        base, ccy = ctx.portfolio.base_currency, ctx.instrument.currency
        if ccy == base:
            return RiskCheckResult(check, True, f"instrument quoted in base currency {base}")
        if ctx.notional_base is None or ctx.delta_base is None:
            return RiskCheckResult(check, False, f"cannot convert {ccy} to {base}: {ctx.rate_note}")
        current = ZERO
        for v in ctx.valuations:
            if v.instrument.currency != ccy:
                continue
            if v.exposure_base is None:
                return RiskCheckResult(
                    check, False, f"cannot value {v.instrument.symbol}: {v.fx_note}"
                )
            current += v.exposure_base
        cap_pct = self._limit(ctx.portfolio.id, "currency_exposure_pct")
        cap = cap_pct / HUNDRED * ctx.capital
        after = current + ctx.delta_base
        return RiskCheckResult(
            check,
            ctx.closing or after <= cap,
            f"{ccy} exposure {current:.2f} -> {after:.2f} {base} "
            f"({after / ctx.capital * HUNDRED:.2f}% of capital; cap {cap_pct}%; "
            f"FX {ctx.rate_note})",
        )

    def _check_instrument_constraints(self, ctx: _Context) -> RiskCheckResult:
        check = "instrument_constraints"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.instrument is None:
            return RiskCheckResult(
                check, False, f"instrument not found for symbol {ctx.proposal.symbol!r}"
            )
        constraints = ctx.instrument.constraints or {}
        if not constraints:
            return RiskCheckResult(check, True, "no structural constraints on instrument")
        if ctx.closing:
            return RiskCheckResult(check, True, f"closing trade; constraints {constraints}")
        notes: list[str] = []
        leveraged = constraints.get("leveraged")
        try:
            is_leveraged = leveraged is not None and float(leveraged) > 1
        except (TypeError, ValueError):
            is_leveraged = bool(leveraged)

        max_days = constraints.get("max_holding_days")
        if max_days is not None:
            open_lots = (
                self._session.execute(
                    select(Lot).where(
                        Lot.portfolio_id == ctx.portfolio.id,
                        Lot.instrument_id == ctx.instrument.id,
                        Lot.quantity_remaining > 0,
                    )
                )
                .scalars()
                .all()
            )
            for lot in open_lots:
                held = _sessions_held(ctx.market, lot.opened_at, ctx.now)
                if held >= int(max_days):
                    return RiskCheckResult(
                        check,
                        False,
                        f"open lot from {lot.opened_at.date()} held {held} sessions "
                        f"(max_holding_days {max_days}); close it before adding",
                    )
            notes.append(f"max_holding_days {max_days} ok ({len(open_lots)} open lots)")

        window = constraints.get("session_window")
        if isinstance(window, dict) and window.get("open") and window.get("close"):
            tz = ZoneInfo(window["tz"]) if window.get("tz") else _MARKET_TZ.get(ctx.market, UTC)
            local = ctx.now.astimezone(tz)
            lo, hi = _parse_hhmm(window["open"]), _parse_hhmm(window["close"])
            if not (lo <= local.time() <= hi):
                return RiskCheckResult(
                    check,
                    False,
                    f"{local.strftime('%H:%M %Z')} is outside the allowed session window "
                    f"{window['open']}-{window['close']}",
                )
            notes.append(f"inside session window {window['open']}-{window['close']}")
        elif is_leveraged:
            if not mcal.is_open(ctx.market, ctx.now):
                return RiskCheckResult(
                    check,
                    False,
                    f"leveraged product: regular {ctx.market} session only, market closed at "
                    f"{ctx.now.isoformat(timespec='minutes')}",
                )
            notes.append(f"leveraged x{leveraged}: {ctx.market} session open")
        return RiskCheckResult(check, True, "; ".join(notes) or f"constraints {constraints} ok")

    def _check_liquidity(self, ctx: _Context) -> RiskCheckResult:
        """Order size vs the 20-day ADV. Closing trades pass: the limit exists to keep an
        ENTRY from being larger than the market can absorb; refusing an EXIT on the same
        ground traps the position (crypto_momentum could not leave ETH/SOL for 25 days
        because Alpaca reports venue-only crypto volume — lessons/0020)."""
        check = "liquidity"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.instrument is None:
            return RiskCheckResult(
                check, False, f"instrument not found for symbol {ctx.proposal.symbol!r}"
            )
        if ctx.closing:
            return RiskCheckResult(
                check, True, "closing trade; ADV limit applies to entries only (risk reduction)"
            )
        if ctx.instrument.asset_class == "crypto":
            # Alpaca's crypto "volume" is its own venue (13-28 ETH/day), so % of ADV is noise
            # (ledger B47). A notional cap per entry is provider-independent and the owner can
            # read it: risk_limits key `liquidity_crypto_notional_usd`, field `usd`.
            cap = self._limit(ctx.portfolio.id, "liquidity_crypto_notional_usd", field="usd")
            notional = ctx.proposal.notional
            if (notional is None or notional == 0) and ctx.proposal.quantity is not None:
                qty = ctx.proposal.quantity
                price = ctx.proposal.price
                if price is None:
                    last = recent_bars(self._session, ctx.instrument.id, 1, now=ctx.now)
                    price = last[0].close if last else None
                notional = Decimal(qty) * Decimal(price) if qty is not None and price else None
            if notional is None:
                return RiskCheckResult(check, False, "cannot derive crypto entry notional")
            return RiskCheckResult(
                check,
                abs(Decimal(notional)) <= cap,
                f"crypto entry {abs(Decimal(notional)):.2f} {ctx.portfolio.base_currency} vs "
                f"notional cap {cap:.0f} (venue volume is not market volume; lessons/0020)",
            )
        bars = recent_bars(self._session, ctx.instrument.id, LIQUIDITY_ADV_WINDOW, now=ctx.now)
        volumes = [b.volume for b in bars if b.volume is not None and b.volume > 0]
        if not volumes:
            return RiskCheckResult(
                check,
                False,
                f"no volume data in the last {LIQUIDITY_ADV_WINDOW} daily bars of "
                f"{ctx.instrument.symbol}",
            )
        adv = sum(volumes, ZERO) / len(volumes)
        quantity = ctx.proposal.quantity
        if quantity is None:
            price = ctx.proposal.price if ctx.proposal.price is not None else bars[0].close
            if price is None or price <= 0:
                return RiskCheckResult(check, False, "cannot derive order size: no price")
            quantity = Decimal(ctx.proposal.notional) / Decimal(price)
        limit_pct = self._limit(ctx.portfolio.id, "liquidity_pct_adv")
        pct = abs(Decimal(quantity)) / adv * HUNDRED
        return RiskCheckResult(
            check,
            pct <= limit_pct,
            f"order {abs(Decimal(quantity)):.4f} units = {pct:.2f}% of {len(volumes)}-day ADV "
            f"{adv:.0f} (limit {limit_pct}%)",
        )

    def _check_daily_loss_breaker(self, ctx: _Context) -> RiskCheckResult:
        """Portfolio circuit breaker (§9). Today's P&L is the ledger's mark-to-market
        move since the previous session close (`portfolio.daily_pnl`: fills + positions
        + bars, so a lot partially or fully closed today counts only today's move, never
        its cumulative gain). Once the loss exceeds the limit the breaker LATCHES for the
        rest of the UTC session date (audit row written by `apply_side_effects`): buys
        stay blocked even if prices recover; sells always pass so risk can be reduced."""
        check = "daily_loss_breaker"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.capital <= 0:
            return RiskCheckResult(check, False, "portfolio has no capital configured")
        try:
            day = pf.daily_pnl(self._session, ctx.portfolio, ctx.now, ctx.fx)
        except (FxRateMissing, pf.LedgerError) as exc:
            return RiskCheckResult(check, False, f"today's P&L unknown: {exc}")
        pnl, realized, unrealized = day.total, day.realized, day.unrealized
        loss_pct = -pnl / ctx.capital * HUNDRED if pnl < 0 else ZERO
        limit_pct = self._limit(ctx.portfolio.id, "daily_loss_breaker_pct")
        breached = loss_pct > limit_pct
        latch = self.breaker_latch(ctx.portfolio.id, ctx.now)
        tripped = breached or latch is not None
        detail = (
            f"today's P&L {pnl:+.2f} (realized {realized:+.2f}, unrealized {unrealized:+.2f}; "
            f"mark-to-market vs previous close) = {-loss_pct:.2f}% of capital; "
            f"breaker at -{limit_pct}%"
        )
        if latch is not None:
            detail += f" -> LATCHED since {latch.ts.astimezone(UTC).isoformat(timespec='minutes')}"
        side_effect = None
        if breached and latch is None:
            side_effect = {
                "kind": "latch_daily_loss_breaker",
                "portfolio_id": str(ctx.portfolio.id),
                "session_date": day.session_date.isoformat(),
                "pnl": str(pnl),
                "loss_pct": str(loss_pct),
                "limit_pct": str(limit_pct),
            }
        if tripped and ctx.proposal.side == "buy":
            return RiskCheckResult(
                check, False, detail + " -> TRIPPED: no new buys this session", side_effect
            )
        if tripped:
            return RiskCheckResult(
                check, True, detail + " -> tripped, but sells may reduce risk", side_effect
            )
        return RiskCheckResult(check, True, detail)

    def _check_strategy_loss_limit(self, ctx: _Context) -> RiskCheckResult:
        """Kill rule (§5 layer 6). Pure: a breach FAILS the check and attaches a
        `pause_strategy` side effect; the strategy is actually paused (and audited) only
        by `apply_side_effects` after a real proposal."""
        check = "strategy_loss_limit"
        if ctx.proposal.strategy_id is None:
            return RiskCheckResult(
                check, True, "not applicable: owner/manual proposal (no strategy)"
            )
        if ctx.strategy is None:
            return RiskCheckResult(check, False, f"strategy {ctx.proposal.strategy_id} not found")
        if ctx.portfolio is None or ctx.capital <= 0:
            return RiskCheckResult(check, False, "portfolio not found or has no capital")
        alloc = self._allocator.current_rows(ctx.portfolio, ctx.now).get(ctx.strategy.id)
        if alloc is None or alloc.loss_limit_pct is None:
            return RiskCheckResult(check, True, "no loss_limit_pct configured for strategy")
        try:
            p = pf.strategy_pnl(
                self._session,
                ctx.portfolio,
                ctx.strategy.id,
                ctx.now,
                fx=ctx.fx,
                marks=ctx.valuations,
            )
        except (FxRateMissing, pf.LedgerError) as exc:
            return RiskCheckResult(check, False, f"strategy P&L unknown: {exc}")
        pnl = p.total
        denominator = Decimal(alloc.target_pct) / HUNDRED * ctx.capital
        if denominator <= 0:
            denominator = ctx.capital
        loss_pct = -pnl / denominator * HUNDRED if pnl < 0 else ZERO
        limit = Decimal(alloc.loss_limit_pct)
        detail = (
            f"strategy P&L {pnl:+.2f} (realized {p.realized:+.2f}, unrealized "
            f"{p.unrealized:+.2f}, buy fees {p.buy_fees:.2f}) = {-loss_pct:.2f}% of its "
            f"{denominator:.2f} bucket; loss limit {limit}%"
        )
        if loss_pct <= limit:
            return RiskCheckResult(check, True, detail)
        if ctx.strategy.status == "paused":
            return RiskCheckResult(check, False, detail + " -> breached; strategy already paused")
        return RiskCheckResult(
            check,
            False,
            detail + f" -> BREACHED: strategy {ctx.strategy.key} would be paused",
            {
                "kind": "pause_strategy",
                "strategy_id": str(ctx.strategy.id),
                "portfolio_id": str(ctx.portfolio.id),
                "loss_pct": str(loss_pct),
                "loss_limit_pct": str(limit),
            },
        )

    def _check_strategy_status(self, ctx: _Context) -> RiskCheckResult:
        check = "strategy_status"
        if ctx.proposal.strategy_id is None:
            return RiskCheckResult(
                check, True, "not applicable: owner/manual proposal (no strategy)"
            )
        if ctx.strategy is None:
            return RiskCheckResult(check, False, f"strategy {ctx.proposal.strategy_id} not found")
        ok = ctx.strategy.status in DEPLOYABLE_STATUSES
        return RiskCheckResult(
            check,
            ok,
            f"strategy {ctx.strategy.key} status {ctx.strategy.status!r}"
            + ("" if ok else f" not in {sorted(DEPLOYABLE_STATUSES)}"),
        )

    def _check_stale_data(self, ctx: _Context) -> RiskCheckResult:
        check = "stale_data"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.instrument is None:
            return RiskCheckResult(
                check, False, f"instrument not found for symbol {ctx.proposal.symbol!r}"
            )
        tolerance = None
        if ctx.strategy is not None:
            cfg = ctx.strategy.config.get("stale_data_hours") if ctx.strategy.config else None
            if cfg is not None:
                tolerance = Decimal(str(cfg))
        if tolerance is None:
            tolerance = self._limit(ctx.portfolio.id, "stale_data_hours", field="hours")
        bar = latest_bar(self._session, ctx.instrument.id, timeframe=None, now=ctx.now)
        if bar is None:
            return RiskCheckResult(check, False, f"no bars at all for {ctx.instrument.symbol}")
        known_at = _known_at(ctx.market, bar)
        ref = _last_session_close(ctx.market, ctx.now)
        age_h = Decimal(str((ref - known_at).total_seconds() / 3600))
        return RiskCheckResult(
            check,
            age_h <= tolerance,
            f"latest {bar.timeframe} bar known at {known_at.isoformat(timespec='minutes')} is "
            f"{max(age_h, ZERO):.1f}h behind the last {ctx.market} close "
            f"{ref.isoformat(timespec='minutes')} (tolerance {tolerance}h)",
        )
