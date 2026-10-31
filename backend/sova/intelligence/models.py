"""...

1. `agents.default_model` for the agent's row (DB) - what `sova agents set-model` writes
   and `sova agents list` shows; audited as `agent.model_changed`.
2. `SOVA_MODEL_OVERRIDES` - per-agent env override, "agent_key=model_id,..." (config).

4. The caller's fallback (`strategies.config.llm_model` for strategy agents).
5. The provider default: `SOVA_BEDROCK_MODEL_ID` on bedrock, `SOVA_OLLAMA_CHAT_MODEL` on
   ollama, nothing on echo (the provider then uses its own default).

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
from sova.models import Agent, AgentRun
from sova.services import audit

log = logging.getLogger(__name__)

MODEL_CHANGED_ACTION = "agent.model_changed"
DEFAULT_SENTINELS = ("default", "none", "-", "")

# agent key -> (display name, agents.kind) for every agent that calls a chat model.
AGENT_REGISTRY: dict[str, tuple[str, str]] = {
    "triage": ("Triage analyst", "research"),
    "research.geopolitics_macro": ("Geopolitics & macro analyst", "research"),
    "research.sector_company": ("Sector & company analyst", "research"),
    "research.flow": ("Flow analyst", "research"),
    "research.chain_of_events": ("Chain-of-events analyst", "research"),
    "research.devils_advocate": ("Devil's advocate", "research"),
    "research.synthesizer": ("Synthesizer", "research"),
    "strategy_elicitor": ("Strategy elicitor", "strategy"),
    "decision.llm": ("Decision-model LLM adapter (sova decision probe)", "research"),
}
# Deprecated single-agent env knobs, kept working as aliases of SOVA_MODEL_OVERRIDES.


def parse_model_overrides(raw: str | None) -> dict[str, str]:
    """...
..."""
    out: dict[str, str] = {}
    for item in str(raw or "").split(","):
        key, sep, value = item.partition("=")
        if sep and key.strip() and value.strip():
            out[key.strip()] = value.strip()
    return out


def provider_default_model(settings: Settings | None = None) -> str | None:
    s = settings or get_settings()
    if s.llm_provider == "bedrock":
        return s.bedrock_model_id or None
    if s.llm_provider == "ollama":
        return s.ollama_chat_model or None
    return None


def _clean(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def explain_model(
    session: Session | None,
    agent_key: str,
    settings: Settings | None = None,
    *,
    fallback: str | None = None,
    legacy_env: str | None = None,
) -> dict[str, Any]:
    """`{"model": ..., "source": ...}` where source is one of db | env_override |
    legacy_env | fallback | provider_default | none. `session=None` skips the DB step."""
    s = settings or get_settings()
    if session is not None:
        row = session.execute(select(Agent).where(Agent.key == agent_key)).scalar_one_or_none()
        if row is not None and _clean(row.default_model):
            return {"model": _clean(row.default_model), "source": "db"}
    overrides = getattr(s, "model_override_map", None)
    if overrides is None:  # a Settings object without the property (tests, old copies)
        overrides = parse_model_overrides(getattr(s, "model_overrides", ""))
    if _clean(overrides.get(agent_key)):
        return {"model": _clean(overrides.get(agent_key)), "source": "env_override"}
    legacy = _clean(legacy_env)
    if legacy is None and agent_key in LEGACY_ENV_ALIASES:
        legacy = _clean(getattr(s, LEGACY_ENV_ALIASES[agent_key], ""))
    if legacy:
        return {"model": legacy, "source": "legacy_env"}
    if _clean(fallback):
        return {"model": _clean(fallback), "source": "fallback"}
    default = provider_default_model(s)
    if default:
        return {"model": default, "source": "provider_default"}
    return {"model": None, "source": "none"}


def resolve_model(
    session: Session | None,
    agent_key: str,
    settings: Settings | None = None,
    *,
    fallback: str | None = None,
    legacy_env: str | None = None,
) -> str | None:
    """The model id `agent_key` should call right now (see the module docstring for
    the precedence). None only when no provider default exists (echo / scripted)."""
    return explain_model(session, agent_key, settings, fallback=fallback, legacy_env=legacy_env)[
        "model"
    ]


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
