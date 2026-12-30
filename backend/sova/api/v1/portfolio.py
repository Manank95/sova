"""The portfolio views: summary, positions, exposure against the risk caps, allocations,
the treemap, and an instrument with our fills on its bars (P5 plan §6.3, §7.3).

Read-only. Every number is the ledger's (`sova.execution.portfolio`), the allocator's
(`sova.risk.allocation`) or the risk engine's (`sova.risk.engine`): this module groups and
labels, it does not value. A position is marked once per request and that one marking
feeds the valuation, the groups and the weights, so a page is self-consistent.

How a foreign holding reads (§7.3): price, cost, fees and the price return are in the
instrument's currency, because that is what the trade was; value and anything summed
across the book are in the base currency at the latest FX bar. There is no FX-effect
P&L column: the ledger restates every flow at today's rate (constant-currency, B13),
so a split of the P&L into "price" and "currency" would be invented.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1.access import (
    Principal,
    free_text,
    ledger_text,
    money,
    price,
    qty,
    visible_before,
)
from sova.api.v1.desk import TRADING_STATUSES, _benchmark, strategies_trading
from sova.api.v1.rows import venue
from sova.api.v1.schemas import (
    AllocationChange,
    AllocationRow,
    AllocationsOut,
    BarOut,
    BarsOut,
    CurrencyExposure,
    ExposureBar,
    ExposureOut,
    FillMarker,
    InstrumentDetail,
    InstrumentHolding,
    InstrumentRef,
    PortfolioSummary,
    PositionGroup,
    PositionRow,
    PositionsOut,
    StrategyAllocation,
    TreemapNode,
)
from sova.execution import portfolio as ledger
from sova.knowledge import calendar
from sova.models import (
    Allocation,
    Bar,
    Decision,
    Entity,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    Prediction,
    Signal,
    Strategy,
)
from sova.models.markets import fund_known
from sova.risk.allocation import Allocator, TargetRow

ZERO = Decimal("0")
HUNDRED = Decimal("100")
MANUAL = "manual"  # positions with no strategy: the owner's own bucket
BAR_RANGES = {
    "1d": {"1m": 30, "3m": 91, "6m": 182, "1y": 365, "all": None},
    "5m": {"1d": 1, "5d": 5, "1m": 30},
}
BAR_DEFAULT = {"1d": "6m", "5m": "5d"}
MAX_BARS = 5000
FX_Q = Decimal("0.0000000001")


def _pct(part: Decimal | None, whole: Decimal | None) -> float | None:
    if part is None or not whole:
        return None
    return round(float(part / whole * 100), 2) + 0.0  # + 0.0: never "-0.0"


def _f(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


@dataclass
class Book:
    """One marking of the portfolio, shared by everything a request shows."""

    portfolio: Portfolio
    now: datetime
    marks: list[ledger.PositionMark]
    val: ledger.Valuation

    @property
    def equity(self) -> Decimal:
        return self.val.equity

    @property
    def base(self) -> str:
        return self.portfolio.base_currency


def book(session: Session, portfolio: Portfolio, now: datetime | None = None) -> Book:
    """Raises FxRateMissing / LedgerError when the book cannot be valued (handlers answer
    503): a foreign position is never shown as if it were base-currency money."""
    now = now or datetime.now(UTC)
    marks = ledger.mark_positions(session, portfolio, now)
    return Book(portfolio, now, marks, ledger.valuation(session, portfolio, now, marks=marks))


def market_of(inst: Instrument) -> str:
    return calendar.market_for(inst.symbol, inst.asset_class, inst.exchange or "")


class SharedAllocator(Allocator):
    """The allocator, reading what it needs once per request. `target_report` looks up
    the instrument of every closed lot one by one and loads the whole calibration table;
    here the instruments and strategies are fetched in two queries first (the session's
    identity map then answers each lookup) and the calibration table is kept, so a page
    that also shows call statistics does not load it twice. No formula changes."""

    def __init__(self, session: Session, portfolio: Portfolio, cutoff: datetime | None = None):
        super().__init__(session)
        self._calibration: dict[str, dict[str, Any]] | None = None
        # The caller's plan delay (`access.visible_before`): what `call_stats` SHOWS
        # stops there. The allocator's own arithmetic keeps reading the live table.
        self._cutoff = cutoff
        self._shown: dict[str, dict[str, Any]] | None = None
        # Held on the instance: the identity map only keeps objects something refers to.
        self._warm = [
            *session.execute(
                select(Instrument).where(
                    Instrument.id.in_(
                        select(Lot.instrument_id).where(
                            Lot.portfolio_id == portfolio.id, Lot.closed_at.is_not(None)
                        )
                    )
                )
            ).scalars(),
            *session.execute(select(Strategy)).scalars(),
        ]

    def _calibration_by_key(self) -> dict[str, dict[str, Any]]:
        if self._calibration is None:
            self._calibration = super()._calibration_by_key()
        return self._calibration

    def call_stats(self, strategy_key: str) -> dict[str, Any] | None:
        """One strategy's row of `calibration_table(group_by="strategy", mode="live")`,
        as of the caller's cutoff when their plan is delayed."""
        if self._cutoff is None:
            return self._calibration_by_key().get(strategy_key)
        if self._shown is None:
            from sova.intelligence.scorer import calibration_table

            self._shown = {
                r["strategy"]: r
                for r in calibration_table(
                    self._session, group_by="strategy", mode="live", as_of=self._cutoff
                )
                if r["strategy"]
            }
        return self._shown.get(strategy_key)


# ------------------------------------------------------------------------- positions
def _open_lot_facts(session: Session, portfolio: Portfolio) -> dict[tuple, tuple]:
    """(strategy id, instrument id) -> (first open lot's date, buy fees on the units still
    held, instrument currency). A partly closed lot keeps the share of its fee that
    belongs to the units left."""
    out: dict[tuple, tuple] = {}
    for lot in session.execute(
        select(Lot).where(Lot.portfolio_id == portfolio.id, Lot.quantity_remaining > 0)
    ).scalars():
        key = (lot.strategy_id, lot.instrument_id)
        opened, fees = out.get(key, (lot.opened_at, ZERO))
        try:
            fee = Decimal(str((lot.close_detail or {}).get("open_fee") or 0))
        except ArithmeticError:
            fee = ZERO
        share = Decimal(lot.quantity_remaining) / Decimal(lot.quantity) if lot.quantity else ZERO
        out[key] = (min(opened, lot.opened_at), fees + fee * share)
    return out


def _open_calls(session: Session, portfolio: Portfolio) -> dict[tuple, tuple]:
    """(strategy id, instrument id) -> (calls behind the open lots, the next one's end, the
    last one's end). Rows of a strategy that buys without calls are absent."""
    rows = session.execute(
        select(
            Lot.strategy_id,
            Lot.instrument_id,
            func.count(func.distinct(Prediction.id)),
            func.min(Prediction.horizon_end),
            func.max(Prediction.horizon_end),
        )
        .join(Fill, Fill.id == Lot.open_fill_id)
        .join(Order, Order.id == Fill.order_id)
        .join(Decision, Decision.id == Order.decision_id)
        .join(Signal, Signal.id == Decision.signal_id)
        .join(Prediction, Prediction.id == Signal.prediction_id)
        .where(Lot.portfolio_id == portfolio.id, Lot.quantity_remaining > 0)
        .group_by(Lot.strategy_id, Lot.instrument_id)
    ).all()
    return {(sid, iid): tuple(rest) for sid, iid, *rest in rows}


def position_row(
    p: Principal, m: ledger.PositionMark, equity: Decimal, base: str, facts: dict, calls: dict
) -> PositionRow:
    inst = m.instrument
    n, ends, last = calls.get((m.position.strategy_id, inst.id), (0, None, None))
    opened, fees = facts.get((m.position.strategy_id, inst.id), (None, ZERO))
    return PositionRow(
        id=str(m.position.id),
        symbol=inst.symbol,
        name=inst.name,
        exchange=inst.exchange,
        **venue(inst),
        asset_class=inst.asset_class,
        currency=m.currency,
        strategy=m.strategy_key,
        quantity=qty(p, m.quantity),
        avg_cost=price(m.avg_cost, m.currency),
        mark=price(m.mark, m.currency),
        mark_at=m.mark_ts,
        mark_source=m.mark_source,
        value=money(p, m.value_ccy, m.currency),
        value_base=money(p, m.value_base, base),
        unrealized=money(p, m.unrealized_ccy, m.currency),
        unrealized_base=money(p, m.unrealized_base, base),
        return_pct=_pct(m.unrealized_ccy, m.cost_ccy),
        weight_pct=_pct(m.value_base, equity),
        fx_rate=format(m.fx.quantize(FX_Q).normalize(), "f") if m.fx is not None else None,
        fx_note=m.fx_note,
        opened_at=opened,
        calls=n,
        call_ends_at=ends,
        last_call_ends_at=last,
        fees=money(p, fees, m.currency),
    )


GROUP_KEYS: dict[str, Callable[[ledger.PositionMark], str]] = {
    "strategy": lambda m: m.strategy_key or MANUAL,
    "market": lambda m: market_of(m.instrument),
    "currency": lambda m: m.currency,
    "none": lambda m: "all",
}


def positions(
    session: Session,
    p: Principal,
    portfolio: Portfolio,
    group: str = "strategy",
    strategy_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> PositionsOut:
    if group not in GROUP_KEYS:
        raise HTTPException(status_code=400, detail="group must be strategy, market or currency")
    b = book(session, portfolio, now)
    base = b.base
    marks = [m for m in b.marks if strategy_id is None or m.position.strategy_id == strategy_id]
    facts = _open_lot_facts(session, portfolio)
    calls = _open_calls(session, portfolio) if p.can_see("calls") else {}
    grouped: dict[str, list[ledger.PositionMark]] = {}
    for m in marks:
        grouped.setdefault(GROUP_KEYS[group](m), []).append(m)
    groups = []
    for key, rows in sorted(grouped.items()):
        value = sum((m.value_base for m in rows), ZERO)
        unrealized = sum((m.unrealized_base for m in rows), ZERO)
        currencies = {m.currency for m in rows}
        one = currencies.pop() if len(currencies) == 1 else None
        groups.append(
            PositionGroup(
                key=key,
                label=key,
                count=len(rows),
                value_base=money(p, value, base),
                unrealized_base=money(p, unrealized, base),
                weight_pct=_pct(value, b.equity),
                currency=one,
                value=money(p, sum((m.value_ccy for m in rows), ZERO), one) if one else None,
                unrealized=money(p, sum((m.unrealized_ccy for m in rows), ZERO), one)
                if one
                else None,
                rows=[
                    position_row(p, m, b.equity, base, facts, calls)
                    for m in sorted(rows, key=lambda m: -(m.value_base or ZERO))
                ],
            )
        )
    groups.sort(key=lambda g: -(g.weight_pct or 0))
    notes = []
    if b.val.unpriced:
        notes.append("carried at cost, no price bar: " + ", ".join(sorted(set(b.val.unpriced))))
    foreign = sorted({m.currency for m in marks if m.currency != base})
    if foreign:
        notes.append(
            f"{', '.join(foreign)} holdings are restated in {base} at the latest FX bar; the "
            "ledger is constant-currency, so there is no separate FX P&L"
        )
    return PositionsOut(
        as_of=b.now,
        base_currency=base,
        group=group,
        groups=groups,
        count=len(marks),
        value_base=money(p, sum((m.value_base for m in marks), ZERO), base),
        unrealized_base=money(p, sum((m.unrealized_base for m in marks), ZERO), base),
        equity=money(p, b.equity, base),
        notes=notes,
    )


# --------------------------------------------------------------------------- summary
def summary(
    session: Session, p: Principal, portfolio: Portfolio, now: datetime | None = None
) -> PortfolioSummary:
    b = book(session, portfolio, now)
    base, now = b.base, b.now
    see_positions = p.can_see("positions")
    notes: list[str] = []
    if b.val.unpriced and see_positions:
        notes.append("carried at cost, no price bar: " + ", ".join(sorted(set(b.val.unpriced))))
    day_total: Decimal | None = None
    try:
        day_total = ledger.daily_pnl(session, portfolio, now).total
    except ledger.LedgerError as exc:
        notes.append(f"day P&L unavailable: {ledger_text(p, exc)}")
    realized = unrealized = fees = ZERO
    owners = set(
        session.execute(
            select(Order.strategy_id).where(Order.portfolio_id == portfolio.id).distinct()
        ).scalars()
    )
    for sid in owners:
        pnl = ledger.strategy_pnl(session, portfolio, sid, now, marks=b.marks)
        realized, unrealized, fees = (
            realized + pnl.realized,
            unrealized + pnl.unrealized,
            fees + pnl.buy_fees,
        )
    initial = Decimal(portfolio.initial_capital)
    reserve = Decimal(portfolio.reserved_capital)
    gross = Decimal(b.val.exposure.get("gross", "0"))
    total = b.equity - initial
    previous = b.equity - day_total if day_total is not None else None
    by_currency = [
        CurrencyExposure(
            currency=ccy,
            exposure=money(p, row["exposure_ccy"], ccy),
            exposure_base=money(p, row["exposure_base"], base),
            pct=_pct(Decimal(row["exposure_base"]), b.equity),
            fx_rate=row.get("fx_rate"),
            fx_note=row.get("fx_note", ""),
        )
        for ccy, row in (b.val.exposure.get("by_currency") or {}).items()
    ]
    return PortfolioSummary(
        as_of=now,
        portfolio=portfolio.name,
        base_currency=base,
        equity=money(p, b.equity, base),
        cash=money(p, b.val.cash, base),
        cash_free=money(p, max(b.val.cash - reserve, ZERO), base),
        reserve=money(p, reserve, base),
        initial_capital=money(p, initial, base),
        deployable=money(p, b.equity - reserve, base),
        deployed=money(p, gross, base),
        deployed_pct=_pct(gross, b.equity),
        reserve_pct=_pct(reserve, b.equity),
        budget_pct=_f(Allocator(session).budget_pct(portfolio, now, b.equity)),
        day_pnl=money(p, day_total, base),
        day_pnl_pct=_pct(day_total, previous),
        total_pnl=money(p, total, base),
        total_return_pct=_pct(total, initial),
        realized=money(p, realized, base),
        unrealized=money(p, unrealized, base),
        fees=money(p, fees, base),
        positions_open=len(b.marks) if see_positions else None,
        strategies_trading=strategies_trading(session, portfolio),
        by_currency=by_currency,
        benchmark=_benchmark(session, portfolio.created_at, now),
        notes=notes,
    )


# -------------------------------------------------------------------------- exposure
def _limit_pct(engine, portfolio: Portfolio, key: str) -> float:
    return float(engine._limit(portfolio.id, key))


def _bar(
    p: Principal,
    b: Book,
    key: str,
    label: str,
    exposure: Decimal,
    cap_pct: float | None = None,
    cap_key: str | None = None,
    cap_basis: str | None = None,
    detail: str = "",
    ref: dict[str, str] | None = None,
) -> ExposureBar:
    capital = Decimal(b.portfolio.initial_capital)
    of_equity, of_capital = _pct(exposure, b.equity), _pct(exposure, capital)
    measured = of_capital if cap_basis == "capital" else of_equity
    return ExposureBar(
        key=key,
        label=label,
        exposure=money(p, exposure, b.base),
        pct=of_equity,
        pct_of_capital=of_capital,
        cap_pct=cap_pct,
        cap_key=cap_key,
        cap_basis=cap_basis if cap_pct is not None else None,
        over=bool(cap_pct is not None and measured is not None and measured > cap_pct),
        detail=detail,
        ref=ref,
    )


def news_theme_bars(
    session: Session, p: Principal, b: Book, engine
) -> list[tuple[Any, Any, ExposureBar, bool]]:
    """(the engine's row, the row as the cap counts it, its bar, may the caller see the
    theme) for every ACTIVE intelligence theme: the `news_theme_exposure` risk check's
    own figures (`RiskEngine.news_theme_exposures`, calls only unless
    `news_theme_count_affected` is on) against its own cap. The exposure view lists the
    non-zero ones; the themes page reads the same bar per theme, so the two can never
    disagree.

    Under a plan delay (`access.visible_before`) a theme created after the caller's
    cutoff is marked not visible (the exposure view folds its money into "Other"), and
    a theme analysed after it is labelled with the title the caller may read."""
    from sova.api.v1.calls import theme_titles

    cap = _limit_pct(engine, b.portfolio, "news_theme_exposure_pct")
    count_affected = engine._limit(b.portfolio.id, "news_theme_count_affected") > 0
    cutoff = visible_before(p, b.now)
    rows = engine.news_theme_exposures(b.portfolio, b.now, valuations=b.marks)
    titles = theme_titles(
        session, [(r.theme.id, r.theme.title, r.theme.last_analysed_at) for r in rows], cutoff
    )
    out = []
    for row in rows:
        counted = row if count_affected else row.calls_only()
        bar = _bar(
            p,
            b,
            f"news:{row.theme.id}",
            titles[row.theme.id],
            counted.total,
            cap_pct=cap,
            cap_key="news_theme_exposure_pct",
            cap_basis="capital",
            detail="held and pending buys tied to this theme's calls"
            + (" and its affected list" if count_affected else ""),
            ref={"kind": "theme", "id": str(row.theme.id)},
        )
        seen = cutoff is None or row.theme.created_at <= cutoff
        out.append((row, counted, bar, seen))
    return out


def exposure(
    session: Session,
    p: Principal,
    portfolio: Portfolio,
    by: str = "strategy",
    now: datetime | None = None,
) -> ExposureOut:
    """Gross exposure per bucket beside the cap the risk engine enforces on it. The
    engine's caps are a % of INITIAL capital (`cap_basis: capital`); a strategy's bucket
    is a % of current equity (`cap_basis: equity`)."""
    from sova.risk.engine import RiskEngine, themes_for

    b = book(session, portfolio, now)
    engine = RiskEngine(session)
    bars: list[ExposureBar] = []
    notes: list[str] = []
    sums: dict[str, Decimal] = {}
    if by == "strategy":
        for m in b.marks:
            sums[m.strategy_key or MANUAL] = sums.get(m.strategy_key or MANUAL, ZERO) + (
                m.exposure_base
            )
        allocator = SharedAllocator(session, portfolio)
        report = {r.strategy_key: r for r in allocator.target_report(portfolio, b.now, b.equity)}
        for key in sorted(set(sums) | {k for k, r in report.items() if not r.virtual}):
            row = report.get(key)
            bars.append(
                _bar(
                    p,
                    b,
                    key,
                    key,
                    sums.get(key, ZERO),
                    cap_pct=float(row.deployable_pct) if row is not None else None,
                    cap_key="allocation" if row is not None else None,
                    cap_basis="equity",
                    detail="effective bucket (target, tilt, bounds, reserve)" if row else "",
                    ref={"kind": "strategy", "id": key} if key != MANUAL else None,
                )
            )
    elif by == "market":
        for m in b.marks:
            key = market_of(m.instrument)
            sums[key] = sums.get(key, ZERO) + m.exposure_base
        bars = [_bar(p, b, k, k, v) for k, v in sums.items()]
        notes.append("no risk cap is defined per market")
    elif by == "currency":
        cap = _limit_pct(engine, portfolio, "currency_exposure_pct")
        for m in b.marks:
            sums[m.currency] = sums.get(m.currency, ZERO) + m.exposure_base
        for ccy, value in sums.items():
            foreign = ccy != b.base
            bars.append(
                _bar(
                    p,
                    b,
                    ccy,
                    ccy,
                    value,
                    cap_pct=cap if foreign else None,
                    cap_key="currency_exposure_pct" if foreign else None,
                    cap_basis="capital",
                    detail="" if foreign else "base currency: not capped",
                )
            )
    elif by == "instrument":
        if not p.can_see("positions"):  # one bar per holding IS the positions list
            raise HTTPException(
                status_code=403,
                detail="exposure by instrument names every holding: it needs the "
                "'positions' section",
            )
        cap = _limit_pct(engine, portfolio, "instrument_exposure_pct")
        labels: dict[str, str] = {}
        for m in b.marks:
            key = str(m.instrument.id)
            sums[key] = sums.get(key, ZERO) + m.exposure_base
            labels[key] = m.instrument.symbol
        bars = [
            _bar(
                p,
                b,
                key,
                labels[key],
                value,
                cap_pct=cap,
                cap_key="instrument_exposure_pct",
                cap_basis="capital",
                detail="across strategies",
                ref={"kind": "instrument", "id": key},
            )
            for key, value in sums.items()
        ]
    elif by == "theme":
        cap = _limit_pct(engine, portfolio, "theme_exposure_pct")
        entities = {
            e.id: e
            for e in session.execute(
                select(Entity).where(
                    Entity.id.in_(
                        [m.instrument.entity_id for m in b.marks if m.instrument.entity_id]
                    )
                )
            ).scalars()
        }
        # `entity:company:<name>` and `instrument:<symbol>` name a holding; a news theme
        # is intelligence. Without the section that covers them they are not listed: their
        # exposure is added into one "other" bar so the picture is not understated.
        see_positions, see_themes = p.can_see("positions"), p.can_see("themes")
        other = ZERO
        for m in b.marks:
            for theme in themes_for(m.instrument, entities.get(m.instrument.entity_id)):
                if not see_positions and theme.startswith(("entity:", "instrument:")):
                    other += m.exposure_base
                    continue
                sums[theme] = sums.get(theme, ZERO) + m.exposure_base
        bars = [
            _bar(
                p,
                b,
                key,
                key,
                value,
                cap_pct=cap,
                cap_key="theme_exposure_pct",
                cap_basis="capital",
                detail="sector, tag or asset-class concentration",
            )
            for key, value in sums.items()
        ]
        for row, counted, bar, seen in news_theme_bars(session, p, b, engine):
            if not counted.total and not row.total:
                continue
            if not see_themes or not seen:  # no section, or newer than the plan's delay
                other += counted.total
                continue
            bars.append(bar)
        if other:
            bars.append(
                _bar(p, b, "other", "Other (not shown)", other, detail="themes not listed here")
            )
            hidden = [
                name
                for name, seen in (("positions", see_positions), ("themes", see_themes))
                if not seen
            ]
            notes.append(
                "themes that name a holding or an intelligence theme are summed into "
                f"'Other': they need the section(s) {', '.join(hidden)}"
            )
        notes.append(
            "a position can count toward several themes, so the bars do not add up to the book"
        )
    else:
        raise HTTPException(
            status_code=400, detail="by must be strategy, market, currency, theme or instrument"
        )
    bars.sort(key=lambda x: -(x.pct or 0))
    return ExposureOut(as_of=b.now, by=by, base_currency=b.base, bars=bars, notes=notes)


# ----------------------------------------------------------------------- allocations
def allocation_out(
    p: Principal,
    b: Book,
    row: TargetRow,
    current: Allocation | None,
    base_row: Allocation | None,
    used: Decimal,
) -> StrategyAllocation:
    bucket = row.deployable_pct / HUNDRED * b.equity
    limits = base_row or current
    return StrategyAllocation(
        target_pct=float(row.base_pct),
        min_pct=_f(row.min_pct),
        max_pct=_f(row.max_pct),
        tilt_pts=float(row.tilt_pts),
        effective_pct=float(row.effective_pct),
        deployable_pct=float(row.deployable_pct),
        used_pct=_pct(used, b.equity),
        used_of_bucket_pct=_pct(used, bucket),
        loss_limit_pct=_f(limits.loss_limit_pct) if limits is not None else None,
        profit_limit_pct=_f(limits.profit_limit_pct) if limits is not None else None,
        bucket=money(p, bucket, b.base),
        used=money(p, used, b.base),
        virtual=row.virtual,
        locked=row.locked,
        rationale=free_text(p, row.rationale),
    )


def allocation_view(
    session: Session, p: Principal, b: Book, allocator: Allocator | None = None
) -> dict[uuid.UUID, tuple[StrategyAllocation, Allocation]]:
    """strategy id -> (the allocator's view of its bucket, the owner's base row)."""
    allocator = allocator or SharedAllocator(session, b.portfolio)
    current = allocator.current_rows(b.portfolio, b.now)
    rows_all = allocator._rows(b.portfolio.id, b.now)
    used: dict[Any, Decimal] = {}
    for m in b.marks:
        sid = m.position.strategy_id
        used[sid] = used.get(sid, ZERO) + m.exposure_base
    out = {}
    for row in allocator.target_report(b.portfolio, b.now, b.equity):
        cur = current.get(row.strategy_id)
        base_row = allocator._base_row(row.strategy_id, rows_all) or cur
        out[row.strategy_id] = (
            allocation_out(p, b, row, cur, base_row, used.get(row.strategy_id, ZERO)),
            base_row,
        )
    return out


def allocations(
    session: Session, p: Principal, portfolio: Portfolio, now: datetime | None = None
) -> AllocationsOut:
    b = book(session, portfolio, now)
    view = allocation_view(session, p, b)
    strategies = {
        s.id: s
        for s in session.execute(select(Strategy).where(Strategy.id.in_(list(view)))).scalars()
    }
    rows = []
    for sid, (alloc, base_row) in view.items():
        s = strategies.get(sid)
        if s is None:
            continue
        rows.append(
            AllocationRow(
                strategy=s.key,
                name=s.name,
                status=s.status,
                allocation=alloc,
                set_by=(base_row.set_by_id or base_row.set_by_kind) if base_row else None,
                set_at=base_row.effective_from if base_row else None,
            )
        )
    rank = {"live": 0, "paper": 0, "paused": 1}
    rows.sort(key=lambda r: (rank.get(r.status, 2), -r.allocation.target_pct, r.strategy))
    reserve = Decimal(portfolio.reserved_capital)
    budget = Allocator(session).budget_pct(portfolio, b.now, b.equity)
    targets = sum(r.allocation.target_pct for r in rows if r.status in TRADING_STATUSES)
    notes = []
    if targets > float(budget):
        notes.append(
            f"owner targets of the trading strategies sum to {targets:.1f}% but only "
            f"{float(budget):.1f}% is outside the reserve: every bucket is scaled down pro rata"
        )
    return AllocationsOut(
        as_of=b.now,
        base_currency=b.base,
        equity=money(p, b.equity, b.base),
        reserve=money(p, reserve, b.base),
        reserve_pct=_pct(reserve, b.equity),
        budget_pct=float(budget),
        targets_sum_pct=round(targets, 3),
        rows=rows,
        notes=notes,
    )


def allocations_history(
    session: Session, p: Principal, portfolio: Portfolio, limit: int = 100
) -> list[AllocationChange]:
    now = datetime.now(UTC)
    rows = session.execute(
        select(Allocation, Strategy.key)
        .outerjoin(Strategy, Strategy.id == Allocation.strategy_id)
        .where(Allocation.portfolio_id == portfolio.id)
        .order_by(Allocation.effective_from.desc(), Allocation.id)
        .limit(max(1, min(limit, 500)))
    ).all()
    return [
        AllocationChange(
            id=str(a.id),
            strategy=key,
            target_pct=float(a.target_pct),
            min_pct=_f(a.min_pct),
            max_pct=_f(a.max_pct),
            loss_limit_pct=_f(a.loss_limit_pct),
            profit_limit_pct=_f(a.profit_limit_pct),
            set_by_kind=a.set_by_kind,
            set_by=a.set_by_id,
            rationale=free_text(p, a.rationale),
            effective_from=a.effective_from,
            effective_to=a.effective_to,
            in_force=a.effective_from <= now and (a.effective_to is None or a.effective_to > now),
        )
        for a, key in rows
    ]


# --------------------------------------------------------------------------- treemap
def treemap(
    session: Session, p: Principal, portfolio: Portfolio, now: datetime | None = None
) -> TreemapNode:
    """capital -> strategy -> market -> position, plus the cash outside the reserve and
    the reserve itself, so the leaves add up to equity. Position leaves carry symbols and
    weights; a viewer without the `positions` section gets the tree down to markets."""
    b = book(session, portfolio, now)
    base = b.base
    see_positions = p.can_see("positions")

    def node(kind: str, node_id: str, label: str, value: Decimal, **extra) -> TreemapNode:
        return TreemapNode(
            id=node_id,
            label=label,
            kind=kind,
            weight_pct=_pct(value, b.equity),
            value=money(p, value, base),
            **extra,
        )

    tree: dict[str, dict[str, list[ledger.PositionMark]]] = {}
    for m in b.marks:
        tree.setdefault(m.strategy_key or MANUAL, {}).setdefault(
            market_of(m.instrument), []
        ).append(m)
    children = []
    for key, markets in tree.items():
        market_nodes = []
        for market, rows in markets.items():
            leaves = [
                node(
                    "position",
                    str(m.position.id),
                    m.instrument.symbol,
                    m.value_base,
                    return_pct=_pct(m.unrealized_ccy, m.cost_ccy),
                )
                for m in sorted(rows, key=lambda m: -m.value_base)
            ]
            market_nodes.append(
                node(
                    "market",
                    f"{key}:{market}",
                    market,
                    sum((m.value_base for m in rows), ZERO),
                    children=leaves if see_positions else [],
                )
            )
        market_nodes.sort(key=lambda n: -(n.weight_pct or 0))
        children.append(
            node(
                "strategy",
                key,
                key,
                sum((m.value_base for rows in markets.values() for m in rows), ZERO),
                children=market_nodes,
            )
        )
    children.sort(key=lambda n: -(n.weight_pct or 0))
    reserve = min(Decimal(portfolio.reserved_capital), max(b.val.cash, ZERO))
    children.append(node("cash", "cash", "Free cash (after the reserve)", b.val.cash - reserve))
    children.append(node("reserve", "reserve", "Owner reserve", reserve))
    return node("capital", str(portfolio.id), portfolio.name, b.equity, children=children)


# ----------------------------------------------------------------------- instruments
def _ref(inst: Instrument) -> InstrumentRef:
    return InstrumentRef(
        id=str(inst.id),
        symbol=inst.symbol,
        exchange=inst.exchange,
        name=inst.name,
        asset_class=inst.asset_class,
        currency=inst.currency,
        is_active=inst.is_active,
    )


def resolve_instrument(
    session: Session, symbol: str, exchange: str | None
) -> tuple[Instrument, list[Instrument]]:
    """A symbol is unique only with its exchange (TMPV.NS exists twice). With `exchange`
    the match is exact; without it the active row wins by the ledger's own tie-break and
    the others are returned so the caller can offer them."""
    rows = list(
        session.execute(
            select(Instrument)
            .where(Instrument.symbol == symbol.strip().upper(), fund_known())
            .order_by(Instrument.is_active.desc(), Instrument.exchange.desc())
        ).scalars()
    )
    if not rows:
        rows = list(
            session.execute(
                select(Instrument)
                .where(func.upper(Instrument.symbol) == symbol.strip().upper(), fund_known())
                .order_by(Instrument.is_active.desc(), Instrument.exchange.desc())
            ).scalars()
        )
    if not rows:
        raise HTTPException(status_code=404, detail="no such instrument")
    if exchange is not None:
        match = [r for r in rows if (r.exchange or "").upper() == exchange.strip().upper()]
        if not match:
            raise HTTPException(
                status_code=404,
                detail="no such instrument on that exchange; listed on: "
                + ", ".join(sorted({r.exchange or '""' for r in rows})),
            )
        return match[0], [r for r in rows if r.id != match[0].id]
    return rows[0], rows[1:]


def instrument(
    session: Session,
    p: Principal,
    symbol: str,
    exchange: str | None = None,
    now: datetime | None = None,
) -> InstrumentDetail:
    now = now or datetime.now(UTC)
    inst, others = resolve_instrument(session, symbol, exchange)
    bar = ledger._latest_bar(session, inst.id, now)
    holdings: list[InstrumentHolding] = []
    if p.portfolio_ids:
        from sova.api.v1.access import portfolio_for

        portfolio = portfolio_for(session, p)
        for m in ledger.mark_positions(session, portfolio, now, strict=False):
            if m.instrument.id == inst.id:
                holdings.append(
                    InstrumentHolding(
                        strategy=m.strategy_key,
                        quantity=qty(p, m.quantity),
                        value_base=money(p, m.value_base, portfolio.base_currency),
                        unrealized_base=money(p, m.unrealized_base, portfolio.base_currency),
                    )
                )
    open_calls = None
    if p.can_see("calls"):
        from sova.api.v1.calls import open_calls_clause

        open_calls = session.execute(
            select(func.count())
            .select_from(Prediction)
            .where(Prediction.instrument_id == inst.id, *open_calls_clause(visible_before(p)))
        ).scalar_one()
    return InstrumentDetail(
        **_ref(inst).model_dump(),
        **venue(inst),
        constraints=dict(inst.constraints or {}),
        last_close=price(bar.close, inst.currency) if bar is not None else None,
        last_bar_at=bar.ts if bar is not None else None,
        holdings=holdings,
        open_calls=open_calls,
        alternatives=[_ref(o) for o in others],
    )


def bars(
    session: Session,
    p: Principal,
    symbol: str,
    exchange: str | None = None,
    interval: str = "1d",
    range_key: str | None = None,
    now: datetime | None = None,
) -> BarsOut:
    """Stored bars with our own fills as markers (fills of the caller's portfolios only)."""
    if interval not in BAR_RANGES:
        raise HTTPException(status_code=400, detail="interval must be 1d or 5m")
    range_key = range_key or BAR_DEFAULT[interval]
    if range_key not in BAR_RANGES[interval]:
        raise HTTPException(
            status_code=400,
            detail=f"range for {interval} must be one of {', '.join(BAR_RANGES[interval])}",
        )
    now = now or datetime.now(UTC)
    inst, _ = resolve_instrument(session, symbol, exchange)
    days = BAR_RANGES[interval][range_key]
    since = now - timedelta(days=days) if days is not None else None
    stmt = select(Bar).where(Bar.instrument_id == inst.id, Bar.timeframe == interval, Bar.ts <= now)
    if since is not None:
        stmt = stmt.where(Bar.ts >= since)
    rows = list(session.execute(stmt.order_by(Bar.ts.desc()).limit(MAX_BARS)).scalars())
    rows.reverse()
    notes = []
    if len(rows) == MAX_BARS:
        notes.append(f"only the latest {MAX_BARS} bars of the range are returned")
    if not rows:
        notes.append(f"no {interval} bars are stored for this range")
    markers: list[FillMarker] = []
    if p.portfolio_ids:
        from sova.api.v1.rows import strategy_keys

        keys = strategy_keys(session)
        fills = (
            select(Fill, Order)
            .join(Order, Order.id == Fill.order_id)
            .where(Order.portfolio_id.in_(p.portfolio_ids), Order.instrument_id == inst.id)
        )
        if rows:
            fills = fills.where(Fill.filled_at >= rows[0].ts)
        for f, o in session.execute(fills.order_by(Fill.filled_at)).all():
            markers.append(
                FillMarker(
                    t=f.filled_at,
                    side=o.side,
                    price=float(f.price),
                    quantity=qty(p, f.quantity),
                    strategy=keys.get(o.strategy_id),
                    fill_id=str(f.id),
                    order_id=str(o.id),
                )
            )
    return BarsOut(
        symbol=inst.symbol,
        exchange=inst.exchange,
        **venue(inst),
        currency=inst.currency,
        interval=interval,
        range=range_key,
        bars=[
            BarOut(
                t=r.ts,
                open=float(r.open),
                high=float(r.high),
                low=float(r.low),
                close=float(r.close),
                volume=float(r.volume) if r.volume is not None else None,
            )
            for r in rows
        ],
        markers=markers,
        notes=notes,
    )
