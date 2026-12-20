"""The weekly self-improvement review (`review.weekly`; P5 M5, design §2, §6).

Once a week (Saturday 06:00 UTC, `SOVA_CRON_REVIEW_WEEKLY`; or `sova review weekly`) the
reviewer reads how the agents and strategies did and may draft a few changes. It writes
ONLY drafts, and nothing it writes changes behaviour:

1. **staged skill versions** of the role skills in `review_policy.SKILL_AGENTS`, changed
   ONLY inside the reviewer region the seed file marks (everything outside must be the seed
   file's text byte for byte; `review_policy.apply_edits` / `check_content`). A staged
   version is never loaded; the owner activates it in Review, which starts a trial on the
   scoreboard. It carries an `evaluation` blob;
2. **parameter proposals** (`proposals.kind = 'param'`) for the keys and bounds in
   `review_policy.PARAMS`, each measured by the backtest harness before it is written
   (`review_eval`), or marked `evaluated: false` with the reason;
3. **allocation proposals** (`proposals.kind = 'allocation'`, the `set_target` action)
   only where every realized input is measured and the allocator's formula asks for more
   than its +/- 3 cap gives; the base moves by the excess only (no evidence counted twice),
   the number is the formula's, the model only endorses it. Keys and strategies with an open
   draft or in a cool-down (an accepted or owner-made change) are not offered at all.

How it is built (lessons/0018, 0021, 0022, 0030):

- Inputs are gathered by code, labelled and size-budgeted (`gather`). Each is a `Fact` with
  a key the model must cite; the figures a proposal shows are the code's, looked up by
  those keys, never the model's. What the model is NOT shown is listed in the run output.
- ONE model call per run (`call_structured`, strict schema, `max_tokens` from
  `SOVA_REVIEW_MAX_TOKENS`): the inputs are shared by all three areas, so one call sends
  them once, and one reviewer has to choose between a skill fix and a parameter for the
  same problem instead of proposing both. Three calls would send the ~24k-token inputs
  three times. Measured on the first live dry run: 24,455 tokens in, 1,901 out, $0.0034 on
  Haiku 5.5 (Anthropic list price); at most ~$0.013 with the whole 8k reply and one retry,
  ~$0.07 at the Bedrock Haiku 4.5 rates; well under the $3 daily budget either way.
  Budget-guarded like every LLM job.
- Everything the model wrote is stored as untrusted text (`model` blocks); a proposal
  whose target, key or bounds are outside the policy is refused and listed, not written.
- Repeat guard (lessons/0022): nothing is drafted for a target with an open draft; a draft
  equal to one rejected in the last `SOVA_REVIEW_REPEAT_DAYS` (28; skill texts compared with
  whitespace collapsed) is refused; an accepted parameter is not touched for 56 days, an
  accepted allocation target for 28, and a skill version the owner put on trial is not
  offered until 20 of its calls are scored (`_*_repeat`, `_skill_texts`).
- One review at a time (a transaction-scoped advisory lock), and the drafts are written
  only after every check and backtest has run, inside a savepoint: a failure after the model
  call writes no draft and keeps the call's cost on the run.
- A dry run makes the same call and the same evaluations and writes nothing but its own
  agent run (the model call is spend the cost ledger must see). The job records its run
  through `worker.jobs._record_run`; `sova review weekly` records a `manual` run here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.config import Settings, get_settings
from sova.intelligence import review_policy as policy
from sova.models import (
    Agent,
    AgentRun,
    AuditLog,
    Instrument,
    Order,
    Prediction,
    Proposal,
    Skill,
    SkillVersion,
    Strategy,
)
from sova.models.themes import ThemeWatchHit, ThemeWatchItem
from sova.services import audit

log = logging.getLogger(__name__)

AGENT_KEY = "review.weekly"
AGENT_NAME = "Self-improvement reviewer (weekly)"
ROLE_SKILL = "agent.review_weekly"
CREATED_BY = "agent_run"  # proposals.created_by_kind; created_by_id = the run id
ORIGIN = "review.weekly"  # skill_versions.evaluation.origin
STAGED, ACTIVATED, REJECTED = "skill.staged", "skill.activated", "skill.rejected"
RUN_ACTION = "review.weekly"  # one audit row per run that wrote something
JUDGE_AFTER = 20  # scored calls under a new skill version before it is judged
JUDGE_PARAM_DAYS = 56  # an accepted parameter is not touched again for this long
PREVIOUS_LAST = 40  # ... against the previous version's last this many scored calls
MIN_SCORED_FOR_SKILL = 10  # an agent with fewer scored calls in the window is not shown
MAX_AGENTS = 15
LOCK_KEY = 0x5E7A_0005  # pg advisory lock: one review at a time
MAX_FACT_REFS = 5
# For the estimate only; the provider reports the real count. Measured on the first live
# dry run (2026-12-20): 58,115 characters of JSON-heavy prompt were 24,455 input tokens,
# 2.38 characters a token. 2.3 keeps the estimate an upper bound.
CHARS_PER_TOKEN = 2.3


# ------------------------------------------------------------------------------ inputs
@dataclass
class Fact:
    key: str  # "score:research.synthesizer"; what the model cites
    label: str  # our words
    about: str  # the agent or strategy key it is about ("" = the whole book)
    figures: dict[str, Any]
    refs: list[dict[str, str]] = field(default_factory=list)  # rows it rests on


@dataclass
class SkillText:
    key: str
    agent: str
    version_id: str
    version: int
    content: str
    origin: str


@dataclass
class ParamView:
    strategy: str
    status: str
    values: dict[str, Any]  # key -> value in force
    specs: dict[str, policy.ParamSpec]
    backtest: bool
    no_backtest: str
    # Everything in force for the strategy (class defaults under the row's config): the
    # ordering rules compare a proposed value with keys that are not offered this week too.
    config: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReviewInputs:
    as_of: datetime
    week_start: datetime
    context_start: datetime
    facts: dict[str, Fact] = field(default_factory=dict)
    skills: dict[str, SkillText] = field(default_factory=dict)
    params: dict[str, ParamView] = field(default_factory=dict)
    allocation: dict[str, dict[str, Any]] = field(default_factory=dict)
    left_out: list[str] = field(default_factory=list)  # what the model is not shown, and why
    portfolio_id: str | None = None

    def add(self, fact: Fact) -> None:
        self.facts[fact.key] = fact


def _f(value: Any, places: int = 4) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), places)
    except (TypeError, ValueError):
        return None


def _money(value: Any) -> float | None:
    amount = getattr(value, "amount", None)
    return _f(amount, 2) if amount is not None else None


def _owner(session: Session):
    from sova.api.v1 import access

    return access.resolve(session, None)


def _worst_calls(
    session: Session, agent_id: uuid.UUID, since: datetime, limit: int = MAX_FACT_REFS
) -> list[dict[str, str]]:
    """The agent's worst-scored live calls in the window, as refs built from our fields
    (symbol, direction, confidence, outcome): never the claim, which is model text."""
    from sova.intelligence.scorer import record_clause

    rows = session.execute(
        select(Prediction, Instrument.symbol)
        .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
        .where(
            Prediction.agent_id == agent_id,
            Prediction.mode == "live",
            Prediction.status == "scored",
            Prediction.registered_at >= since,
            Prediction.brier.is_not(None),
            record_clause(session),
        )
        .order_by(Prediction.brier.desc(), Prediction.registered_at.desc())
        .limit(limit)
    ).all()
    out = []
    for pred, symbol in rows:
        hit = "hit" if (pred.outcome or {}).get("hit") else "miss"
        out.append(
            {
                "kind": "prediction",
                "id": str(pred.id),
                # The symbol, never `market`: that label is model-written.
                "label": f"{symbol or 'no instrument'} {pred.direction} "
                f"{float(pred.confidence):.2f}: {hit}, Brier {float(pred.brier):.3f}",
            }
        )
    return out


def _scoreboard_facts(session: Session, p, inputs: ReviewInputs) -> dict[str, int]:
    """score:<agent> and bins:<agent> for every agent with calls in the window.
    Returns agent -> scored calls in the window."""
    from sova.api.v1 import calls as call_views

    board = call_views.scoreboard(session, p, "agent", since=inputs.context_start)
    week = {
        r.key: r for r in call_views.scoreboard(session, p, "agent", since=inputs.week_start).rows
    }
    ids = dict(session.execute(select(Agent.key, Agent.id)).all())
    scored: dict[str, int] = {}
    rows = [r for r in board.rows if not r.is_baseline and (r.scored or r.open)]
    rows.sort(key=lambda r: -r.scored)
    if len(rows) > MAX_AGENTS:
        inputs.left_out.append(
            f"{len(rows) - MAX_AGENTS} agent(s) with the fewest scored calls were not shown"
        )
    for r in rows[:MAX_AGENTS]:
        scored[r.key] = r.scored
        w = week.get(r.key)
        followed = r.followed
        inputs.add(
            Fact(
                key=f"score:{r.key}",
                label=f"{r.key}: scoreboard, calls registered in the last "
                f"{(inputs.as_of - inputs.context_start).days} days",
                about=r.key,
                figures={
                    "scored": r.scored,
                    "hit_rate": r.hit_rate,
                    "brier": r.brier,
                    "reference_brier": board.reference_brier,
                    "mean_confidence": r.mean_confidence,
                    "open": r.open,
                    "steered_scored": r.steered_n,
                    "week_scored": w.scored if w else 0,
                    "week_brier": w.brier if w else None,
                    "week_hit_rate": w.hit_rate if w else None,
                    "baselines": [
                        {
                            "key": b.key,
                            "scored": b.scored,
                            "brier": b.brier,
                            "paired_n": b.paired.n if b.paired else 0,
                            "paired_mean_diff": b.paired.mean_diff if b.paired else None,
                        }
                        for b in r.baselines
                    ],
                    "evidence": r.evidence.text,
                    "followed_calls": followed.followed if followed else None,
                    "followed_closed": followed.closed if followed else None,
                    "followed_wins": followed.wins if followed else None,
                    "followed_net": _money(followed.net) if followed else None,
                    "followed_return_pct": followed.return_pct if followed else None,
                },
                refs=_worst_calls(session, ids[r.key], inputs.context_start)
                if r.key in ids
                else [],
            )
        )
        if r.scored >= MIN_SCORED_FOR_SKILL:
            cal = call_views.calibration(session, p, agent=r.key, since=inputs.context_start)
            inputs.add(
                Fact(
                    key=f"bins:{r.key}",
                    label=f"{r.key}: reliability (stated confidence vs observed hit rate)",
                    about=r.key,
                    figures={
                        "bins": [
                            {
                                "bucket": b.bucket,
                                "n": b.n,
                                "predicted": b.predicted,
                                "observed": b.observed,
                            }
                            for b in cal.bins
                        ]
                    },
                )
            )
    return scored


def _strategy_facts(session: Session, p, portfolio, inputs: ReviewInputs) -> None:
    from sova.api.v1 import desk
    from sova.execution.backtest import latest_backtest

    bench = desk._benchmark(session, inputs.context_start, inputs.as_of)
    if bench is not None:
        inputs.add(
            Fact(
                key="benchmark",
                label=f"{bench.symbol} return over the calls window",
                about="",
                figures={"symbol": bench.symbol, "return_pct": bench.return_pct},
            )
        )
    for row in desk.strategy_board(session, p, portfolio, inputs.as_of):
        if row.status not in ("paper", "paused", "live"):
            continue
        s = session.execute(select(Strategy).where(Strategy.key == row.key)).scalar_one()
        bt = latest_backtest(session, s.id)
        inputs.add(
            Fact(
                key=f"strategy:{row.key}",
                label=f"{row.key}: paper book since it started, and its latest backtest",
                about=row.key,
                figures={
                    "status": row.status,
                    "target_pct": row.target_pct,
                    "used_pct": row.used_pct,
                    "total_pnl": _money(row.total_pnl),
                    "return_on_bucket_pct": row.return_on_bucket_pct,
                    "positions_open": row.positions_open,
                    "pending_orders": row.pending_orders,
                    "flags": row.flags,
                    "latest_backtest": {
                        "status": bt.status,
                        "sharpe": (bt.metrics or {}).get("sharpe"),
                        "sharpe_vs_buy_hold": (bt.metrics or {}).get("sharpe_vs_buy_hold"),
                        "total_return_pct": (bt.metrics or {}).get("total_return_pct"),
                        "trades": (bt.metrics or {}).get("trades"),
                        "period": f"{bt.period_start:%Y-%m-%d}..{bt.period_end:%Y-%m-%d}",
                    }
                    if bt is not None
                    else None,
                },
                refs=[{"kind": "strategy", "id": row.key, "label": row.key}],
            )
        )


def _rejection_facts(session: Session, inputs: ReviewInputs) -> None:
    from sova.worker.status import repeated_rejections

    hours = max(24, int((inputs.as_of - inputs.week_start).total_seconds() // 3600))
    by_strategy: dict[str, list[dict[str, Any]]] = {}
    for r in repeated_rejections(session, hours=hours, min_count=3, now=inputs.as_of):
        by_strategy.setdefault(r["strategy"], []).append(r)
    for key, rows in by_strategy.items():
        inputs.add(
            Fact(
                key=f"rejections:{key}",
                label=f"{key}: the same decision refused 3+ times in the last {hours} h",
                about=key,
                figures={
                    "rows": [
                        {k: r[k] for k in ("symbol", "action", "checks", "count")} for r in rows[:8]
                    ]
                },
                refs=[{"kind": "strategy", "id": key, "label": key}],
            )
        )


def _order_facts(session: Session, settings: Settings, portfolio, inputs: ReviewInputs) -> None:
    cutoff = inputs.as_of - timedelta(days=float(settings.paper_order_max_age_days))
    stale = dict(
        session.execute(
            select(Strategy.key, func.count())
            .select_from(Order)
            .join(Strategy, Strategy.id == Order.strategy_id)
            .where(
                Order.portfolio_id == portfolio.id,
                Order.status.in_(("new", "submitted", "partially_filled")),
                Order.placed_at < cutoff,
            )
            .group_by(Strategy.key)
        ).all()
    )
    expired: dict[str, int] = {}
    for after, context in session.execute(
        select(AuditLog.after, AuditLog.context).where(
            AuditLog.action == "order.cancelled", AuditLog.ts >= inputs.week_start
        )
    ):
        reason = str((after or {}).get("reason") or "")
        if "expired" in reason:
            key = str((context or {}).get("strategy") or "?")
            expired[key] = expired.get(key, 0) + 1
    inputs.add(
        Fact(
            key="orders",
            label="paper orders open past the expiry age, and orders expired this week",
            about="",
            figures={
                "max_age_days": float(settings.paper_order_max_age_days),
                "open_past_age_by_strategy": stale,
                "expired_this_week_by_strategy": expired,
            },
        )
    )


def _theme_facts(session: Session, inputs: ReviewInputs) -> None:
    """Watch-list hit rate of the theme analyst: items issued in the window, hit / missed /
    still open. Counts and theme refs only, no titles (model-written)."""
    from sova.api.v1.theme_views import ref_of

    hit_ids = set(
        session.execute(
            select(ThemeWatchHit.watch_item_id).join(
                ThemeWatchItem, ThemeWatchItem.id == ThemeWatchHit.watch_item_id
            )
        ).scalars()
    )
    items = session.execute(
        select(ThemeWatchItem.id, ThemeWatchItem.theme_id, ThemeWatchItem.expires_at).where(
            ThemeWatchItem.issued_at >= inputs.context_start
        )
    ).all()
    totals = {"hit": 0, "miss": 0, "open": 0}
    per: dict[Any, dict[str, int]] = {}
    for ident, theme_id, expires in items:
        state = "hit" if ident in hit_ids else ("miss" if expires <= inputs.as_of else "open")
        totals[state] += 1
        row = per.setdefault(theme_id, {"hit": 0, "miss": 0, "open": 0})
        row[state] += 1
    decided = totals["hit"] + totals["miss"]
    top = sorted(per.items(), key=lambda kv: -sum(kv[1].values()))[:8]
    inputs.add(
        Fact(
            key="themes:watch",
            label="theme analyst watch lists issued in the calls window: hit / miss / open",
            about="theme.analyst",
            figures={
                **totals,
                "hit_rate_of_decided": round(totals["hit"] / decided, 3) if decided else None,
                "largest_themes": [{"theme": ref_of(t), **c} for t, c in top],
            },
        )
    )


def _cost_facts(session: Session, settings: Settings, inputs: ReviewInputs) -> None:
    from sova.intelligence.cost import spend

    report = spend(session, inputs.week_start, inputs.as_of, by="agent", settings=settings)
    inputs.add(
        Fact(
            key="cost:week",
            label="LLM spend by agent over the last seven days (list prices)",
            about="",
            figures={
                "total_usd": round(report.total_usd, 4),
                "by_agent": {r.key: round(r.cost_usd, 4) for r in report.rows[:12]},
            },
        )
    )


def _skill_texts(session: Session, scored: dict[str, int], inputs: ReviewInputs) -> None:
    for key, agent in policy.SKILL_AGENTS.items():
        n = scored.get(agent, 0)
        if n < MIN_SCORED_FOR_SKILL:
            inputs.left_out.append(
                f"{key}: {agent} has {n} scored call(s) in the window "
                f"(fewer than {MIN_SCORED_FOR_SKILL}); not offered for a new version"
            )
            continue
        rows = session.execute(
            select(SkillVersion)
            .join(Skill, Skill.id == SkillVersion.skill_id)
            .where(Skill.key == key)
        ).scalars()
        rows = list(rows)
        active = next((v for v in rows if v.status == "active"), None)
        if active is None:
            inputs.left_out.append(f"{key}: no active version")
            continue
        if any(v.status == "staged" for v in rows):
            inputs.left_out.append(f"{key}: a staged version is already waiting for the owner")
            continue
        on_trial = _trial_scored(session, active)
        if on_trial is not None and on_trial < JUDGE_AFTER:
            inputs.left_out.append(
                f"{key}: v{active.version} is on trial ({on_trial} of {JUDGE_AFTER} scored calls "
                "since the owner activated it); not offered until it can be judged"
            )
            continue
        if not policy.reviewable(key):
            inputs.left_out.append(f"{key}: its seed file has no reviewer region; not offered")
            continue
        outside = policy.outside_matches_seed(key, active.content)
        if outside:
            inputs.left_out.append(
                f"{key}: v{active.version} in force cannot take a reviewer edit ({outside}); "
                "`sova seed` brings the seed file's region in"
            )
            continue
        if len(active.content) > policy.SKILL_PROMPT_CHARS:
            inputs.left_out.append(
                f"{key}: the active text is {len(active.content)} characters, over the "
                f"{policy.SKILL_PROMPT_CHARS} a review shows whole; not offered"
            )
            continue
        inputs.skills[key] = SkillText(
            key=key,
            agent=agent,
            version_id=str(active.id),
            version=active.version,
            content=active.content,
            origin=str((active.evaluation or {}).get("origin") or "?"),
        )


def _trial_scored(session: Session, version: SkillVersion) -> int | None:
    """Scored calls made under `version` since the owner put it into force; None when the
    owner did not (a seed version is not on trial)."""
    from sova.knowledge.seed_loader import owner_chosen

    if not owner_chosen(version) or version.promoted_at is None:
        return None
    return int(
        session.execute(
            select(func.count())
            .select_from(Prediction)
            .where(
                Prediction.skill_version_id == version.id,
                Prediction.mode == "live",
                Prediction.status == "scored",
                Prediction.registered_at >= version.promoted_at,
            )
        ).scalar_one()
    )


def _param_views(session: Session, inputs: ReviewInputs) -> None:
    from sova.execution.registry import available

    for key, spec in policy.PARAMS.items():
        row = session.execute(select(Strategy).where(Strategy.key == key)).scalar_one_or_none()
        # Only `paper`: `controls.set_strategy_param` applies a parameter to nothing else, and
        # a proposal drafted against `paused` is stale the moment the strategy is resumed.
        if row is None or row.status != "paper":
            if row is not None:
                inputs.left_out.append(f"{key}: status {row.status}; its parameters not offered")
            continue
        cls = available().get(key)
        defaults = dict(getattr(cls, "default_config", {}) or {}) if cls else {}
        values = {}
        settings = get_settings()
        for k in spec.params:
            if policy.param_spec(key, k) is None:
                continue
            # A key with an open draft or in its cool-down is not offered at all.
            cooling = _param_repeat(session, key, k, None, settings, inputs.as_of)
            if cooling:
                inputs.left_out.append(f"{key}.{k}: not offered ({cooling})")
                continue
            values[k] = policy.current_value(row.config or {}, defaults, k)
        if not values:
            continue
        inputs.params[key] = ParamView(
            strategy=key,
            status=row.status,
            values=values,
            specs={k: spec.params[k] for k in values},
            backtest=spec.backtest,
            no_backtest=spec.no_backtest,
            config={**defaults, **(row.config or {})},
        )


def _allocation_facts(session: Session, portfolio, inputs: ReviewInputs) -> None:
    from sova.risk.allocation import Allocator

    try:
        report = Allocator(session).target_report(portfolio, inputs.as_of)
    except Exception as exc:  # noqa: BLE001 - an unvaluable book: no candidates, said so
        inputs.left_out.append(f"allocation: the allocator could not report ({type(exc).__name__})")
        return
    virtual = [r.strategy_key for r in report if r.virtual]
    if virtual:
        inputs.left_out.append(
            "allocation: incubating or retired strategies hold a virtual allocation and are "
            "not candidates: " + ", ".join(sorted(virtual))
        )
    try:
        budget = float(Allocator(session).budget_pct(portfolio, inputs.as_of))
    except Exception:  # noqa: BLE001 - without it the estimate skips renormalisation
        budget = None
    settings = get_settings()
    for row in report:
        if row.virtual:
            continue
        cand = allocation_candidate_for(session, row)
        if cand["eligible"]:
            cand["figures"]["effective_after_pct"] = policy.effective_after(
                report, row.strategy_key, cand["target"], budget
            )
            cooling = _allocation_repeat(
                session, row.strategy_key, cand["direction"], settings, inputs.as_of
            )
            if cooling:  # not offered: the model must not be shown a move it may not make
                cand.update(eligible=False, why=f"cooling down: {cooling}")
        inputs.allocation[row.strategy_key] = cand
        inputs.add(
            Fact(
                key=f"alloc:{row.strategy_key}",
                label=f"{row.strategy_key}: the allocator's realized metrics and tilt",
                about=row.strategy_key,
                figures={**cand["figures"], "eligible": cand["eligible"], "why": cand["why"]},
                refs=[{"kind": "strategy", "id": row.strategy_key, "label": row.strategy_key}],
            )
        )


def _strategy_audit(strategy: str):
    """Audit rows about one strategy's allocation (`cli.set_owner_allocation` names it in
    `after`, the bounds endpoint in `context`)."""
    return (AuditLog.after["strategy"].astext == strategy) | (
        AuditLog.context["strategy"].astext == strategy
    )


def granted_moves(session: Session, strategy: str) -> Decimal:
    """Net base move (points) the owner accepted from this review for `strategy` since their
    last OWN target or bounds change. An accepted proposal's own `allocation.changed` row
    (`proposals.audit_id`) is not an own change. The part of the formula's ask beyond the
    cap that was already moved into the base is not offered again (no evidence twice)."""
    accepted = list(
        session.execute(
            select(Proposal).where(
                Proposal.kind == "allocation",
                Proposal.status == "accepted",
                Proposal.payload["params"]["strategy"].astext == strategy,
            )
        ).scalars()
    )
    if not accepted:
        return Decimal(0)
    theirs = [row.audit_id for row in accepted if row.audit_id is not None]
    stmt = select(func.max(AuditLog.ts)).where(
        AuditLog.action.in_(("allocation.changed", "allocation.bounds_changed")),
        AuditLog.actor_kind == "user",
        _strategy_audit(strategy),
    )
    if theirs:
        stmt = stmt.where(AuditLog.id.not_in(theirs))
    own = session.execute(stmt).scalar_one_or_none()
    net = Decimal(0)
    for row in accepted:
        when = row.decided_at or row.created_at
        if own is not None and when <= own:
            continue
        try:
            new = Decimal(str((row.payload or {})["params"]["target_pct"]))
            old = Decimal(str((row.expected or {})["target_pct"]))
        except (KeyError, TypeError, ArithmeticError):
            continue
        net += new - old
    return net


def registers_calls(session: Session, strategy_id: Any) -> bool:
    """Whether the strategy registers live predictions under its own key (the calibration
    the allocator's Brier term reads), scored yet or not."""
    return (
        session.execute(
            select(Prediction.id)
            .where(Prediction.strategy_id == strategy_id, Prediction.mode == "live")
            .limit(1)
        ).first()
        is not None
    )


def allocation_candidate_for(session: Session, row: Any) -> dict[str, Any]:
    """`policy.allocation_candidate` for one `Allocator.target_report` row, with what only
    the database knows: what was already granted, and whether the strategy registers calls."""
    from sova.risk.allocation import tilt_ask

    return policy.allocation_candidate(
        row,
        tilt_ask(row.metrics or {})[0],
        granted=granted_moves(session, row.strategy_key),
        registers_calls=registers_calls(session, row.strategy_id),
    )


def allocation_stands(
    session: Session, portfolio, strategy: str, target_pct: float, now: datetime | None = None
) -> str | None:
    """None when the review's allocation proposal for `strategy` still follows from the
    evidence as it is NOW (the candidate is eligible and its target is `target_pct`); else
    why not, for the 409 `proposals.accept` answers with."""
    from sova.risk.allocation import Allocator

    now = now or datetime.now(UTC)
    report = Allocator(session).target_report(portfolio, now)
    row = next((r for r in report if r.strategy_key == strategy), None)
    if row is None:
        return f"{strategy} has no allocation row now"
    cand = allocation_candidate_for(session, row)
    if not cand["eligible"]:
        return f"the evidence no longer clears the bar ({cand['why']})"
    if abs(float(cand["target"]) - float(target_pct)) > 0.0005:
        return (
            f"the formula now gives {cand['target']}% for {strategy}, not the "
            f"{float(target_pct):g}% this proposal names"
        )
    return None


def gather(
    session: Session,
    now: datetime | None = None,
    settings: Settings | None = None,
    since: datetime | None = None,
) -> ReviewInputs:
    """Everything the reviewer is shown, computed by code. Reads only."""
    from sova.api.v1.access import portfolio_for

    s = settings or get_settings()
    now = now or datetime.now(UTC)
    week = timedelta(days=int(s.review_window_days))
    context = timedelta(days=int(s.review_context_days))
    inputs = ReviewInputs(as_of=now, week_start=since or now - week, context_start=now - context)
    p = _owner(session)
    portfolio = portfolio_for(session, p)
    inputs.portfolio_id = str(portfolio.id)
    scored = _scoreboard_facts(session, p, inputs)
    _strategy_facts(session, p, portfolio, inputs)
    _rejection_facts(session, inputs)
    _order_facts(session, s, portfolio, inputs)
    _theme_facts(session, inputs)
    _cost_facts(session, s, inputs)
    _skill_texts(session, scored, inputs)
    _param_views(session, inputs)
    _allocation_facts(session, portfolio, inputs)
    inputs.left_out.append(
        "not shown: claims, rationales, headlines and theme titles (model or fetched text); "
        "the domain seed pack; skills outside the review's list"
    )
    return inputs


# ------------------------------------------------------------------------------ prompt
def _json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), default=str, ensure_ascii=False)


def render(inputs: ReviewInputs) -> str:
    """The user message: labelled data blocks, our words around them."""
    lines = [
        f'<review_inputs as_of="{inputs.as_of:%Y-%m-%d %H:%M} UTC" '
        f'week_from="{inputs.week_start:%Y-%m-%d}" calls_from="{inputs.context_start:%Y-%m-%d}">',
        "## Facts (computed by Sova's code; cite them by key)",
    ]
    for fact in inputs.facts.values():
        refs = f" rows={_json([r['label'] for r in fact.refs])}" if fact.refs else ""
        lines.append(f"[{fact.key}] {fact.label}: {_json(fact.figures)}{refs}")
    lines.append(
        "\n## Skills you may draft a new version of (edit ONLY between "
        f"{policy.REGION_BEGIN} and {policy.REGION_END}; everything else is fixed)"
    )
    if not inputs.skills:
        lines.append("(none this week)")
    for sk in inputs.skills.values():
        lines.append(
            f'<skill key="{sk.key}" version="{sk.version}" agent="{sk.agent}" '
            f'evidence="score:{sk.agent}">'
        )
        lines.append(sk.content)
        lines.append("</skill>")
    lines.append("\n## Parameters you may propose (key: value in force, allowed range)")
    if not inputs.params:
        lines.append("(none this week)")
    for view in inputs.params.values():
        measured = (
            "a backtest measures it" if view.backtest else f"not measurable: {view.no_backtest}"
        )
        lines.append(
            f"{view.strategy} ({view.status}; {measured}; evidence strategy:{view.strategy}):"
        )
        for k, value in view.values.items():
            spec = view.specs[k]
            lines.append(f"  - {k}: {value!r} ({spec.kind} {spec.lo:g}..{spec.hi:g})")
    lines.append("\n## Allocation candidates (the number is the allocator's formula)")
    for key, cand in inputs.allocation.items():
        if cand["eligible"]:
            f = cand["figures"]
            lines.append(
                f"- {key}: ELIGIBLE, {cand['direction']} base {f['base_pct']} -> "
                f"{cand['target']} (bounds {f['min_pct']}..{f['max_pct']}); evidence alloc:{key}"
            )
        else:
            lines.append(f"- {key}: not eligible ({cand['why']})")
    lines.append("</review_inputs>")
    return "\n".join(lines)


def system_text(session: Session) -> tuple[str, str | None]:
    """The reviewer's role skill: the active version, or the seed file before `sova seed`."""
    from sova.chat.prompt import skill_text

    content, version_id = skill_text(session, ROLE_SKILL)
    header = (
        "You are Sova's weekly self-improvement reviewer. You draft; the owner decides. "
        "Today's inputs follow in the user message as data."
    )
    return f"{header}\n\n{content}", version_id


# ------------------------------------------------------------------------- the reply
class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SkillEdit(_Out):
    find: str = Field(default="", max_length=policy.MAX_FIND_CHARS)
    replace: str = Field(max_length=policy.MAX_REPLACE_CHARS)


class SkillDraft(_Out):
    skill: str = Field(max_length=100)
    problem: str = Field(max_length=600)
    change: str = Field(max_length=300)
    expected_effect: str = Field(max_length=400)
    evidence: list[str] = Field(min_length=1, max_length=6)
    edits: list[SkillEdit] = Field(min_length=1, max_length=policy.MAX_EDITS)


class ParamDraft(_Out):
    strategy: str = Field(max_length=100)
    key: str = Field(max_length=100)
    value: float
    problem: str = Field(max_length=600)
    change: str = Field(max_length=300)
    expected_effect: str = Field(max_length=400)
    evidence: list[str] = Field(min_length=1, max_length=6)


class AllocationDraft(_Out):
    strategy: str = Field(max_length=100)
    direction: Literal["increase", "decrease"]
    rationale: str = Field(max_length=600)
    evidence: list[str] = Field(min_length=1, max_length=6)


class ReviewReply(_Out):
    summary: str = Field(max_length=1200)
    skills: list[SkillDraft] = Field(default_factory=list, max_length=2)
    params: list[ParamDraft] = Field(default_factory=list, max_length=4)
    allocations: list[AllocationDraft] = Field(default_factory=list, max_length=3)


def _clean(text: str, n: int) -> str:
    """Model text as stored: whitespace collapsed, capped. Shown as untrusted text."""
    return " ".join(str(text or "").split())[:n]


# ----------------------------------------------------------------------- the guard
def _cited(inputs: ReviewInputs, keys: list[str], about: str) -> tuple[list[Fact], str | None]:
    """The facts a draft cites (unknown keys dropped), or why it is refused: nothing it
    cites is about its own target."""
    facts = [inputs.facts[k] for k in dict.fromkeys(keys) if k in inputs.facts]
    if not any(f.about == about for f in facts):
        return facts, f"cites no fact about {about} (it must rest on that target's own figures)"
    return facts, None


def _fact_blocks(facts: list[Fact]) -> list[dict[str, Any]]:
    return [{"key": f.key, "label": f.label, "figures": f.figures} for f in facts]


def _refs(facts: list[Fact]) -> list[dict[str, str]]:
    seen, out = set(), []
    for f in facts:
        for r in f.refs:
            ident = (r["kind"], r["id"])
            if ident not in seen:
                seen.add(ident)
                out.append({"kind": r["kind"], "id": r["id"], "label": r.get("label", "")[:120]})
    return out[:12]


def _repeat_window(settings: Settings, now: datetime) -> datetime:
    return now - timedelta(days=int(settings.review_repeat_days))


def _param_repeat(
    session: Session, strategy: str, key: str, value: Any, settings: Settings, now: datetime
) -> str | None:
    rows = session.execute(
        select(Proposal).where(
            Proposal.kind == "param",
            Proposal.payload["params"]["strategy"].astext == strategy,
            Proposal.payload["params"]["key"].astext == key,
        )
    ).scalars()
    for row in rows:
        same = (row.payload or {}).get("params", {}).get("value") == value
        if row.status == "proposed" and row.created_at >= now - _proposal_ttl():
            return f"an open proposal for {strategy}.{key} is already waiting"
        if row.status == "accepted" and (row.decided_at or row.created_at) >= now - timedelta(
            days=JUDGE_PARAM_DAYS
        ):
            return (
                f"{strategy}.{key} was changed on {(row.decided_at or row.created_at):%Y-%m-%d} "
                f"and is not touched for {JUDGE_PARAM_DAYS} days"
            )
        if (
            row.status == "rejected"
            and same
            and (row.decided_at or row.created_at) >= (_repeat_window(settings, now))
        ):
            return f"the same change was rejected on {(row.decided_at or row.created_at):%Y-%m-%d}"
    # A change by hand (or by an earlier accept) of the same key cools it down too.
    changed = _config_changed_at(session, strategy, key, now - timedelta(days=JUDGE_PARAM_DAYS))
    if changed is not None:
        return (
            f"{strategy}.{key} was changed on {changed:%Y-%m-%d} and is not touched for "
            f"{JUDGE_PARAM_DAYS} days"
        )
    return None


def _config_changed_at(session: Session, strategy: str, key: str, since: datetime):
    """When `strategy.config[key]` last changed (any `strategy.config_changed` row naming the
    key, by the review's accept or by hand), if after `since`."""
    sid = session.execute(select(Strategy.id).where(Strategy.key == strategy)).scalar_one_or_none()
    if sid is None:
        return None
    return session.execute(
        select(AuditLog.ts)
        .where(
            AuditLog.action == "strategy.config_changed",
            AuditLog.object_id == str(sid),
            AuditLog.ts >= since,
            # Older by-hand rows carry the key in `context` with before / after empty.
            AuditLog.after.has_key(key)
            | AuditLog.before.has_key(key)
            | AuditLog.context.has_key(key),
        )
        .order_by(AuditLog.ts.desc())
        .limit(1)
    ).scalar_one_or_none()


def _allocation_repeat(
    session: Session, strategy: str, direction: str, settings: Settings, now: datetime
) -> str | None:
    rows = session.execute(
        select(Proposal).where(
            Proposal.kind == "allocation",
            Proposal.payload["params"]["strategy"].astext == strategy,
        )
    ).scalars()
    for row in rows:
        if row.status == "proposed" and row.created_at >= now - _proposal_ttl():
            return f"an open allocation proposal for {strategy} is already waiting"
        if row.status == "accepted" and (row.decided_at or row.created_at) >= _repeat_window(
            settings, now
        ):
            # The allocator's tilt then works on the new base; one step a window at most.
            return f"its target was changed on {(row.decided_at or row.created_at):%Y-%m-%d}"
        was = ((row.payload or {}).get("review") or {}).get("direction")
        if (
            row.status == "rejected"
            and was == direction
            and (row.decided_at or row.created_at) >= _repeat_window(settings, now)
        ):
            return (
                f"the same direction was rejected on {(row.decided_at or row.created_at):%Y-%m-%d}"
            )
    # The owner's own target or bounds change (outside the review) cools it down too.
    owner = session.execute(
        select(AuditLog.ts)
        .where(
            AuditLog.action.in_(("allocation.changed", "allocation.bounds_changed")),
            AuditLog.actor_kind == "user",
            AuditLog.ts >= _repeat_window(settings, now),
            _strategy_audit(strategy),
        )
        .order_by(AuditLog.ts.desc())
        .limit(1)
    ).scalar_one_or_none()
    if owner is not None:
        return f"the owner changed its allocation on {owner:%Y-%m-%d}"
    return None


def text_digest(content: str) -> str:
    """sha256 of the text with whitespace collapsed: a draft that differs from a rejected
    one only in spacing is the same draft."""
    return hashlib.sha256(" ".join(content.split()).encode()).hexdigest()


def _skill_repeat(
    session: Session, skill: Skill, digest: str, settings: Settings, now: datetime
) -> str | None:
    for v in session.execute(
        select(SkillVersion).where(SkillVersion.skill_id == skill.id)
    ).scalars():
        if v.status == "staged":
            return f"v{v.version} of {skill.key} is already staged"
        same = text_digest(v.content) == digest
        if (
            v.status == "rejected"
            and same
            and (v.decided_at or v.created_at) >= _repeat_window(settings, now)
        ):
            return f"the same text was rejected as v{v.version}"
        if same and v.status in ("active", "retired"):
            return f"the same text is already v{v.version}"
    return None


def _proposal_ttl() -> timedelta:
    from sova.api.v1.proposals import TTL

    return TTL


def _judge_skill(session: Session, agent: str, inputs: ReviewInputs, scored: int) -> str:
    days = max(1, (inputs.as_of - inputs.context_start).days)
    rate = scored / days * 7
    when = (
        f"at the recent rate of {rate:.1f} scored calls a week, about "
        f"{(inputs.as_of + timedelta(days=JUDGE_AFTER / max(rate, 0.1) * 7)):%Y-%m-%d} after "
        "activation if activated now"
        if rate > 0
        else "no scored calls in the window, so no date can be given"
    )
    return (
        f"After activation, the Brier of the first {JUDGE_AFTER} scored calls of {agent} "
        f"under this version is compared with the previous version's last {PREVIOUS_LAST} "
        f"(Calls, split by skill version); {when}."
    )


# ------------------------------------------------------------------------------ apply
@dataclass
class Outcome:
    skill_versions: list[dict[str, Any]] = field(default_factory=list)
    params: list[dict[str, Any]] = field(default_factory=list)
    allocations: list[dict[str, Any]] = field(default_factory=list)
    refused: list[dict[str, str]] = field(default_factory=list)

    def refuse(self, area: str, target: str, why: str) -> None:
        self.refused.append({"area": area, "target": target[:120], "why": why[:300]})

    def as_dict(self) -> dict[str, Any]:
        return {
            "skill_versions": self.skill_versions,
            "params": self.params,
            "allocations": self.allocations,
            "refused": self.refused,
        }


def _stage_skill(
    session: Session,
    inputs: ReviewInputs,
    draft: SkillDraft,
    out: Outcome,
    *,
    run_id: str | None,
    dry_run: bool,
    settings: Settings,
) -> Callable[[], None] | None:
    key = draft.skill.strip()
    if not policy.reviewable(key):
        out.refuse("skill", key, "not a skill the review may draft (review_policy.SKILL_AGENTS)")
        return None
    shown = inputs.skills.get(key)
    if shown is None:
        out.refuse("skill", key, "not offered this week (see the run's left_out)")
        return None
    facts, why = _cited(inputs, draft.evidence, shown.agent)
    if why:
        out.refuse("skill", key, why)
        return None
    try:
        content = policy.apply_edits(key, shown.content, [e.model_dump() for e in draft.edits])
    except policy.SkillEditRefused as exc:
        out.refuse("skill", key, str(exc))
        return None
    problems = policy.check_content(key, shown.content, content)
    if problems:
        out.refuse("skill", key, "; ".join(problems))
        return None
    skill = session.execute(select(Skill).where(Skill.key == key)).scalar_one()
    digest = text_digest(content)
    repeat = _skill_repeat(session, skill, digest, settings, inputs.as_of)
    if repeat:
        out.refuse("skill", key, f"repeat: {repeat}")
        return None
    fact = inputs.facts.get(f"score:{shown.agent}")
    scored = int((fact.figures if fact else {}).get("scored") or 0)
    evaluation = {
        "origin": ORIGIN,
        "review_run_id": run_id,
        "agent": shown.agent,
        "parent_version": shown.version,
        "model": {  # untrusted: written by the reviewer model
            "problem": _clean(draft.problem, 600),
            "change": _clean(draft.change, 300),
            "expected_effect": _clean(draft.expected_effect, 400),
        },
        "facts": _fact_blocks(facts),
        "refs": _refs(facts),
        "judge": _judge_skill(session, shown.agent, inputs, scored),
        "evaluated": False,
        "evaluation_note": (
            "Not measured before activation: replaying this agent's recent calls under the "
            "new text (a retrodiction run) would cost a model call per replayed call, more "
            "than the review itself, so M5 does not do it. Activating it starts a trial "
            "instead: its calls carry this version's id and the scoreboard splits by it."
        ),
    }
    entry = {"skill": key, "parent_version": shown.version, "chars": len(content)}
    if dry_run:
        # What a dry run would have staged, so it can be judged: the reviewer's words and
        # edits (model-written, untrusted), not only the count.
        out.skill_versions.append(
            {
                **entry,
                "would_stage": True,
                "change": _clean(draft.change, 300),
                "edits": [{"find": e.find[:600], "replace": e.replace[:1500]} for e in draft.edits],
            }
        )
        return None
    return lambda: _write_skill(
        session, skill, shown, content, draft, evaluation, entry, out, run_id
    )


def _write_skill(session, skill, shown, content, draft, evaluation, entry, out, run_id) -> None:
    version = (
        session.execute(
            select(func.max(SkillVersion.version)).where(SkillVersion.skill_id == skill.id)
        ).scalar_one()
        or 0
    ) + 1
    row = SkillVersion(
        skill_id=skill.id,
        version=version,
        content=content,
        params={
            "content_sha256": text_digest(content),
            "edits": [e.model_dump() for e in draft.edits],
        },
        status="staged",
        parent_version_id=uuid.UUID(shown.version_id),
        evaluation=evaluation,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        "agent",
        STAGED,
        actor_id=AGENT_KEY,
        object_type="skill_version",
        object_id=str(row.id),
        after={"skill": skill.key, "version": version, "parent_version": shown.version},
        context={"review_run_id": run_id, "agent": shown.agent},
    )
    out.skill_versions.append({**entry, "id": str(row.id), "version": version})


def _param_request(strategy: str, key: str, value: Any) -> dict[str, Any]:
    """What accepting applies. There is no route of its own: only `proposals.accept`
    reaches `controls.set_strategy_param`."""
    return {
        "method": "CONFIG",
        "path": f"/api/v1/strategies/{strategy}/config",
        "body": {"key": key, "value": value},
    }


def param_summary(strategy: str, key: str, value: Any) -> str:
    return f"Set {strategy} {key} to {value}"[:300]


def _propose_param(
    session: Session,
    inputs: ReviewInputs,
    draft: ParamDraft,
    out: Outcome,
    *,
    run_id: str | None,
    dry_run: bool,
    settings: Settings,
    evaluate,
) -> Callable[[], None] | None:
    strategy, key = draft.strategy.strip(), draft.key.strip()
    target = f"{strategy}.{key}"
    view = inputs.params.get(strategy)
    if view is None or key not in view.values:
        out.refuse("param", target, "not a parameter the review may change this week")
        return None
    try:
        value = policy.check_param(strategy, key, draft.value, {**view.config, **view.values})
    except ValueError as exc:
        out.refuse("param", target, str(exc))
        return None
    current = view.values[key]
    if current is not None and float(current) == float(value):
        out.refuse("param", target, f"{value} is the value in force")
        return None
    operator = policy.PARAMS[strategy].operator
    facts, why = _cited(inputs, draft.evidence, strategy)
    if why and operator:
        facts, why = _cited(inputs, draft.evidence, operator)
        why = why and f"cites no fact about {strategy} or its operator {operator}"
    if why:
        out.refuse("param", target, why)
        return None
    repeat = _param_repeat(session, strategy, key, value, settings, inputs.as_of)
    if repeat:
        out.refuse("param", target, f"repeat: {repeat}")
        return None
    evaluation = evaluate(session, strategy, key, current, value)
    spec = view.specs[key]
    review = {
        "run_id": run_id,
        "strategy": strategy,
        "key": key,
        "current": current,
        "proposed": value,
        "bounds": {"lo": spec.lo, "hi": spec.hi, "kind": spec.kind, "source": spec.source},
        "model": {
            "problem": _clean(draft.problem, 600),
            "change": _clean(draft.change, 300),
            "expected_effect": _clean(draft.expected_effect, 400),
        },
        "facts": _fact_blocks(facts),
        "evaluation": evaluation,
        "judge": (
            f"Not judged by a screen: after acceptance, read {strategy}'s paper return and "
            "Sharpe on its Performance tab beside the backtest above; the key is not "
            f"touched by the review again for {JUDGE_PARAM_DAYS} days"
            + ("" if evaluation.get("evaluated") else "; nothing was measured before")
        ),
    }
    entry = {"strategy": strategy, "key": key, "current": current, "value": value}
    if dry_run:
        out.params.append(
            {
                **entry,
                "would_propose": True,
                "change": _clean(draft.change, 300),
                "verdict": evaluation.get("verdict"),
                "evaluation": evaluation,
            }
        )
        return None

    def write() -> None:
        _write_param(
            session, strategy, key, value, current, view, draft, facts, review, entry, out, run_id
        )

    return write


def _write_param(
    session, strategy, key, value, current, view, draft, facts, review, entry, out, run_id
) -> None:
    evaluation = review["evaluation"]
    row = Proposal(
        kind="param",
        payload={
            "action": "set_param",
            "params": {"strategy": strategy, "key": key, "value": value},
            "request": _param_request(strategy, key, value),
            "review": review,
        },
        summary=param_summary(strategy, key, value),
        reason=_clean(draft.problem, 2000),
        evidence=_refs(facts),
        status="proposed",
        created_by_kind=CREATED_BY,
        created_by_id=run_id,
        created_for=uuid.UUID(_owner(session).user.id),
        expected={"strategy": strategy, "status": view.status, "key": key, "value": current},
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        "agent",
        "proposal.drafted",
        actor_id=AGENT_KEY,
        object_type="proposal",
        object_id=str(row.id),
        after={"kind": "param", "action": "set_param", "summary": row.summary},
        context={"created_by_id": run_id},
    )
    out.params.append({**entry, "id": str(row.id), "verdict": evaluation.get("verdict")})


def _propose_allocation(
    session: Session,
    inputs: ReviewInputs,
    draft: AllocationDraft,
    out: Outcome,
    *,
    run_id: str | None,
    dry_run: bool,
    settings: Settings,
) -> Callable[[], None] | None:
    from sova.api.v1 import proposals

    strategy = draft.strategy.strip()
    cand = inputs.allocation.get(strategy)
    if cand is None or not cand["eligible"]:
        why = cand["why"] if cand else "no allocation row"
        out.refuse("allocation", strategy, f"does not clear the evidence bar: {why}")
        return None
    if cand["direction"] != draft.direction:
        out.refuse(
            "allocation",
            strategy,
            f"the formula says {cand['direction']}, the draft says {draft.direction}",
        )
        return None
    facts, why = _cited(inputs, draft.evidence, strategy)
    if why:
        out.refuse("allocation", strategy, why)
        return None
    repeat = _allocation_repeat(session, strategy, cand["direction"], settings, inputs.as_of)
    if repeat:
        out.refuse("allocation", strategy, f"repeat: {repeat}")
        return None
    target = cand["target"]
    p = _owner(session)
    from sova.models import Portfolio

    # The book the candidate was computed on (`gather`: the owner's portfolio).
    portfolio = (
        session.get(Portfolio, uuid.UUID(inputs.portfolio_id)) if inputs.portfolio_id else None
    )
    if portfolio is None:
        out.refuse("allocation", strategy, "no portfolio to propose against")
        return None
    checked = proposals.validated("set_target", {"strategy": strategy, "target_pct": target})
    try:
        snap = proposals.snapshot(session, portfolio, "set_target", checked)
        proposals._precheck("set_target", checked, snap)
        # The stored bounds and the budget outside the reserve, in the control's own words
        # (`controls.set_target` runs them again at accept).
        proposals._control_check(session, portfolio, "set_target", checked, snap)
    except Exception as exc:  # noqa: BLE001 - the control would refuse it: say so, write nothing
        detail = getattr(exc, "detail", None) or exc
        out.refuse("allocation", strategy, f"the allocation control would refuse it: {detail}")
        return None
    entry = {"strategy": strategy, "direction": cand["direction"], "target_pct": target}
    if dry_run:
        out.allocations.append(
            {**entry, "would_propose": True, "rationale": _clean(draft.rationale, 600)}
        )
        return None
    return lambda: _write_allocation(
        session, proposals, strategy, cand, draft, facts, checked, snap, entry, out, run_id, p
    )


def allocation_judge(cand: dict[str, Any]) -> str:
    """What accepting does, as the code does it. `cli.set_owner_allocation` closes the rows
    in force and writes the new base; the engine sizes the bucket from
    `Allocator.effective_targets`, which adds the tilt to the base every time it runs, so no
    tilt is lost in between; the stored system row comes back at the allocator's next review."""
    f = cand["figures"]
    granted = f.get("granted_pts") or 0
    return (
        f"Accepting sets the base target to {cand['target']}% at once: it moves by "
        f"{f.get('step_pts', 0):+g} points, the part of the formula's ask beyond the cap"
        + (
            f" less the {granted:+g} points accepted review proposals already moved it"
            if granted
            else ""
        )
        + ", cut to half points. The bucket is sized from the base plus the allocator's "
        "tilt, worked out from the same realized figures each time the strategy runs, so "
        f"the share in force is about {f.get('effective_after_pct')}% from then on (an "
        "estimate: today's tilt, after renormalising to the budget). The row shown as the "
        "target in force is the new base until the allocator's next review writes the "
        "tilted one. Portfolio > Allocation shows the tilt and its inputs."
    )


def _write_allocation(
    session, proposals, strategy, cand, draft, facts, checked, snap, entry, out, run_id, p
) -> None:
    review = {
        "run_id": run_id,
        "strategy": strategy,
        "direction": cand["direction"],
        "figures": cand["figures"],
        "bar": {
            "min_scored": policy.ALLOCATION_BAR.min_scored,
            "min_closed": policy.ALLOCATION_BAR.min_closed,
            "min_sharpe_days": policy.ALLOCATION_BAR.min_sharpe_days,
            "cap_pts": float(policy.ALLOCATION_BAR.cap),
        },
        "model": {"rationale": _clean(draft.rationale, 600)},
        "facts": _fact_blocks(facts),
        "judge": allocation_judge(cand),
    }
    row = Proposal(
        kind="allocation",
        payload={
            "action": "set_target",
            "params": checked.model_dump(),
            "request": proposals._request("set_target", checked, snap),
            "review": review,
        },
        summary=proposals.canonical_summary("set_target", checked),
        reason=_clean(draft.rationale, 2000),
        evidence=_refs(facts),
        status="proposed",
        created_by_kind=CREATED_BY,
        created_by_id=run_id,
        created_for=uuid.UUID(p.user.id),
        expected=snap,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        "agent",
        "proposal.drafted",
        actor_id=AGENT_KEY,
        object_type="proposal",
        object_id=str(row.id),
        after={"kind": "allocation", "action": "set_target", "summary": row.summary},
        context={"created_by_id": run_id},
    )
    out.allocations.append({**entry, "id": str(row.id)})


def apply_reply(
    session: Session,
    inputs: ReviewInputs,
    reply: ReviewReply,
    *,
    run_id: str | None,
    dry_run: bool,
    settings: Settings | None = None,
    evaluate=None,
) -> Outcome:
    """Turn a validated reply into staged versions and proposals (or, `dry_run`, into a
    list of what would be written). Everything outside the policy is refused and listed."""
    s = settings or get_settings()
    if evaluate is None:
        from sova.intelligence.review_eval import evaluate_param

        def evaluate(session, strategy, key, current, value):
            return evaluate_param(
                session, strategy, key, current, value, days=int(s.review_eval_days)
            )

    # Two phases: every draft is checked and every backtest run before the first row is
    # written, so no draft's row (and the key-share lock its foreign key takes on the skill
    # version it extends) is held through minutes of evaluation.
    out = Outcome()
    writes: list[Callable[[], None]] = []
    drafted: set[str] = set()
    for draft in reply.skills:
        if draft.skill.strip() in drafted:
            out.refuse("skill", draft.skill.strip(), "a second draft for the same skill in one run")
            continue
        drafted.add(draft.skill.strip())
        writes.append(
            _stage_skill(session, inputs, draft, out, run_id=run_id, dry_run=dry_run, settings=s)
        )
    seen: set[tuple[str, str]] = set()
    for draft in reply.params:
        ident = (draft.strategy.strip(), draft.key.strip())
        if ident in seen:
            out.refuse("param", ".".join(ident), "a second draft for the same key in one run")
            continue
        seen.add(ident)
        writes.append(
            _propose_param(
                session,
                inputs,
                draft,
                out,
                run_id=run_id,
                dry_run=dry_run,
                settings=s,
                evaluate=evaluate,
            )
        )
    done: set[str] = set()
    for draft in reply.allocations:
        if draft.strategy.strip() in done:
            out.refuse("allocation", draft.strategy.strip(), "a second draft for the same strategy")
            continue
        done.add(draft.strategy.strip())
        writes.append(
            _propose_allocation(
                session, inputs, draft, out, run_id=run_id, dry_run=dry_run, settings=s
            )
        )
    for write in writes:
        if write is not None:
            write()
    return out


# -------------------------------------------------------------------------------- run
def estimate(chars: int, model: str | None, max_tokens: int, settings: Settings) -> dict[str, Any]:
    """Upper-bound cost of one review call: every input token uncached, the whole output
    allowance used, plus one retry of the same size (call_structured retries once)."""
    from sova.intelligence.cost import estimate_cost_usd

    tokens_in = int(chars / CHARS_PER_TOKEN)
    one = estimate_cost_usd({"input": tokens_in, "output": max_tokens}, model, settings=settings)
    return {
        "input_chars": chars,
        "input_tokens_est": tokens_in,
        "max_output_tokens": max_tokens,
        "model": model,
        "one_call_usd": round(one, 4),
        "with_retry_usd": round(one * 2, 4),
    }


def _reviewed_this_week(session: Session, now: datetime) -> str | None:
    """A scheduled review that made its model call in `now`'s ISO week (Monday 00:00 UTC
    onwards), as "run <id> at <time>"; None when there is none. A dry run does not count.
    The owner's `sova review weekly` is never stopped by this (it is the owner asking)."""
    monday = (now - timedelta(days=now.isoweekday() - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    for run in session.execute(
        select(AgentRun)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            Agent.key == AGENT_KEY,
            AgentRun.trigger == "schedule",
            AgentRun.started_at >= monday,
            AgentRun.status.in_(("succeeded", "failed")),
        )
        .order_by(AgentRun.started_at.desc())
    ).scalars():
        out = run.output if isinstance(run.output, dict) else {}
        if out.get("_usage") and not out.get("dry_run"):
            return f"run {str(run.id)[:8]} at {run.started_at:%Y-%m-%d %H:%M} UTC"
    return None


def run_weekly_review(
    session: Session,
    llm,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
    since: datetime | None = None,
    run: AgentRun | None = None,
    settings: Settings | None = None,
    model: str | None = None,
    evaluate=None,
    budget: bool = True,
    scheduled: bool = False,
) -> dict[str, Any]:
    """One review: gather, one model call, guard, write (or list, `dry_run`). Returns the
    run output, with `_usage` / `_model` so the cost ledger prices it. Raises nothing for a
    model failure: the output says `error` and `worker.jobs` turns it into a failed run."""
    from sova.intelligence.cost import budget_guard
    from sova.intelligence.llm_json import call_structured, failed_call_output
    from sova.intelligence.models import resolve_model

    s = settings or get_settings()
    now = now or datetime.now(UTC)
    # One review at a time (the worker's and the owner's CLI): both would draft the same.
    if not session.execute(select(func.pg_try_advisory_xact_lock(LOCK_KEY))).scalar_one():
        return {"skipped": "another weekly review is running", "dry_run": dry_run}
    if scheduled:
        done = _reviewed_this_week(session, now)
        if done:
            return {"skipped": f"this ISO week was already reviewed ({done})", "dry_run": dry_run}
    if budget and not budget_guard(session, AGENT_KEY, settings=s, now=now):
        return {"skipped": "llm daily budget exceeded (see `sova cost today`)", "dry_run": dry_run}
    inputs = gather(session, now, s, since)
    system, role_version = system_text(session)
    user = render(inputs)
    model = model or resolve_model(session, AGENT_KEY, s)
    max_tokens = int(s.review_max_tokens)
    run_id = str(run.id) if run is not None else None
    output: dict[str, Any] = {
        "dry_run": dry_run,
        "as_of": now.isoformat(),
        "week_from": inputs.week_start.isoformat(),
        "calls_from": inputs.context_start.isoformat(),
        "role_skill_version": role_version,
        "inputs": {
            "facts": len(inputs.facts),
            "skills": sorted(inputs.skills),
            "params": sorted(inputs.params),
            "eligible_allocations": sorted(
                k for k, c in inputs.allocation.items() if c["eligible"]
            ),
            "left_out": inputs.left_out,
        },
        "estimate": estimate(len(system) + len(user), model, max_tokens, s),
    }
    if run is not None:
        run.input = {
            "skill_versions": {ROLE_SKILL: role_version} if role_version else {},
            "skills_offered": {k: v.version_id for k, v in inputs.skills.items()},
            "facts": sorted(inputs.facts),
            "dry_run": dry_run,
        }
    # The model call holds no lock: everything above only read (lessons/0013).
    try:
        result = call_structured(llm, ReviewReply, system, user, model=model, max_tokens=max_tokens)
    except Exception as exc:  # noqa: BLE001 - recorded on the run, priced if it was billed
        output.update(failed_call_output(exc))
        output["error"] = f"{type(exc).__name__}: {exc}"[:500]
        return output
    reply: ReviewReply = result.data  # type: ignore[assignment]
    output.update(
        {
            "_usage": result.usage,
            "_usage_by_model": result.usage_by_model,
            "_model": result.model,
            "summary": _clean(reply.summary, 1200),  # untrusted: model text
        }
    )
    # A failure after the model call keeps the call's cost on the run and writes no draft
    # (lessons/0012): everything apply_reply did is in this savepoint.
    savepoint = session.begin_nested()
    try:
        outcome = apply_reply(
            session, inputs, reply, run_id=run_id, dry_run=dry_run, settings=s, evaluate=evaluate
        )
    except Exception as exc:  # noqa: BLE001 - recorded on the run, nothing half-written
        savepoint.rollback()
        log.exception("weekly review: writing the drafts failed")
        output["error"] = f"drafts not written: {type(exc).__name__}: {exc}"[:500]
        return output
    savepoint.commit()
    output["proposed" if not dry_run else "would_propose"] = {
        k: v for k, v in outcome.as_dict().items() if k != "refused"
    }
    output["refused"] = outcome.refused
    written = len(outcome.skill_versions) + len(outcome.params) + len(outcome.allocations)
    if not dry_run:
        audit.record(
            session,
            "agent",
            RUN_ACTION,
            actor_id=AGENT_KEY,
            object_type="agent_run",
            object_id=run_id,
            after={
                "skill_versions": len(outcome.skill_versions),
                "params": len(outcome.params),
                "allocations": len(outcome.allocations),
                "refused": len(outcome.refused),
            },
            context={"as_of": now.isoformat()},
        )
        session.flush()
    output["written"] = 0 if dry_run else written
    return output


def record_manual_run(
    session: Session,
    llm,
    *,
    dry_run: bool,
    since: datetime | None = None,
    settings: Settings | None = None,
    model: str | None = None,
    now: datetime | None = None,
    evaluate=None,
) -> tuple[AgentRun, dict[str, Any]]:
    """`sova review weekly`: the same review under a `manual` run of the reviewer agent.
    The owner's command is not budget-guarded (like every owner CLI); its spend counts.

    A dry run executes inside a SAVEPOINT that is rolled back, whatever the code inside
    would have written; only the run row, flushed before the savepoint, is kept (with the
    output), so the model call's cost is on the ledger and nothing else changed."""
    from sova.intelligence.agents import ensure_agent

    agent = ensure_agent(session, AGENT_KEY, AGENT_NAME, "research")
    run = AgentRun(
        agent_id=agent.id, trigger="manual", status="running", started_at=datetime.now(UTC)
    )
    session.add(run)
    session.flush()
    savepoint = session.begin_nested() if dry_run else None
    try:
        output = run_weekly_review(
            session,
            llm,
            now=now,
            dry_run=dry_run,
            since=since,
            run=run,
            settings=settings,
            model=model,
            budget=False,
            evaluate=evaluate,
        )
        run_input = dict(run.input or {})
    finally:
        if savepoint is not None:
            savepoint.rollback()
    run.input = run_input
    run.status = "failed" if output.get("error") else "succeeded"
    run.error = output.get("error")
    run.output = output
    run.finished_at = datetime.now(UTC)
    usage = output.get("_usage") or {}
    run.tokens_in = int(usage.get("input") or 0) or None
    run.tokens_out = int(usage.get("output") or 0) or None
    session.flush()
    return run, output


# ------------------------------------------------------------------------ for readers
def runs(session: Session, limit: int = 20) -> list[AgentRun]:
    return list(
        session.execute(
            select(AgentRun)
            .join(Agent, Agent.id == AgentRun.agent_id)
            .where(Agent.key == AGENT_KEY)
            .order_by(AgentRun.started_at.desc())
            .limit(max(1, min(limit, 100)))
        ).scalars()
    )


__all__ = [
    "AGENT_KEY",
    "Fact",
    "ReviewInputs",
    "ReviewReply",
    "apply_reply",
    "gather",
    "record_manual_run",
    "render",
    "run_weekly_review",
    "runs",
]
