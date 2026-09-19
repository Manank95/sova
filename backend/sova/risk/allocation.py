"""Deterministic allocator and portfolio accounting (design §5 layers 1-4, 6-7; §9).

The allocator never approves trades. It turns the owner's base targets
(`allocations.target_pct`, `set_by_kind='user'`) into *effective* per-strategy
targets: base ± a bounded tilt computed from REALIZED evidence only (Brier from
`calibration_table`, realized-P&L Sharpe vs the cash null, current drawdown,
closed-trade hit rate), clamped to the owner's `[min_pct, max_pct]` and
renormalised so the deployed sum never exceeds `100 − reserve%`. Self-reported
confidence never enters. Its "No" is arithmetic: a proposal outside bounds,
touching the reserve, or summing above the budget is rejected and audited.

Incubating strategies (status not in {paper, live}) keep a *virtual* target:
they appear in the report, but contribute 0 to real deployment (§5 layer 7).

Portfolio accounting lives here too because the risk engine and the allocator
must agree on cash, equity, marks and FX. Accounting assumes long-only lots
(inverse ETFs express bearish views in P3); every helper that cannot value
something in the base currency returns None so callers fail closed.
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.intelligence.scorer import calibration_table
from sova.models import Allocation, Bar, Instrument, Lot, Portfolio, Position, Strategy
from sova.services import audit

log = logging.getLogger(__name__)

ACTOR_ID = "risk.allocator"
DEPLOYABLE_STATUSES = frozenset({"paper", "live"})
MAX_TILT_PTS = Decimal("3")
MIN_SCORED_PREDICTIONS = 10  # Brier needs this many scored predictions to count
MIN_CLOSED_TRADES = 10  # hit rate / drawdown need this many closed lots
MIN_SHARPE_DAYS = 20  # realized-P&L Sharpe needs this many days with a close
SHARPE_WINDOW_DAYS = 90
NULL_SHARPE = 0.0  # cash null baseline until the execution stream's null_baselines land
PCT_Q = Decimal("0.001")  # allocations.*_pct are Numeric(6, 3)
ZERO = Decimal("0")
HUNDRED = Decimal("100")


def _q(x: Decimal) -> Decimal:
    return x.quantize(PCT_Q, rounding=ROUND_HALF_UP)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


# ------------------------------------------------------------------ market data
def latest_bar(session: Session, instrument_id: Any, timeframe: str | None = "1d") -> Bar | None:
    stmt = select(Bar).where(Bar.instrument_id == instrument_id)
    if timeframe:
        stmt = stmt.where(Bar.timeframe == timeframe)
    return session.execute(stmt.order_by(Bar.ts.desc()).limit(1)).scalar_one_or_none()


def recent_bars(session: Session, instrument_id: Any, n: int, timeframe: str = "1d") -> list[Bar]:
    """Newest first."""
    return list(
        session.execute(
            select(Bar)
            .where(Bar.instrument_id == instrument_id, Bar.timeframe == timeframe)
            .order_by(Bar.ts.desc())
            .limit(n)
        )
        .scalars()
        .all()
    )


def _fx_instrument(session: Session, symbol: str) -> Instrument | None:
    return session.execute(
        select(Instrument)
        .where(Instrument.symbol == symbol, Instrument.is_active.is_(True))
        .order_by(Instrument.exchange.desc())
        .limit(1)
    ).scalar_one_or_none()


def usd_per_unit(session: Session, ccy: str) -> tuple[Decimal, str] | None:
    """USD value of one unit of `ccy` from the latest FX bar. Accepts either quoting
    convention (`EURUSD=X` = USD per EUR; `USDINR=X` = INR per USD). None if no bar."""
    if ccy == "USD":
        return Decimal("1"), "USD"
    for symbol, invert in ((f"{ccy}USD=X", False), (f"USD{ccy}=X", True)):
        inst = _fx_instrument(session, symbol)
        if inst is None:
            continue
        bar = latest_bar(session, inst.id)
        if bar is None or bar.close <= 0:
            continue
        rate = (Decimal("1") / bar.close) if invert else bar.close
        return rate, f"{symbol}@{bar.ts.date().isoformat()}"
    return None


def fx_rate(session: Session, ccy: str, base: str) -> tuple[Decimal | None, str]:
    """Multiplier turning an amount in `ccy` into `base`. (None, reason) when a required
    FX bar is missing - callers must fail closed, never assume parity."""
    if ccy == base:
        return Decimal("1"), "same currency"
    num = usd_per_unit(session, ccy)
    if num is None:
        return None, f"no FX bar for {ccy} (need {ccy}USD=X or USD{ccy}=X)"
    den = usd_per_unit(session, base)
    if den is None:
        return None, f"no FX bar for base currency {base} (need {base}USD=X or USD{base}=X)"
    note = num[1] if base == "USD" else f"{num[1]} via {den[1]}"
    return num[0] / den[0], note


class FxCache:
    """Per-evaluation memo so one proposal does not re-query the same FX pair."""

    def __init__(self, session: Session, base: str):
        self._session, self._base = session, base
        self._memo: dict[str, tuple[Decimal | None, str]] = {}

    def rate(self, ccy: str) -> tuple[Decimal | None, str]:
        if ccy not in self._memo:
            self._memo[ccy] = fx_rate(self._session, ccy, self._base)
        return self._memo[ccy]


# ------------------------------------------------------------------- valuation
@dataclass
class Valuation:
    """One position marked to the latest daily close (or at cost when no bar exists;
    `mark_ts` is None in that case so callers can decide how strict to be)."""

    position: Position
    instrument: Instrument
    quantity: Decimal
    mark: Decimal
    mark_ts: datetime | None
    fx: Decimal | None
    fx_note: str

    @property
    def exposure_ccy(self) -> Decimal:
        return abs(self.quantity) * self.mark

    @property
    def exposure_base(self) -> Decimal | None:
        return None if self.fx is None else self.exposure_ccy * self.fx

    @property
    def value_base(self) -> Decimal | None:
        return None if self.fx is None else self.quantity * self.mark * self.fx

    @property
    def unrealized_base(self) -> Decimal | None:
        if self.fx is None:
            return None
        return self.quantity * (self.mark - self.position.avg_cost) * self.fx


def mark_positions(
    session: Session, portfolio: Portfolio, fx: FxCache | None = None
) -> list[Valuation]:
    fx = fx or FxCache(session, portfolio.base_currency)
    rows = (
        session.execute(
            select(Position).where(Position.portfolio_id == portfolio.id, Position.quantity != 0)
        )
        .scalars()
        .all()
    )
    out: list[Valuation] = []
    for pos in rows:
        inst = session.get(Instrument, pos.instrument_id)
        if inst is None:  # FK guarantees this cannot happen; be defensive anyway
            continue
        bar = latest_bar(session, inst.id)
        rate, note = fx.rate(inst.currency)
        out.append(
            Valuation(
                position=pos,
                instrument=inst,
                quantity=pos.quantity,
                mark=bar.close if bar is not None else pos.avg_cost,
                mark_ts=bar.ts if bar is not None else None,
                fx=rate,
                fx_note=note,
            )
        )
    return out


def portfolio_cash(
    session: Session, portfolio: Portfolio, fx: FxCache | None = None
) -> tuple[Decimal | None, str]:
    """initial_capital − open lot cost + realized P&L, in base currency. None when a lot's
    currency cannot be converted."""
    fx = fx or FxCache(session, portfolio.base_currency)
    lots = session.execute(select(Lot).where(Lot.portfolio_id == portfolio.id)).scalars().all()
    cash = Decimal(portfolio.initial_capital)
    for lot in lots:
        inst = session.get(Instrument, lot.instrument_id)
        rate, note = fx.rate(inst.currency if inst else portfolio.base_currency)
        if rate is None:
            return None, f"cannot value lot {lot.id} ({inst.symbol if inst else '?'}): {note}"
        cash -= lot.quantity_remaining * lot.cost_basis_per_unit * rate
        cash += (lot.realized_pnl or ZERO) * rate
    return cash, f"{len(lots)} lots"


def portfolio_equity(
    session: Session,
    portfolio: Portfolio,
    valuations: list[Valuation] | None = None,
    fx: FxCache | None = None,
) -> tuple[Decimal | None, str]:
    fx = fx or FxCache(session, portfolio.base_currency)
    cash, note = portfolio_cash(session, portfolio, fx)
    if cash is None:
        return None, note
    valuations = valuations if valuations is not None else mark_positions(session, portfolio, fx)
    equity = cash
    for v in valuations:
        if v.value_base is None:
            return None, f"cannot value {v.instrument.symbol}: {v.fx_note}"
        equity += v.value_base
    return equity, f"cash {cash:.2f} + {len(valuations)} positions"


def strategy_pnl(
    session: Session,
    portfolio: Portfolio,
    strategy_id: Any,
    valuations: list[Valuation],
    fx: FxCache | None = None,
) -> tuple[Decimal | None, Decimal | None, str]:
    """(realized, unrealized) in base currency for one strategy; (None, None, why) if any
    leg cannot be converted."""
    fx = fx or FxCache(session, portfolio.base_currency)
    realized = ZERO
    lots = (
        session.execute(
            select(Lot).where(
                Lot.portfolio_id == portfolio.id,
                Lot.strategy_id == strategy_id,
                Lot.realized_pnl.is_not(None),
            )
        )
        .scalars()
        .all()
    )
    for lot in lots:
        inst = session.get(Instrument, lot.instrument_id)
        rate, note = fx.rate(inst.currency if inst else portfolio.base_currency)
        if rate is None:
            return None, None, f"cannot convert realized P&L of lot {lot.id}: {note}"
        realized += (lot.realized_pnl or ZERO) * rate
    unrealized = ZERO
    for v in valuations:
        if v.position.strategy_id != strategy_id:
            continue
        if v.unrealized_base is None:
            return None, None, f"cannot value {v.instrument.symbol}: {v.fx_note}"
        unrealized += v.unrealized_base
    return realized, unrealized, f"{len(lots)} closed/partial lots"


# ------------------------------------------------------------------- allocator
@dataclass
class TargetRow:
    strategy_id: uuid.UUID
    strategy_key: str
    status: str
    base_pct: Decimal
    min_pct: Decimal | None
    max_pct: Decimal | None
    tilt_pts: Decimal
    effective_pct: Decimal  # after clamp + renormalisation (virtual for incubating)
    deployable_pct: Decimal  # 0 for incubating strategies
    current_pct: Decimal  # target on the row in force right now
    virtual: bool
    locked: bool  # is_user_reserved row: owner-locked, never tilted
    metrics: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""


@dataclass
class Bucket:
    pct: Decimal
    notional: Decimal
    equity: Decimal | None
    note: str


@dataclass
class RebalanceReport:
    portfolio_id: uuid.UUID
    now: datetime
    dry_run: bool
    budget_pct: Decimal
    proposals: list[Allocation] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    unchanged: list[uuid.UUID] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class Allocator:
    def __init__(self, session: Session, max_tilt_pts: Decimal = MAX_TILT_PTS):
        self._session = session
        self._max_tilt = Decimal(max_tilt_pts)

    # ------------------------------------------------------------ allocations
    def reserve_pct(self, portfolio: Portfolio) -> Decimal:
        """Layer 1: `reserved_capital` as a percentage of initial capital (100 when the
        portfolio has no capital, so nothing is deployable)."""
        capital = Decimal(portfolio.initial_capital)
        if capital <= 0:
            return HUNDRED
        return min(HUNDRED, Decimal(portfolio.reserved_capital) / capital * HUNDRED)

    def _rows(self, portfolio_id: Any, now: datetime) -> list[Allocation]:
        return list(
            self._session.execute(
                select(Allocation)
                .where(Allocation.portfolio_id == portfolio_id, Allocation.effective_from <= now)
                .order_by(Allocation.effective_from.asc(), Allocation.id)
            )
            .scalars()
            .all()
        )

    @staticmethod
    def _in_force(row: Allocation, now: datetime) -> bool:
        return row.effective_to is None or row.effective_to > now

    def current_rows(self, portfolio: Portfolio, now: datetime) -> dict[uuid.UUID, Allocation]:
        """Row in force per strategy (latest effective_from wins)."""
        out: dict[uuid.UUID, Allocation] = {}
        for row in self._rows(portfolio.id, now):
            if row.strategy_id is not None and self._in_force(row, now):
                out[row.strategy_id] = row
        return out

    def reserved_rows(self, portfolio: Portfolio, now: datetime) -> list[Allocation]:
        """Owner-reserved buckets with no strategy (untouchable; counted against budget)."""
        return [
            r
            for r in self._rows(portfolio.id, now)
            if r.strategy_id is None and r.is_user_reserved and self._in_force(r, now)
        ]

    def budget_pct(self, portfolio: Portfolio, now: datetime) -> Decimal:
        """Deployable percentage: 100 − reserve − owner-reserved no-strategy buckets."""
        reserved = sum((Decimal(r.target_pct) for r in self.reserved_rows(portfolio, now)), ZERO)
        return max(ZERO, HUNDRED - self.reserve_pct(portfolio) - reserved)

    @staticmethod
    def _base_row(strategy_id: uuid.UUID, rows: list[Allocation]) -> Allocation | None:
        """The owner's base target: the latest non-system row for the strategy (system rows
        are tilted copies, never a new base - otherwise tilts would compound)."""
        mine = [r for r in rows if r.strategy_id == strategy_id]
        owner = [r for r in mine if r.set_by_kind != "system"]
        pool = owner or mine
        return pool[-1] if pool else None

    # ---------------------------------------------------------------- metrics
    def _calibration_by_key(self) -> dict[str, dict[str, Any]]:
        try:
            table = calibration_table(self._session, group_by="strategy", mode="live")
        except Exception as exc:  # calibration is an input, never a reason to crash sizing
            log.warning("calibration_table unavailable: %s", exc)
            return {}
        return {row["strategy"]: row for row in table if row.get("strategy")}

    def realized_metrics(
        self,
        portfolio: Portfolio,
        strategy: Strategy,
        now: datetime,
        denominator: Decimal,
        valuations: list[Valuation],
        calibration: dict[str, dict[str, Any]] | None = None,
        fx: FxCache | None = None,
    ) -> dict[str, Any]:
        """Realized-only evidence for one strategy. `denominator` is the strategy's base
        bucket in base currency (used for drawdown % and daily returns)."""
        fx = fx or FxCache(self._session, portfolio.base_currency)
        calibration = calibration if calibration is not None else self._calibration_by_key()
        m: dict[str, Any] = {
            "scored_predictions": 0,
            "brier": None,
            "closed_trades": 0,
            "hit_rate": None,
            "drawdown_pct": None,
            "sharpe": None,
            "sharpe_days": 0,
            "notes": [],
        }
        cal = calibration.get(strategy.key)
        if cal:
            m["scored_predictions"] = int(cal["n"])
            m["brier"] = float(cal["mean_brier"])

        lots = (
            self._session.execute(
                select(Lot)
                .where(
                    Lot.portfolio_id == portfolio.id,
                    Lot.strategy_id == strategy.id,
                    Lot.closed_at.is_not(None),
                )
                .order_by(Lot.closed_at.asc(), Lot.id)
            )
            .scalars()
            .all()
        )
        series: list[tuple[datetime, Decimal]] = []
        wins = 0
        for lot in lots:
            inst = self._session.get(Instrument, lot.instrument_id)
            rate, note = fx.rate(inst.currency if inst else portfolio.base_currency)
            if rate is None:
                m["notes"].append(f"skipped lot {lot.id}: {note}")
                continue
            pnl = (lot.realized_pnl or ZERO) * rate
            series.append((lot.closed_at, pnl))
            wins += 1 if pnl > 0 else 0
        m["closed_trades"] = len(series)
        if series:
            m["hit_rate"] = wins / len(series)

        # Drawdown: running peak of cumulative realized P&L vs current realized+unrealized.
        unrealized = ZERO
        unpriced = False
        for v in valuations:
            if v.position.strategy_id != strategy.id:
                continue
            u = v.unrealized_base
            if u is None:
                unpriced = True
                m["notes"].append(f"unrealized for {v.instrument.symbol} unknown: {v.fx_note}")
                continue
            unrealized += u
        if series and denominator > 0 and not unpriced:
            running, peak = ZERO, ZERO
            for _, pnl in series:
                running += pnl
                peak = max(peak, running)
            current = running + unrealized
            m["drawdown_pct"] = float(max(ZERO, peak - current) / denominator * HUNDRED)

        # Sharpe of daily realized P&L (zero-filled calendar days) vs the cash null.
        if denominator > 0:
            start = (now - timedelta(days=SHARPE_WINDOW_DAYS)).date()
            daily: dict[Any, Decimal] = {}
            for ts, pnl in series:
                if ts.date() >= start:
                    daily[ts.date()] = daily.get(ts.date(), ZERO) + pnl
            m["sharpe_days"] = len(daily)
            if len(daily) >= MIN_SHARPE_DAYS:
                days = (now.date() - start).days + 1
                rets = [
                    float(daily.get(start + timedelta(days=i), ZERO) / denominator)
                    for i in range(days)
                ]
                mean = sum(rets) / len(rets)
                var = sum((r - mean) ** 2 for r in rets) / max(1, len(rets) - 1)
                std = math.sqrt(var)
                if std > 0:
                    m["sharpe"] = mean / std * math.sqrt(252)
        return m

    def tilt_from_metrics(self, m: dict[str, Any]) -> tuple[Decimal, list[str]]:
        """Bounded formula over realized metrics only. Each component is clamped, the sum
        is clamped to ±max_tilt. Constants are documented, not learned."""
        parts: list[str] = []
        total = 0.0
        if m.get("brier") is not None and m["scored_predictions"] >= MIN_SCORED_PREDICTIONS:
            c = _clamp((0.25 - m["brier"]) * 20, -2.0, 2.0)  # 0.25 = coin-flip null
            total += c
            parts.append(
                f"Brier {m['brier']:.3f} over {m['scored_predictions']} scored predictions "
                f"({c:+.2f})"
            )
        if m.get("hit_rate") is not None and m["closed_trades"] >= MIN_CLOSED_TRADES:
            c = _clamp((m["hit_rate"] - 0.5) * 10, -1.0, 1.0)
            total += c
            parts.append(
                f"hit rate {m['hit_rate']:.2f} over {m['closed_trades']} closed ({c:+.2f})"
            )
        if m.get("sharpe") is not None:
            c = _clamp(m["sharpe"] - NULL_SHARPE, -1.0, 1.0)
            total += c
            parts.append(f"realized Sharpe {m['sharpe']:.2f} vs null {NULL_SHARPE:.1f} ({c:+.2f})")
        if m.get("drawdown_pct") is not None and m["closed_trades"] >= MIN_CLOSED_TRADES:
            c = -_clamp(m["drawdown_pct"] / 2, 0.0, 2.0)
            total += c
            parts.append(f"drawdown {m['drawdown_pct']:.1f}% of bucket ({c:+.2f})")
        if not parts:
            parts.append("no tilt: too few closed trades / scored predictions")
        max_tilt = float(self._max_tilt)
        tilt = Decimal(str(_clamp(total, -max_tilt, max_tilt))).quantize(Decimal("0.01"))
        return tilt, parts

    # ---------------------------------------------------------------- targets
    def target_report(self, portfolio: Portfolio, now: datetime) -> list[TargetRow]:
        rows_all = self._rows(portfolio.id, now)
        current = self.current_rows(portfolio, now)
        if not current:
            return []
        budget = self.budget_pct(portfolio, now)
        capital = Decimal(portfolio.initial_capital)
        fx = FxCache(self._session, portfolio.base_currency)
        valuations = mark_positions(self._session, portfolio, fx)
        calibration = self._calibration_by_key()

        report: list[TargetRow] = []
        for sid, cur in current.items():
            strategy = self._session.get(Strategy, sid)
            base_row = self._base_row(sid, rows_all) or cur
            base = Decimal(base_row.target_pct)
            lo = Decimal(base_row.min_pct) if base_row.min_pct is not None else None
            hi = Decimal(base_row.max_pct) if base_row.max_pct is not None else None
            status = strategy.status if strategy else "missing"
            virtual = status not in DEPLOYABLE_STATUSES
            locked = bool(cur.is_user_reserved or base_row.is_user_reserved)
            metrics: dict[str, Any] = {}
            tilt = ZERO
            parts: list[str]
            if locked:
                parts = ["owner-locked bucket (is_user_reserved): no tilt"]
                effective = base
            elif lo is None or hi is None:
                parts = ["no owner bounds (min_pct/max_pct): no tilt"]
                effective = base
            else:
                metrics = (
                    self.realized_metrics(
                        portfolio,
                        strategy,
                        now,
                        base / HUNDRED * capital,
                        valuations,
                        calibration,
                        fx,
                    )
                    if strategy
                    else {}
                )
                tilt, parts = self.tilt_from_metrics(metrics) if strategy else (ZERO, ["?"])
                effective = min(max(base + tilt, lo), hi)
            if virtual:
                parts.append(f"status {status!r}: virtual allocation only (0% deployed)")
            report.append(
                TargetRow(
                    strategy_id=sid,
                    strategy_key=strategy.key if strategy else str(sid),
                    status=status,
                    base_pct=base,
                    min_pct=lo,
                    max_pct=hi,
                    tilt_pts=tilt,
                    effective_pct=_q(effective),
                    deployable_pct=ZERO if virtual else _q(effective),
                    current_pct=Decimal(cur.target_pct),
                    virtual=virtual,
                    locked=locked,
                    metrics=metrics,
                    rationale="; ".join(parts),
                )
            )
        self._renormalise(report, budget)
        return report

    @staticmethod
    def _renormalise(report: list[TargetRow], budget: Decimal) -> None:
        """Scale deployed targets down (never up) so Σ ≤ budget, respecting min_pct while
        possible; the reserve is the harder constraint, so bounds yield if they must."""
        live = [r for r in report if not r.virtual and not r.locked]
        locked_sum = sum((r.deployable_pct for r in report if not r.virtual and r.locked), ZERO)
        room = max(ZERO, budget - locked_sum)
        for _ in range(4):
            total = sum((r.deployable_pct for r in live), ZERO)
            if total <= room or total == 0:
                return
            factor = room / total
            for r in live:
                scaled = r.deployable_pct * factor
                floor = r.min_pct if r.min_pct is not None else ZERO
                r.deployable_pct = _q(max(floor, scaled))
                r.effective_pct = r.deployable_pct
                r.rationale += f"; renormalised x{factor:.4f} to fit budget {budget}%"
        total = sum((r.deployable_pct for r in live), ZERO)
        if total > room and total > 0:
            factor = room / total
            for r in live:
                r.deployable_pct = _q(r.deployable_pct * factor)
                r.effective_pct = r.deployable_pct
                r.rationale += "; owner base targets exceed budget - min_pct floors relaxed"

    def effective_targets(self, portfolio: Portfolio, now: datetime) -> dict[uuid.UUID, Decimal]:
        """strategy_id -> deployable pct (0 for incubating strategies)."""
        return {r.strategy_id: r.deployable_pct for r in self.target_report(portfolio, now)}

    def equity(self, portfolio: Portfolio) -> tuple[Decimal | None, str]:
        return portfolio_equity(self._session, portfolio)

    def bucket(self, portfolio: Portfolio, strategy_id: Any, now: datetime) -> Bucket:
        pct = self.effective_targets(portfolio, now).get(strategy_id, ZERO)
        equity, note = self.equity(portfolio)
        if equity is None:
            return Bucket(pct, ZERO, None, f"equity unknown: {note}")
        if pct <= 0:
            return Bucket(pct, ZERO, equity, "no deployable allocation for strategy")
        return Bucket(pct, pct / HUNDRED * equity, equity, f"{pct}% of equity {equity:.2f}")

    def bucket_notional(self, portfolio: Portfolio, strategy_id: Any, now: datetime) -> Decimal:
        return self.bucket(portfolio, strategy_id, now).notional

    def strategy_exposure(
        self, portfolio: Portfolio, strategy_id: Any, valuations: list[Valuation] | None = None
    ) -> Decimal | None:
        """Gross exposure (Σ |qty| × mark) of one strategy in base currency; None when any
        of its positions cannot be converted."""
        valuations = (
            valuations if valuations is not None else mark_positions(self._session, portfolio)
        )
        total = ZERO
        for v in valuations:
            if v.position.strategy_id != strategy_id:
                continue
            if v.exposure_base is None:
                return None
            total += v.exposure_base
        return total

    # -------------------------------------------------------------- rebalance
    def propose_rebalance(
        self, portfolio: Portfolio, now: datetime, dry_run: bool = True
    ) -> RebalanceReport:
        """Effective targets → proposed `allocations` rows (system-set, with rationale).
        dry_run=True builds transient rows; False writes them and closes the old ones."""
        report = self.target_report(portfolio, now)
        targets: dict[uuid.UUID, Decimal] = {}
        rationales: dict[uuid.UUID, str] = {}
        for r in report:
            if r.virtual or r.locked:
                continue
            targets[r.strategy_id] = r.effective_pct
            rationales[r.strategy_id] = (
                f"base {r.base_pct}% {r.tilt_pts:+} pts -> {r.effective_pct}% "
                f"(bounds {r.min_pct}-{r.max_pct}); {r.rationale}"
            )
        out = self.apply_targets(portfolio, targets, now, dry_run=dry_run, rationales=rationales)
        for r in report:
            if r.virtual:
                out.notes.append(f"{r.strategy_key}: {r.rationale}")
        return out

    def apply_targets(
        self,
        portfolio: Portfolio,
        targets: dict[uuid.UUID, Decimal],
        now: datetime,
        dry_run: bool = True,
        rationales: dict[uuid.UUID, str] | None = None,
    ) -> RebalanceReport:
        """Validate and (unless dry_run) write target changes. Anything outside the owner's
        bounds, touching a reserved bucket, or pushing the deployed sum above the budget
        is rejected and audited - the allocator's arithmetic "No"."""
        rationales = rationales or {}
        rows_all = self._rows(portfolio.id, now)
        current = self.current_rows(portfolio, now)
        budget = self.budget_pct(portfolio, now)
        out = RebalanceReport(portfolio.id, now, dry_run, budget)

        accepted: dict[uuid.UUID, Decimal] = {}
        for sid, raw in targets.items():
            pct = _q(Decimal(raw))
            cur = current.get(sid)
            base = self._base_row(sid, rows_all)
            strategy = self._session.get(Strategy, sid)
            reason = None
            if cur is None or base is None:
                reason = "no allocation row in force for strategy"
            elif cur.is_user_reserved or base.is_user_reserved:
                reason = "bucket is owner-reserved (is_user_reserved): untouchable"
            elif strategy is None or strategy.status not in DEPLOYABLE_STATUSES:
                reason = (
                    f"strategy status {strategy.status if strategy else 'missing'!r}: "
                    "virtual allocation only"
                )
            elif pct < 0 or pct > HUNDRED:
                reason = f"target {pct}% outside 0-100"
            elif base.min_pct is not None and pct < Decimal(base.min_pct):
                reason = f"target {pct}% below owner min_pct {base.min_pct}"
            elif base.max_pct is not None and pct > Decimal(base.max_pct):
                reason = f"target {pct}% above owner max_pct {base.max_pct}"
            if reason:
                self._reject(out, portfolio, sid, pct, reason)
                continue
            accepted[sid] = pct

        deployed = ZERO
        for sid, cur in current.items():
            if cur.is_user_reserved:
                continue
            strategy = self._session.get(Strategy, sid)
            if strategy is None or strategy.status not in DEPLOYABLE_STATUSES:
                continue
            deployed += accepted.get(sid, Decimal(cur.target_pct))
        if deployed > budget:
            for sid, pct in list(accepted.items()):
                self._reject(
                    out,
                    portfolio,
                    sid,
                    pct,
                    f"deployed sum {deployed}% would exceed budget {budget}% "
                    f"(reserve {self.reserve_pct(portfolio)}%)",
                )
                accepted.pop(sid)

        for sid, pct in accepted.items():
            cur = current[sid]
            base = self._base_row(sid, rows_all) or cur
            if pct == _q(Decimal(cur.target_pct)):
                out.unchanged.append(sid)
                continue
            row = Allocation(
                portfolio_id=portfolio.id,
                strategy_id=sid,
                target_pct=pct,
                min_pct=base.min_pct,
                max_pct=base.max_pct,
                loss_limit_pct=base.loss_limit_pct,
                profit_limit_pct=base.profit_limit_pct,
                is_user_reserved=False,
                set_by_kind="system",
                set_by_id=ACTOR_ID,
                rationale=rationales.get(sid, "allocator rebalance"),
                effective_from=now,
            )
            out.proposals.append(row)
            if dry_run:
                continue
            cur.effective_to = now
            self._session.add(row)
            self._session.flush()
            audit.record(
                self._session,
                actor_kind="system",
                actor_id=ACTOR_ID,
                action="allocation.rebalanced",
                object_type="allocation",
                object_id=str(row.id),
                before={"allocation_id": str(cur.id), "target_pct": str(cur.target_pct)},
                after={"target_pct": str(pct), "rationale": row.rationale},
                context={"portfolio_id": str(portfolio.id), "strategy_id": str(sid)},
            )
        return out

    def _reject(
        self, out: RebalanceReport, portfolio: Portfolio, sid: Any, pct: Decimal, reason: str
    ) -> None:
        entry = {"strategy_id": sid, "target_pct": pct, "reason": reason}
        out.rejected.append(entry)
        log.warning("allocation proposal rejected (%s): strategy=%s pct=%s", reason, sid, pct)
        audit.record(
            self._session,
            actor_kind="system",
            actor_id=ACTOR_ID,
            action="allocation.rejected",
            object_type="strategy",
            object_id=str(sid),
            after={"target_pct": str(pct), "reason": reason},
            context={"portfolio_id": str(portfolio.id), "dry_run": out.dry_run},
        )
