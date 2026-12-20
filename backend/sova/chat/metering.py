"""What chat has cost a user, and whether the next message may run.

Every chat turn is an `agent_runs` row of agent `chat.default` with `user_id` set and
the tokens of all its model calls in `output._usage_by_model` (the no-tools reader's
calls included), so the cost ledger prices it like any other run and `sova cost` shows
it. Two limits apply before a turn starts and again between its model calls:

- the DAILY budget (`SOVA_LLM_DAILY_BUDGET_USD`, all of Sova's model spend, chat
  included): when it is used up and the budget is a hard stop, chat is refused;
- the user's MONTHLY chat allowance: `chat.monthly_usd` from their plan or override.
  The owner's default is `SOVA_CHAT_OWNER_MONTHLY_USD` (0 = unlimited). Any other user
  with no valid allowance has none: chat switched on without an amount spends nothing.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from sova.api.v1.access import Principal
from sova.api.v1.schemas import ChatUsage
from sova.config import Settings
from sova.intelligence.cost import estimate_cost_usd, month_start, run_parts, spend_today
from sova.models import Agent, AgentRun

CHAT_AGENT = "chat.default"
READER_AGENT = "chat.reader"


def cost_of(usage_by_model: dict[str, dict[str, Any]], settings: Settings) -> float:
    return sum(
        estimate_cost_usd(usage, model, settings=settings)
        for model, usage in (usage_by_model or {}).items()
    )


def month_spend(
    session: Session, user_id: str, settings: Settings, now: datetime | None = None
) -> tuple[float, int]:
    """(USD, turns) of this user's chat since the first of the month (UTC)."""
    now = now or datetime.now(UTC)
    rows = session.execute(
        select(AgentRun, Agent.default_model)
        .options(  # what pricing reads; not the run's input, error and timestamps
            load_only(AgentRun.output, AgentRun.tokens_in, AgentRun.tokens_out)
        )
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            Agent.key == CHAT_AGENT,
            AgentRun.user_id == uuid.UUID(user_id),
            AgentRun.started_at >= month_start(now),
        )
    ).all()
    total = 0.0
    for run, default_model in rows:
        for model, part in run_parts(run, default_model, settings):
            total += estimate_cost_usd(part, model, settings=settings)
    return total, len(rows)


def allowance(p: Principal, settings: Settings) -> float | None:
    """The monthly allowance in USD; None = no monthly limit."""
    raw = p.capability("chat").limits.get("monthly_usd")
    if raw is None:
        if p.is_admin:
            owner = float(settings.chat_owner_monthly_usd or 0)
            return owner if owner > 0 else None
        return 0.0
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return 0.0
    value = float(raw)
    return value if math.isfinite(value) and value >= 0 else 0.0


def usage(
    session: Session,
    p: Principal,
    settings: Settings,
    now: datetime | None = None,
    *,
    model: str | None = None,
) -> ChatUsage:
    from sova.chat.keys import byo_key_allowed

    now = now or datetime.now(UTC)
    spent, turns = month_spend(session, p.user.id, settings, now)
    limit = allowance(p, settings)
    today = float(spend_today(session, now, settings=settings).total_usd)
    budget = float(settings.llm_daily_budget_usd or 0)
    hard = bool(settings.llm_budget_hard_stop)
    code, reason = "", ""
    if not p.capability("chat").enabled:
        code, reason = "no_chat", f"plan '{p.plan}' does not include chat"
    elif p.viewing_as:
        code, reason = "preview", "chat is not available while previewing another user"
    elif budget > 0 and hard and today >= budget:
        code = "daily_budget"
        reason = (
            f"today's model budget (${budget:.2f}) is used up; chat is available again "
            "after midnight UTC"
            if p.is_admin
            # The system's spend and budget are the owner's business, not a guest's.
            else "chat is not available right now; it will be again after midnight UTC"
        )
    elif limit is not None and spent >= limit:
        code = "monthly_allowance" if limit > 0 else "no_allowance"
        reason = (
            f"this month's chat allowance (${limit:.2f}) is used up"
            if limit > 0
            else "chat is switched on for you but no monthly allowance is set"
        )
    return ChatUsage(
        month_since=month_start(now),
        month_spent_usd=round(spent, 6),
        month_allowance_usd=limit,
        month_remaining_usd=None if limit is None else round(max(0.0, limit - spent), 6),
        month_turns=turns,
        today_spent_usd=round(today, 6) if p.is_admin else None,
        daily_budget_usd=budget if p.is_admin else None,
        daily_hard_stop=hard if p.is_admin else None,
        available=not reason,
        reason=reason,
        reason_code=code,
        model=model,
        key_source="sova",
        byo_key_allowed=byo_key_allowed(p),
    )
