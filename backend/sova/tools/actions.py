"""Propose- and launch-tier tools. Neither changes the fund.

- `propose_action` writes a `proposals` row (`sova.api.v1.proposals.draft`) and nothing
  else: the owner accepts or rejects it in Review.
- `propose_memory` writes a PROPOSED note to the caller's owner memory
  (`sova.api.v1.memories.propose`, P5 M4): no agent reads it until the user accepts it in
  Review. It answers with ids and our own words only, never the note's text, so its
  output is trusted.
- `launch_research` queues a research swarm for the worker
  (`sova.api.v1.research.queue_swarm`).

Both callers add their own gate on top of `need`: the chat loop (sova/chat/policy.py)
and the MCP server (`--allow-launch`).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator
from sqlalchemy.orm import Session

from sova.api.v1 import proposals, research
from sova.api.v1.access import Principal
from sova.config import get_settings
from sova.intelligence.memories import READERS
from sova.tools.base import ORIGIN, Need, Tool, ToolArgs, ToolError, ToolResult, ref


class EvidenceRef(ToolArgs):
    kind: str = Field(max_length=40, description="event, prediction, decision, order, ...")
    id: str = Field(max_length=100)


class ProposeActionArgs(ToolArgs):
    action: Literal["pause", "resume", "flatten", "set_target", "theme_merge"]
    strategy: str | None = Field(
        default=None, max_length=100, description="pause, resume, flatten, set_target"
    )
    target_pct: float | None = Field(default=None, ge=0, le=100, description="set_target only")
    keep: str | None = Field(default=None, max_length=60, description="theme_merge: theme id")
    drop: str | None = Field(default=None, max_length=60, description="theme_merge: theme id")
    reason: str = Field(
        min_length=10, max_length=600, description="why, in your words, with the figures"
    )
    evidence: list[EvidenceRef] = Field(
        default_factory=list, max_length=12, description="the rows this rests on"
    )

    @model_validator(mode="after")
    def _only_this_actions_fields(self) -> ProposeActionArgs:
        """A field that belongs to another action is an error, not ignored: `pause` with
        a `target_pct` would otherwise draft a pause while the caller believes it set a
        target."""
        wanted = {
            "theme_merge": ("keep", "drop"),
            "set_target": ("strategy", "target_pct"),
        }.get(self.action, ("strategy",))
        given = [
            name
            for name in ("strategy", "target_pct", "keep", "drop")
            if getattr(self, name) is not None
        ]
        extra = [name for name in given if name not in wanted]
        missing = [name for name in wanted if name not in given]
        if extra:
            raise ValueError(f"{self.action} does not take {', '.join(extra)}")
        if missing:
            raise ValueError(f"{self.action} needs {', '.join(missing)}")
        return self


def _params(args: ProposeActionArgs) -> dict[str, Any]:
    if args.action == "theme_merge":
        return {"keep": args.keep or "", "drop": args.drop or ""}
    params: dict[str, Any] = {"strategy": args.strategy or ""}
    if args.action == "set_target":
        if args.target_pct is None:
            raise ToolError("set_target needs target_pct", code="422")
        params["target_pct"] = args.target_pct
    return params


def propose_action(session: Session, p: Principal, args: ProposeActionArgs) -> ToolResult:
    origin = ORIGIN.get()
    row, created = proposals.draft(
        session,
        p,
        args.action,
        _params(args),
        args.reason,
        [e.model_dump() for e in args.evidence],
        created_by_kind=origin.kind,
        created_by_id=origin.id,
    )
    note = (
        "Drafted. Nothing has changed: the owner accepts or rejects it in Review."
        if created
        else "The same proposal is already waiting for the owner; no second one was written."
    )
    return ToolResult(
        {
            "proposal_id": str(row.id),
            "status": row.status,
            "summary": row.summary,
            "request": (row.payload or {}).get("request"),
            "drafted_against": row.expected,
        },
        refs=[ref("proposal", row.id, row.summary)],
        notes=[note],
        effect={
            "kind": "proposal",
            "proposal_id": str(row.id),
            "action": args.action,
            "summary": row.summary,
            "status": row.status,
            "created": created,
        },
    )


# ------------------------------------------------------------------- memory (M4)
class ProposeMemoryArgs(ToolArgs):
    kind: Literal["preference", "decision", "correction", "fact"]
    text: str = Field(
        min_length=3,
        max_length=500,
        description="the note, in the user's own terms, one or two plain sentences",
    )
    scope: str = Field(
        default="chat",
        min_length=1,
        max_length=100,
        description="who it is for: chat (the default), or one scored agent "
        f"({', '.join(k for k in READERS if k not in ('all', 'chat'))}), or all; only name a "
        "scored agent or all when the user asks for it",
    )
    reason: str = Field(default="", max_length=400, description="why the user wants it remembered")
    evidence: list[EvidenceRef] = Field(
        default_factory=list, max_length=12, description="rows the note is about, if any"
    )


def propose_memory(session: Session, p: Principal, args: ProposeMemoryArgs) -> ToolResult:
    from sova.api.v1 import memories

    origin = ORIGIN.get()
    row, created = memories.propose(
        session,
        p,
        args.kind,
        args.text,
        args.scope,
        args.reason,
        [e.model_dump() for e in args.evidence],
        created_by_id=origin.id,
        via=origin.via,
    )
    scope = memories.scope_label(row.scope)
    if created:
        note = "Proposed. Nothing reads it until the user accepts it in Review."
    elif row.status == "active":
        note = "The user already has this note in force; nothing new was written."
    else:
        note = "The same note is already waiting in Review; no second one was written."
    return ToolResult(
        {
            "memory_id": str(row.id),
            "status": row.status,
            "kind": row.kind,
            "scope": row.scope,
            "created": created,
        },
        refs=[ref("memory", row.id, f"{row.kind} note for {scope}")],
        notes=[note],
        effect={
            "kind": "memory",
            "memory_id": str(row.id),
            "memory_kind": row.kind,
            "scope": row.scope,
            "summary": f"Remember a {row.kind} for {scope}",
            "status": row.status,
            "created": created,
        },
    )


# -------------------------------------------------------------------------- launch
class LaunchResearchArgs(ToolArgs):
    event_id: str = Field(max_length=60, description="the stored event to research")
    reason: str = Field(min_length=3, max_length=400, description="why this is worth a swarm")


def launch_research(session: Session, p: Principal, args: LaunchResearchArgs) -> ToolResult:
    origin = ORIGIN.get()
    done = research.queue_swarm(
        session, p, get_settings(), args.event_id, args.reason, via=origin.via
    )
    return ToolResult(
        {"run_id": done.detail, "state": "queued", "event_id": args.event_id},
        refs=[ref("research_run", done.detail, "research swarm (queued)")],
        notes=[
            "Queued for the worker's next intelligence pass, inside the daily budget and "
            "the per-pass cap. It has not run yet."
        ],
        effect={
            "kind": "launch",
            "run_id": done.detail,
            "event_id": args.event_id,
            "audit_id": done.audit_id,
        },
    )


ACTION_TOOLS: list[Tool] = [
    Tool(
        name="propose_action",
        description=(
            "Draft an owner action for the owner to accept or reject in Review: pause, "
            "resume or flatten a strategy, set a strategy's allocation target, or merge "
            "two themes. It changes nothing by itself. Call it only when the user asks "
            "for the action in this message, and give the figures you rest on as "
            "evidence. Risk limits and allocation bounds cannot be proposed."
        ),
        input_model=ProposeActionArgs,
        tier="propose",
        need=Need(admin=True),
        output_untrusted=False,
        handler=propose_action,
    ),
    Tool(
        name="propose_memory",
        description=(
            "Propose a note for Sova's agents to keep in mind: a preference, a decision, a "
            "correction or a fact about how the user wants things done. It is a proposal: "
            "nothing reads it until the user accepts it in Review. Call it only when the "
            "user asks you in this message to remember something, in their terms. A note "
            "can never change risk limits, allocations, bounds, promotion, live trading or "
            "access, and cannot tell agents to ignore rules: such notes are refused. It "
            "counts as this turn's one proposal, refused or not. It is refused in a chat "
            "that has read news, reports or analysis in any turn: then tell the user to "
            "write the note in Review, Owner notes, or to ask in a new chat."
        ),
        input_model=ProposeMemoryArgs,
        tier="propose",
        need=Need(admin=True, capability="agents", memory=True),
        output_untrusted=False,
        handler=propose_memory,
    ),
    Tool(
        name="launch_research",
        description=(
            "Ask for a research swarm on one stored event. It costs model spend, so the "
            "user confirms it before anything is queued. Call it only when the user asks "
            "for research on that event in this message. Limits: a few launches per UTC "
            "day in total (refused with research_daily_cap once used up), and it is "
            "refused after untrusted content (news, reports, analysis) has been read "
            "since the user's request."
        ),
        input_model=LaunchResearchArgs,
        tier="launch",
        need=Need(admin=True, capability="agents"),
        output_untrusted=False,
        handler=launch_research,
    ),
]
