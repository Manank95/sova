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

Money is measured off Sova's own ledger only - `initial_capital`, lots,
positions and the latest bars - never off a broker account (Alpaca paper reports
4x margin buying power, which must never size anything). `ProposedTrade.notional`
is in the instrument's quote currency; the engine converts to the portfolio's
base currency with the latest FX bar and fails closed when there is none.

Thresholds live in `risk_limits` (portfolio-specific wins over global, newest
wins ties) as `{"pct": X}` / `{"hours": X}` JSON; defaults are in `DEFAULTS`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.knowledge import calendar as mcal
from sova.models import Bar, Entity, Instrument, Lot, Portfolio, RiskLimit, Strategy
from sova.providers.base import LiveTradingLockedError
from sova.risk.allocation import (
    DEPLOYABLE_STATUSES,
    Allocator,
    FxCache,
    Valuation,
    latest_bar,
    mark_positions,
    portfolio_cash,
    recent_bars,
    strategy_pnl,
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

    def as_json(self) -> dict[str, Any]:
        return {"check": self.check, "passed": self.passed, "detail": self.detail}


@dataclass
class ProposedTrade:
    """`notional` is in the instrument's quote currency (quantity × price when both are
    given); the engine converts to the portfolio base currency for every capital-relative
    check. Fields after `mode` are optional so Phase-0 callers keep working."""

    portfolio_id: Any
    symbol: str
    side: str
    notional: Decimal
    mode: str = "paper"
    strategy_id: Any | None = None
    instrument_id: Any | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None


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
        self, proposal: ProposedTrade, now: datetime | None = None
    ) -> tuple[bool, list[RiskCheckResult]]:
        results = self.evaluate(proposal, now)
        return all(r.passed for r in results), results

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
        fx = FxCache(self._session, portfolio.base_currency) if portfolio is not None else None
        rate, rate_note = (None, "portfolio not found")
        if fx is not None and instrument is not None:
            rate, rate_note = fx.rate(instrument.currency)
        elif fx is not None:
            rate_note = "instrument not found"
        notional_base = Decimal(proposal.notional) * rate if rate is not None else None
        valuations = mark_positions(self._session, portfolio, fx) if portfolio is not None else []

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
        cash, note = portfolio_cash(self._session, ctx.portfolio, ctx.fx)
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
        check = "liquidity"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.instrument is None:
            return RiskCheckResult(
                check, False, f"instrument not found for symbol {ctx.proposal.symbol!r}"
            )
        bars = recent_bars(self._session, ctx.instrument.id, LIQUIDITY_ADV_WINDOW)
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
        check = "daily_loss_breaker"
        if ctx.portfolio is None:
            return RiskCheckResult(check, False, "portfolio not found")
        if ctx.capital <= 0:
            return RiskCheckResult(check, False, "portfolio has no capital configured")
        today = ctx.now.astimezone(UTC).date()
        lots = (
            self._session.execute(select(Lot).where(Lot.portfolio_id == ctx.portfolio.id))
            .scalars()
            .all()
        )
        realized = ZERO
        unrealized = ZERO
        for lot in lots:
            inst = self._session.get(Instrument, lot.instrument_id)
            rate, note = ctx.fx.rate(inst.currency)
            if rate is None:
                return RiskCheckResult(check, False, f"cannot value {inst.symbol}: {note}")
            if lot.closed_at is not None and lot.closed_at.astimezone(UTC).date() == today:
                realized += (lot.realized_pnl or ZERO) * rate
            if lot.quantity_remaining <= 0:
                continue
            bars = recent_bars(self._session, inst.id, 2)
            if not bars:
                continue  # no mark newer than the fill: no information since the lot opened
            latest = bars[0]
            opened_day = lot.opened_at.astimezone(UTC).date()
            bar_day = latest.ts.astimezone(UTC).date()
            if bar_day < opened_day or bar_day < today:
                continue  # nothing priced today
            if opened_day == today:
                ref = lot.cost_basis_per_unit
            else:
                if len(bars) < 2:
                    return RiskCheckResult(
                        check, False, f"no previous close for {inst.symbol} to compute today's P&L"
                    )
                ref = bars[1].close
            unrealized += lot.quantity_remaining * (latest.close - ref) * rate
        pnl = realized + unrealized
        loss_pct = -pnl / ctx.capital * HUNDRED if pnl < 0 else ZERO
        limit_pct = self._limit(ctx.portfolio.id, "daily_loss_breaker_pct")
        tripped = loss_pct > limit_pct
        detail = (
            f"today's P&L {pnl:+.2f} (realized {realized:+.2f}, unrealized {unrealized:+.2f}) "
            f"= {-loss_pct:.2f}% of capital; breaker at -{limit_pct}%"
        )
        if tripped and ctx.proposal.side == "buy":
            return RiskCheckResult(check, False, detail + " -> TRIPPED: no new buys this session")
        if tripped:
            return RiskCheckResult(check, True, detail + " -> tripped, but sells may reduce risk")
        return RiskCheckResult(check, True, detail)

    def _check_strategy_loss_limit(self, ctx: _Context) -> RiskCheckResult:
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
        realized, unrealized, note = strategy_pnl(
            self._session, ctx.portfolio, ctx.strategy.id, ctx.valuations, ctx.fx
        )
        if realized is None or unrealized is None:
            return RiskCheckResult(check, False, f"strategy P&L unknown: {note}")
        pnl = realized + unrealized
        denominator = Decimal(alloc.target_pct) / HUNDRED * ctx.capital
        if denominator <= 0:
            denominator = ctx.capital
        loss_pct = -pnl / denominator * HUNDRED if pnl < 0 else ZERO
        limit = Decimal(alloc.loss_limit_pct)
        detail = (
            f"strategy P&L {pnl:+.2f} = {-loss_pct:.2f}% of its {denominator:.2f} bucket; "
            f"loss limit {limit}%"
        )
        if loss_pct <= limit:
            return RiskCheckResult(check, True, detail)
        if ctx.strategy.status != "paused":
            before = ctx.strategy.status
            ctx.strategy.status = "paused"
            self._session.flush()
            audit.record(
                self._session,
                actor_kind="risk_engine",
                actor_id=ACTOR_ID,
                action="strategy.paused",
                object_type="strategy",
                object_id=str(ctx.strategy.id),
                before={"status": before},
                after={"status": "paused", "loss_pct": str(loss_pct), "loss_limit_pct": str(limit)},
                context={"portfolio_id": str(ctx.portfolio.id)},
            )
            detail += f" -> BREACHED: strategy {ctx.strategy.key} paused"
        else:
            detail += " -> breached; strategy already paused"
        return RiskCheckResult(check, False, detail)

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
        bar = latest_bar(self._session, ctx.instrument.id, timeframe=None)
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
