"""One place that decides which model id an agent calls (owner question 2026-10-31:
"where can I change the model of one run?").

Every model-calling site - triage, the six swarm roles, the macro-event SOP, the strategies that
ask a model, the strategy elicitor, the decision-model LLM adapter - asks
`resolve_model(session, agent_key, settings)` and passes the answer as `model=` to
`call_structured`. Two levels, first hit wins (five levels were collapsed into these on
2026-11-07):
1. `agents.default_model` for the agent's row (DB) - what `sova agents set-model` writes
   and `sova agents list` shows; audited as `agent.model_changed`.
2. The provider default: `SOVA_BEDROCK_MODEL_ID` on bedrock, `SOVA_ANTHROPIC_MODEL_ID` on
   anthropic, `SOVA_OLLAMA_CHAT_MODEL` on ollama, nothing on echo (the provider then uses
   its own default).
A DB override may be written in either Claude dialect ("us.anthropic.claude-haiku-5-5" or
"claude-haiku-5-5"); `provider_model_id` shows it in the active provider's dialect, which is
what the provider would do with it anyway (providers/llm/model_ids.py has the rule). A
non-Claude override on the anthropic provider is returned as written and the provider
refuses it with a message naming the fix.
A caller that needs a one-off model (a CLI `--model`, a test) passes it explicitly instead of
going through routing.

`AGENT_REGISTRY` names the model-calling agents so `sova agents set-model` can create a
row for one that has never run; keys not in the registry and not in the table are
refused (a typo must not silently create a dead agent row).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.config import Settings, get_settings
from sova.execution import manifest
from sova.models import Agent, AgentRun
from sova.providers.llm.model_ids import is_claude_model, to_anthropic_model_id, to_bedrock_model_id
from sova.services import audit

log = logging.getLogger(__name__)

MODEL_CHANGED_ACTION = "agent.model_changed"
DEFAULT_SENTINELS = ("default", "none", "-", "")

# agent key -> (display name, agents.kind) for every agent that calls a chat model.
AGENT_REGISTRY: dict[str, tuple[str, str]] = {
    # The strategies' own agents (`agents:` in strategy.yaml). First, so that one with the name
    # of an agent of the core does not change it.
    **{
        key: (agent.name, agent.kind)
        for m in manifest.manifests().values()
        for key, agent in m.agents.items()
    },
    "triage": ("Triage analyst", "research"),
    "research.geopolitics_macro": ("Geopolitics & macro analyst", "research"),
    "research.sector_company": ("Sector & company analyst", "research"),
    "research.flow": ("Flow analyst", "research"),
    "research.chain_of_events": ("Chain-of-events analyst", "research"),
    "research.devils_advocate": ("Devil's advocate", "research"),
    "research.synthesizer": ("Synthesizer", "research"),
    "strategy_elicitor": ("Strategy elicitor", "strategy"),
    "decision.llm": ("Decision-model LLM adapter (sova decision probe)", "research"),
    "chat.default": ("Chat (the dashboard's conversational agent)", "orchestrator"),
    "chat.reader": ("Chat document reader (no tools)", "research"),
    "review.weekly": ("Self-improvement reviewer (weekly; drafts only)", "research"),
}


def provider_default_model(settings: Settings | None = None) -> str | None:
    s = settings or get_settings()
    if s.llm_provider == "bedrock":
        return s.bedrock_model_id or None
    if s.llm_provider == "anthropic":
        return s.anthropic_model_id or None
    if s.llm_provider == "ollama":
        return s.ollama_chat_model or None
    return None


def provider_model_id(model: str, settings: Settings | None = None) -> str:
    """`model` in the active provider's dialect (Claude ids only; anything else unchanged)."""
    s = settings or get_settings()
    if s.llm_provider == "bedrock":
        return to_bedrock_model_id(model, like=s.bedrock_model_id)
    if s.llm_provider == "anthropic" and is_claude_model(model):
        return to_anthropic_model_id(model)
    return model


def _clean(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def explain_model(
    session: Session | None, agent_key: str, settings: Settings | None = None
) -> dict[str, Any]:
    """`{"model": ..., "source": ...}` where source is one of db | provider_default | none.
    `session=None` skips the DB step."""
    s = settings or get_settings()
    if session is not None:
        row = session.execute(select(Agent).where(Agent.key == agent_key)).scalar_one_or_none()
        if row is not None and _clean(row.default_model):
            return {"model": provider_model_id(_clean(row.default_model), s), "source": "db"}
    default = provider_default_model(s)
    if default:
        return {"model": default, "source": "provider_default"}
    return {"model": None, "source": "none"}


def resolve_model(
    session: Session | None, agent_key: str, settings: Settings | None = None
) -> str | None:
    """The model id `agent_key` should call right now: the agent's DB override, else the
    provider default. None only when no provider default exists (echo / scripted)."""
    return explain_model(session, agent_key, settings)["model"]


def resolve_model_standalone(agent_key: str, settings: Settings | None = None) -> str | None:
    """`resolve_model` for callers that hold no session (the decision LLM adapter built
    by the CLI): opens a short read-only session; an unreachable DB degrades to the
    env / provider-default steps instead of failing the caller."""
    try:
        from sova.db import session_scope

        with session_scope() as session:
            return resolve_model(session, agent_key, settings)
    except Exception as exc:  # DB down: never fail a provider construction on routing
        log.info("model routing without DB for %s: %s", agent_key, type(exc).__name__)
        return resolve_model(None, agent_key, settings)


# ------------------------------------------------------------------- owner ops
def set_agent_model(
    session: Session,
    agent_key: str,
    model_id: str | None,
    *,
    actor_id: str = "owner",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Write `agents.default_model` (None / "default" clears it) and audit
    `agent.model_changed`. Creates the row for a registry agent that has never run;
    refuses unknown keys. Returns {key, before, after, effective, price_known}."""
    from sova.intelligence.agents import ensure_agent
    from sova.intelligence.cost import price_for

    key = agent_key.strip()
    row = session.execute(select(Agent).where(Agent.key == key)).scalar_one_or_none()
    if row is None:
        if key not in AGENT_REGISTRY:
            known = sorted(AGENT_REGISTRY)
            raise KeyError(f"unknown agent {key!r}; model-calling agents: {', '.join(known)}")
        name, kind = AGENT_REGISTRY[key]
        row = ensure_agent(session, key, name, kind)
    wanted = _clean(model_id)
    if wanted is not None and wanted.lower() in DEFAULT_SENTINELS:
        wanted = None
    before = _clean(row.default_model)
    row.default_model = wanted
    session.flush()
    s = settings or get_settings()
    effective = explain_model(session, key, s)
    price_known = price_for(wanted, s)[1] if wanted else True
    audit.record(
        session,
        actor_kind="user",
        actor_id=actor_id,
        action=MODEL_CHANGED_ACTION,
        object_type="agent",
        object_id=str(row.id),
        before={"default_model": before},
        after={"default_model": wanted},
        context={
            "agent_key": key,
            "effective_model": effective["model"],
            "effective_source": effective["source"],
            "price_known": price_known,
        },
    )
    session.flush()
    return {
        "key": key,
        "before": before,
        "after": wanted,
        "effective": effective,
        "price_known": price_known,
    }


def list_agents(
    session: Session,
    settings: Settings | None = None,
    *,
    days: int = 30,
    include_all: bool = False,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """One row per agent: key, kind, default_model (DB), the effective model and its
    source, runs in the last `days` days and priced spend over the same window
    (`cost.spend`, list prices). Default scope: the model-calling agents (registry) plus
    any agent that spent money in the window; `include_all` lists every agents row."""
    from sova.intelligence.cost import spend

    s = settings or get_settings()
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    rows = {a.key: a for a in session.execute(select(Agent)).scalars()}
    run_counts = dict(
        session.execute(
            select(AgentRun.agent_id, func.count(AgentRun.id))
            .where(AgentRun.started_at >= since)
            .group_by(AgentRun.agent_id)
        ).all()
    )
    spent = {r.key: r.cost_usd for r in spend(session, since, now, by="agent", settings=s).rows}
    keys = set(rows) if include_all else (set(AGENT_REGISTRY) | {k for k, v in spent.items() if v})
    out: list[dict[str, Any]] = []
    for key in sorted(keys):
        row = rows.get(key)
        effective = explain_model(session, key, s)
        out.append(
            {
                "key": key,
                "kind": row.kind if row else AGENT_REGISTRY.get(key, ("", "?"))[1],
                "default_model": _clean(row.default_model) if row else None,
                "effective_model": effective["model"],
                "source": effective["source"],
                "runs": int(run_counts.get(row.id, 0)) if row else 0,
                "spend_usd": round(float(spent.get(key, 0.0)), 4),
                "exists": row is not None,
                "llm": key in AGENT_REGISTRY,
            }
        )
    out.sort(key=lambda r: (-r["spend_usd"], -r["runs"], r["key"]))
    return out
