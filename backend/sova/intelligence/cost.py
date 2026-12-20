"""LLM cost accounting and the daily budget guard.

Every LLM call lands in `agent_runs`: swarm roles, triage and the intake elicitor
store `output._usage = {input, output, cache_read, cache_write}` (tokens, uncached
input separate from cache reads/writes) plus `output._model`; older or simpler runs
(etf.brief, pre-P2b swarms) only fill `tokens_in` / `tokens_out`. This module prices
those rows, aggregates spend by agent / model / day, and exposes `budget_guard`,
which every LLM-calling worker job calls at the top (docs/operations.md).

PRICES ARE LIST PRICES per million tokens (Anthropic first-party list, Titan from the
Bedrock page) - verify against your Bedrock bill; Bedrock is partner-operated and
regional inference profiles may differ. Edit PRICE_TABLE when the bill disagrees.

Rules of the ledger:
- a run with `output._usage` is priced exactly (cache reads at ~10 %, writes at 125 %);
- a run with only tokens_in/out is priced as if every input token were uncached (a
  slight over-estimate for cached runs; tokens_in there is the full context);
- a parent run (swarm orchestrator) whose children carry usage is skipped, so a swarm
  is counted once;
- an unknown model id is priced at the configurable default (SOVA_LLM_DEFAULT_PRICE_*)
  and listed under `unknown_models` so the gap is visible;
- embeddings (Titan, $0.02/M) are not recorded per run today: ~450 events/day cost
  well under a cent, so they are omitted rather than estimated;
- the Jev decision model (`decision.shadow` runs) is priced per input token at
  SOVA_TYPESAFE_PRICE_IN_PER_M (list $0.042/M, output free) - see PRICE_TABLE["jev"].
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from sova.config import Settings, get_settings
from sova.models import Agent, AgentRun, AuditLog
from sova.services import audit

log = logging.getLogger(__name__)

BUDGET_EXCEEDED_ACTION = "llm.budget_exceeded"
USAGE_KEYS = ("input", "output", "cache_read", "cache_write")
_ALIASES = {
    "input": ("input", "tokens_in", "input_tokens", "inputTokens"),
    "output": ("output", "tokens_out", "output_tokens", "outputTokens"),
    "cache_read": ("cache_read", "cache_read_tokens", "cache_read_input_tokens"),
    "cache_write": ("cache_write", "cache_write_tokens", "cache_creation_input_tokens"),
}
GEO_PREFIXES = ("us.", "eu.", "apac.", "global.", "jp.", "au.", "us-gov.")
# TypeSafe Jev model ids ("jev-latest", "jev-1.13.0"): priced from Settings, see price_for.
JEV_PREFIX = "jev"


@dataclass(frozen=True)
class ModelPrice:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float
    label: str = ""
    # Prompt-length rate card (Claude Haiku 5.5 on the Anthropic API): a request whose
    # prompt (uncached + cache reads + cache writes) exceeds `long_prompt_tokens` bills
    # every token class at `long_prompt_multiplier` x these rates. 0 = flat pricing.
    long_prompt_tokens: int = 0
    long_prompt_multiplier: float = 1.0


def _claude(label: str, inp: float, out: float, read: float, write: float) -> ModelPrice:
    return ModelPrice(inp, out, read, write, label)


# Longest matching prefix wins, so "claude-opus-4-5" beats "claude-opus-4". Bedrock ids
# look like "us.anthropic.claude-haiku-4-5-20251001-v1:0"; the geo prefix is stripped and
# first-party ids ("claude-haiku-4-5") get "anthropic." prepended before matching - unless
# one of the Anthropic API rows at the end of the table (keys starting "claude-") matches
# the bare id first.
PRICE_TABLE: dict[str, ModelPrice] = {
    # Haiku
    "anthropic.claude-haiku-4-5": _claude("Claude Haiku 4.5", 1.00, 5.00, 0.10, 1.25),
    # UNVERIFIED: a generic "Haiku 5.x" row at Anthropic's first-party list ($0.10 / $0.50)
    # that was never checked against a Bedrock bill. It only prices ids that start with
    # "claude-haiku-5" but NOT "claude-haiku-5-5" (e.g. a future "claude-haiku-5-0"):
    # longest prefix wins, so every Haiku 5.5 id lands on the -5-5 placeholder row below.
    "anthropic.claude-haiku-5": _claude(
        "Claude Haiku 5.x (UNVERIFIED first-party list; 5.5 ids use the -5-5 placeholder row)",
        0.10,
        0.50,
        0.01,
        0.125,
    ),
    # Claude Haiku 5.5 (the default model since 2026-10-31). PLACEHOLDER: the Bedrock
    # pricing page renders the Anthropic table client-side and the AWS model card only says
    # "tiered: standard rates up to 100K-token prompts, higher above" (docs.aws.amazon.com
    # /bedrock/latest/userguide/model-card-anthropic-claude-haiku-5-5.html), so the Bedrock
    # number could not be read on 2026-10-31. Charged at the Haiku 4.5 rates until verified
    # (a deliberate OVER-estimate: the budget guard errs towards stopping early). Anthropic's
    # first-party list for claude-haiku-5-5 is $0.10 / $0.50 per M (<= 100K prompts); if
    # the Bedrock bill matches that, lower this row. VERIFY ON THE BEDROCK PRICING PAGE.
    "anthropic.claude-haiku-5-5": _claude(
        "Claude Haiku 5.5 (placeholder at Haiku 4.5 rates; verify on the Bedrock pricing page)",
        1.00,
        5.00,
        0.10,
        1.25,
    ),
    "anthropic.claude-3-5-haiku": _claude("Claude 3.5 Haiku", 0.80, 4.00, 0.08, 1.00),
    # Sonnet
    "anthropic.claude-sonnet-4": _claude("Claude Sonnet 4 / 4.x", 3.00, 15.00, 0.30, 3.75),
    "anthropic.claude-sonnet-4-5": _claude("Claude Sonnet 4.5", 3.00, 15.00, 0.30, 3.75),
    "anthropic.claude-sonnet-4-6": _claude("Claude Sonnet 4.6", 3.00, 15.00, 0.30, 3.75),
    "anthropic.claude-sonnet-5": _claude("Claude Sonnet 5 / 5.x", 2.00, 10.00, 0.20, 2.50),
    "anthropic.claude-3-7-sonnet": _claude("Claude 3.7 Sonnet", 3.00, 15.00, 0.30, 3.75),
    # Opus
    "anthropic.claude-opus-4": _claude("Claude Opus 4 / 4.1", 15.00, 75.00, 1.50, 18.75),
    "anthropic.claude-opus-4-1": _claude("Claude Opus 4.1", 15.00, 75.00, 1.50, 18.75),
    "anthropic.claude-opus-4-5": _claude("Claude Opus 4.5", 5.00, 25.00, 0.50, 6.25),
    "anthropic.claude-opus-4-6": _claude("Claude Opus 4.6", 5.00, 25.00, 0.50, 6.25),
    "anthropic.claude-opus-4-7": _claude("Claude Opus 4.7", 5.00, 25.00, 0.50, 6.25),
    "anthropic.claude-opus-4-8": _claude("Claude Opus 4.8", 5.00, 25.00, 0.50, 6.25),
    "anthropic.claude-opus-5": _claude("Claude Opus 5", 5.00, 25.00, 0.50, 6.25),
    "anthropic.claude-opus-5-5": _claude("Claude Opus 5.5", 4.00, 20.00, 0.20, 5.00),
    # --- Anthropic API (first-party) ids, SOVA_LLM_PROVIDER=anthropic. Keys WITHOUT the
    # "anthropic." prefix match only bare first-party ids ("claude-haiku-5-5"), which
    # `price_for` checks before the rows above; a Bedrock id never lands here, so the
    # Bedrock Haiku 5.5 placeholder stays as it is. Verified 2026-11-21 against
    # platform.claude.com/docs/en/about-claude/pricing (input / output / cache hit / 5-minute
    # cache write per MTok). NOT modelled: the 1-hour cache write (2x; Sova uses the 5-minute
    # TTL), the Batch API discount, the 1.1x US-only `inference_geo` multiplier.
    # Haiku 5.5 has two rate cards: $0.10 / $0.50 up to a 100,000-token prompt, $0.50 / $2.50
    # (5x on every class) above - "prompt" counts all input tokens, cache reads and writes
    # included, PER REQUEST. Applied only from a recorded per-request maximum
    # (`max_prompt`, see estimate_cost_usd), never from a run's summed tokens.
    "claude-haiku-5-5": ModelPrice(
        0.10,
        0.50,
        0.01,
        0.125,
        "Claude Haiku 5.5 (Anthropic API; 5x above a 100K-token prompt)",
        long_prompt_tokens=100_000,
        long_prompt_multiplier=5.0,
    ),
    "claude-haiku-4-5": _claude("Claude Haiku 4.5 (Anthropic API)", 1.00, 5.00, 0.10, 1.25),
    # Cache hits on Sonnet 5.5 and Opus 5.5 are 0.05x input, not the usual 0.1x.
    "claude-sonnet-5-5": _claude("Claude Sonnet 5.5 (Anthropic API)", 2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": _claude("Claude Opus 5.5 (Anthropic API)", 4.00, 20.00, 0.20, 5.00),
    # Embeddings
    "amazon.titan-embed": ModelPrice(0.02, 0.0, 0.0, 0.0, "Titan Text Embeddings v2"),
    # TypeSafe Jev decision model (providers/decision/jev.py). List price per
    # docs.typesafe.ai/models (2026-10-12): $0.042 per M INPUT tokens, output free, no prompt
    # cache. `price_for` overrides this row with SOVA_TYPESAFE_PRICE_IN/OUT_PER_M so the rate
    # the TypeSafe dashboard shows wins once the owner has read it.
    "jev": ModelPrice(0.042, 0.0, 0.0, 0.0, "TypeSafe Jev (list price; verify on the dashboard)"),
    # Offline doubles used by tests and `--provider echo`: free.
    "echo": ModelPrice(0.0, 0.0, 0.0, 0.0, "echo provider (offline)"),
    "scripted": ModelPrice(0.0, 0.0, 0.0, 0.0, "scripted test double"),
}


# Substring fallbacks for ids the prefix rules miss (an ARN, a provisioned-throughput alias,
# a Mantle id): any id containing the substring is priced as the named PRICE_TABLE row.
CONTAINS_TABLE: tuple[tuple[str, str], ...] = (("haiku-5-5", "anthropic.claude-haiku-5-5"),)


def normalize_model_id(model: str | None) -> str:
    mid = (model or "").strip().lower()
    for geo in GEO_PREFIXES:
        if mid.startswith(geo):
            mid = mid[len(geo) :]
            break
    if mid.startswith("claude-"):
        mid = "anthropic." + mid
    return mid


def default_price(settings: Settings | None = None) -> ModelPrice:
    """Price for model ids missing from PRICE_TABLE (SOVA_LLM_DEFAULT_PRICE_IN/OUT_PER_M;
    cache read 10 % and cache write 125 % of input, the usual Anthropic ratios)."""
    s = settings or get_settings()
    inp = float(getattr(s, "llm_default_price_in_per_m", 1.0))
    out = float(getattr(s, "llm_default_price_out_per_m", 5.0))
    return ModelPrice(inp, out, inp * 0.10, inp * 1.25, "unknown model (default price)")


def price_for(model: str | None, settings: Settings | None = None) -> tuple[ModelPrice, bool]:
    """(price, known): longest PRICE_TABLE prefix matching the normalized id, else the
    configurable default with known=False."""
    raw = (model or "").strip().lower()
    if raw.startswith("claude-"):  # a bare first-party id: the Anthropic API rows first
        direct = [p for p in PRICE_TABLE if p.startswith("claude-") and raw.startswith(p)]
        if direct:
            return PRICE_TABLE[max(direct, key=len)], True
    mid = normalize_model_id(model)
    best: tuple[str, ModelPrice] | None = None
    for prefix, price in PRICE_TABLE.items():
        if mid.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, price)
    if best is not None:
        if best[0] == JEV_PREFIX:  # the settings knob wins over the table's list price
            s = settings or get_settings()
            inp = float(getattr(s, "typesafe_price_in_per_m", best[1].input))
            out = float(getattr(s, "typesafe_price_out_per_m", best[1].output))
            return ModelPrice(inp, out, 0.0, 0.0, best[1].label), True
        return best[1], True
    for needle, row_key in CONTAINS_TABLE:
        if mid and needle in mid:
            return PRICE_TABLE[row_key], True
    return default_price(settings), False


def normalize_usage(usage: dict[str, Any] | None) -> dict[str, int]:
    """{input, output, cache_read, cache_write} as non-negative ints, aliases tolerated."""
    out = dict.fromkeys(USAGE_KEYS, 0)
    if not isinstance(usage, dict):
        return out
    for key, aliases in _ALIASES.items():
        for alias in aliases:
            value = usage.get(alias)
            if value is not None:
                try:
                    out[key] = max(0, int(value))
                except (TypeError, ValueError):
                    out[key] = 0
                break
    return out


def estimate_cost_usd(
    usage: dict[str, Any] | None, model: str | None, *, settings: Settings | None = None
) -> float:
    price, _ = price_for(model, settings)
    u = normalize_usage(usage)
    # The prompt-length rate card is PER REQUEST. A run's usage is a sum over its calls
    # (triage: ten 15-event calls, 144k-173k tokens in total, none near 100K), so the sum
    # says nothing about any one request; the higher card applies only when the usage
    # carries `max_prompt` - the largest single-request prompt, recorded per model by
    # `call_structured` (`_usage_by_model`) - and that exceeds the threshold. It then
    # covers all of that model's tokens in the run: an over-estimate, and only for runs
    # that really sent a long prompt.
    try:
        max_prompt = int((usage or {}).get("max_prompt") or 0)
    except (TypeError, ValueError, AttributeError):
        max_prompt = 0
    long_prompt = price.long_prompt_tokens and max_prompt > price.long_prompt_tokens
    return (
        (
            u["input"] * price.input
            + u["output"] * price.output
            + u["cache_read"] * price.cache_read
            + u["cache_write"] * price.cache_write
        )
        * (price.long_prompt_multiplier if long_prompt else 1.0)
        / 1_000_000
    )


# ---------------------------------------------------------------------- ledger
def run_usage(run: AgentRun) -> dict[str, int] | None:
    """Token usage of one run: exact `output._usage` when present, else tokens_in/out
    priced as uncached input. None when the run has nothing to price."""
    out = run.output if isinstance(run.output, dict) else {}
    if isinstance(out.get("_usage"), dict):
        return normalize_usage(out["_usage"])
    if run.tokens_in or run.tokens_out:
        return normalize_usage({"input": run.tokens_in or 0, "output": run.tokens_out or 0})
    return None


def run_parts(
    run: AgentRun, agent_default_model: str | None, settings: Settings
) -> list[tuple[str, dict[str, Any]]]:
    """[(model id, usage)] to price for one run: `output._usage_by_model` when the run
    recorded it (each model at its own rate - a run that straddled the backup provider,
    or a refusal), else the run's single `_model` / `_usage`."""
    out = run.output if isinstance(run.output, dict) else {}
    by_model = out.get("_usage_by_model")
    if isinstance(by_model, dict):
        parts = [(str(m), u) for m, u in by_model.items() if m and isinstance(u, dict)]
        if parts:
            return parts
    usage = run_usage(run)
    return [(run_model(run, agent_default_model, settings), usage)] if usage is not None else []


def run_model(run: AgentRun, agent_default_model: str | None, settings: Settings) -> str:
    out = run.output if isinstance(run.output, dict) else {}
    model = out.get("_model") or agent_default_model
    if model:
        return str(model)
    # Runs recorded before `_model` existed: the configured chat model is the best guess.
    if settings.llm_provider == "bedrock":
        return settings.bedrock_model_id
    if settings.llm_provider == "anthropic":
        return settings.anthropic_model_id
    return settings.llm_provider


def day_start(now: datetime | None = None) -> datetime:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def month_start(now: datetime | None = None) -> datetime:
    return day_start(now).replace(day=1)


SHARED_USER = "shared"  # `spend(by="user")`: runs with no user (the engine's own)


@dataclass
class SpendRow:
    key: str
    runs: int = 0
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cost_usd: float = 0.0

    def add(self, usage: dict[str, int], cost: float) -> None:
        self.runs += 1
        for k in USAGE_KEYS:
            setattr(self, k, getattr(self, k) + usage[k])
        self.cost_usd += cost

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "runs": self.runs,
            "input": self.input,
            "output": self.output,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
            "cost_usd": round(self.cost_usd, 6),
        }


@dataclass
class SpendReport:
    since: datetime
    until: datetime
    by: str
    rows: list[SpendRow] = field(default_factory=list)
    runs: int = 0
    total_usd: float = 0.0
    unknown_models: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "since": self.since.isoformat(),
            "until": self.until.isoformat(),
            "by": self.by,
            "runs": self.runs,
            "total_usd": round(self.total_usd, 6),
            "unknown_models": self.unknown_models,
            "rows": [r.as_dict() for r in self.rows],
        }


def spend(
    session: Session,
    since: datetime,
    until: datetime | None = None,
    by: str = "agent",
    settings: Settings | None = None,
) -> SpendReport:
    """Priced LLM usage from agent_runs started in [since, until), grouped by
    `by` = agent (agents.key) | model | day (UTC date) | user (`agent_runs.user_id`, the
    metered user of a chat turn; `SHARED_USER` for the shared engine's runs, which belong
    to nobody). Parent runs whose children carry usage are skipped so a swarm is counted
    once."""
    if by not in ("agent", "model", "day", "user"):
        raise ValueError(f"by must be agent|model|day|user, got {by!r}")
    s = settings or get_settings()
    until = until or datetime.now(UTC)
    rows = session.execute(
        select(AgentRun, Agent.key, Agent.default_model)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            AgentRun.started_at >= since,
            AgentRun.started_at < until,
            or_(
                AgentRun.tokens_in.is_not(None),
                AgentRun.tokens_out.is_not(None),
                AgentRun.output.has_key("_usage"),
            ),
        )
        .order_by(AgentRun.started_at)
    ).all()
    priced = [(run, key, dm, run_usage(run)) for run, key, dm in rows]
    priced = [p for p in priced if p[3] is not None]
    parents_with_children = {run.parent_run_id for run, *_ in priced if run.parent_run_id}
    report = SpendReport(since=since, until=until, by=by)
    groups: dict[str, SpendRow] = {}
    unknown: set[str] = set()
    for run, agent_key, agent_model, _usage in priced:
        if run.id in parents_with_children:
            continue
        counted: set[str] = set()  # a run with two models is still one run per group
        for model, part in run_parts(run, agent_model, s):
            if not price_for(model, s)[1]:
                unknown.add(model)
            cost = estimate_cost_usd(part, model, settings=s)
            if by == "agent":
                group = agent_key
            elif by == "model":
                group = model
            elif by == "user":
                group = str(run.user_id) if run.user_id else SHARED_USER
            else:
                group = run.started_at.astimezone(UTC).date().isoformat()
            row = groups.setdefault(group, SpendRow(group))
            row.add(normalize_usage(part), cost)
            if group in counted:
                row.runs -= 1
            counted.add(group)
            report.total_usd += cost
        report.runs += 1
    report.rows = sorted(groups.values(), key=lambda r: (-r.cost_usd, r.key))
    if by == "day":
        report.rows.sort(key=lambda r: r.key)
    report.unknown_models = sorted(unknown)
    return report


def spend_today(
    session: Session,
    now: datetime | None = None,
    by: str = "agent",
    settings: Settings | None = None,
) -> SpendReport:
    now = now or datetime.now(UTC)
    return spend(session, day_start(now), now + timedelta(seconds=1), by=by, settings=settings)


# ---------------------------------------------------------------- budget guard
def budget_guard(
    session: Session,
    job_name: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> bool:
    """Call at the top of any LLM-calling worker job. True = proceed. When today's
    (UTC) spend is at or over SOVA_LLM_DAILY_BUDGET_USD it audits `llm.budget_exceeded`
    once per day per job and returns False (hard stop, default) or True with the
    audit only (SOVA_LLM_BUDGET_HARD_STOP=0). A budget <= 0 disables the guard.
    Non-LLM jobs must not call this; owner-invoked CLI commands are not guarded but
    their spend counts."""
    s = settings or get_settings()
    budget = float(s.llm_daily_budget_usd)
    if budget <= 0:
        return True
    now = now or datetime.now(UTC)
    today = spend_today(session, now=now, settings=s)
    if today.total_usd < budget:
        return True
    day = day_start(now).date().isoformat()
    already = session.execute(
        select(AuditLog.id)
        .where(
            AuditLog.action == BUDGET_EXCEEDED_ACTION,
            AuditLog.actor_id == job_name,
            AuditLog.context["day"].astext == day,
        )
        .limit(1)
    ).scalar_one_or_none()
    if already is None:
        audit.record(
            session,
            actor_kind="system",
            actor_id=job_name,
            action=BUDGET_EXCEEDED_ACTION,
            object_type="job",
            object_id=job_name,
            context={
                "day": day,
                "spend_usd": round(today.total_usd, 4),
                "budget_usd": budget,
                "hard_stop": bool(s.llm_budget_hard_stop),
                "runs": today.runs,
            },
        )
        session.flush()
        log.warning(
            "LLM daily budget exceeded: $%.4f >= $%.2f (job %s, %s)",
            today.total_usd,
            budget,
            job_name,
            "skipping" if s.llm_budget_hard_stop else "soft mode, running anyway",
        )
    return not bool(s.llm_budget_hard_stop)
