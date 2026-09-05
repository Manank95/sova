"""Deterministic risk engine. Plain code, no LLM in the loop, by design:
agents PROPOSE decisions; this engine disposes. Its verdicts are recorded on
the Decision row (risk_checks) and in the audit log, and it cannot be
overridden by any agent (only the owner may change risk_limits).

Phase 0 ships the pattern with the two foundational checks; Phase 3 adds
exposure, drawdown circuit breakers, instrument constraints (e.g. leveraged
ETF max holding), and reserved-capital enforcement against live cash state.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Portfolio, RiskLimit
from sova.providers.base import LiveTradingLockedError

DEFAULT_MAX_POSITION_PCT = Decimal("10")


@dataclass
class RiskCheckResult:
    check: str
    passed: bool
    detail: str

    def as_json(self) -> dict[str, Any]:
        return {"check": self.check, "passed": self.passed, "detail": self.detail}


@dataclass
class ProposedTrade:
    portfolio_id: Any
    symbol: str
    side: str
    notional: Decimal
    mode: str = "paper"


class RiskEngine:
    def __init__(self, session: Session):
        self._session = session

    def evaluate(self, proposal: ProposedTrade) -> list[RiskCheckResult]:
        """Run all checks. A LiveTradingLockedError is raised (not returned) for
        live-mode proposals: that is a hard stop, not a scoreable check."""
        if proposal.mode != "paper":
            raise LiveTradingLockedError(
                "Risk engine received a non-paper proposal; live trading is gated."
            )
        results = [
            RiskCheckResult("paper_mode", True, "execution mode is paper"),
            self._check_max_position_pct(proposal),
        ]
        return results

    def approves(self, proposal: ProposedTrade) -> tuple[bool, list[RiskCheckResult]]:
        results = self.evaluate(proposal)
        return all(r.passed for r in results), results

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

    def _check_max_position_pct(self, proposal: ProposedTrade) -> RiskCheckResult:
        portfolio = self._session.get(Portfolio, proposal.portfolio_id)
        if portfolio is None:
            return RiskCheckResult("max_position_pct", False, "portfolio not found")

        value = self._limit_value(proposal.portfolio_id, "max_position_pct")
        max_pct = Decimal(str(value["pct"])) if value else DEFAULT_MAX_POSITION_PCT

        capital = portfolio.initial_capital
        if capital <= 0:
            return RiskCheckResult("max_position_pct", False, "portfolio has no capital configured")
        pct = proposal.notional / capital * Decimal("100")
        passed = pct <= max_pct
        return RiskCheckResult(
            "max_position_pct",
            passed,
            f"proposal is {pct:.2f}% of capital (limit {max_pct}%)",
        )
