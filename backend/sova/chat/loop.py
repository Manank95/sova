"""One chat turn: `begin_turn` checks and records the request, `stream_turn` runs the
tool loop and yields the stream's events, and whatever happens the turn is closed.

Why two steps: everything that can refuse a message (no chat on the plan, previewing
another user, a session that is not the caller's, a turn already running, the budget)
is decided in `begin_turn`, before a single row is written and before the HTTP response
starts, so a refusal is an ordinary status code. Only then does the stream begin.

Database sessions are short and never open across a model call: `session_factory()`
(`sova.db.session_scope` in production) is entered for each read or write and left
before the provider is called or the generator yields.

Caps, all hard (config `SOVA_CHAT_*`): model calls per turn, tool calls per turn, output
tokens per model call, wall-clock seconds per turn. When one is reached the model is
told and gets one more call to answer with what it has.

Clock: the turn's deadline is read on every event of a model call (the adapters send a
`Heartbeat` while the model thinks or writes a tool input, so a silent call is still
checked), around every tool and around the reader. Each model call and each reader call
is given what is left of the turn as its network timeout and makes one attempt, so a
provider that never answers ends the turn at its deadline. What is NOT bounded: a call
whose stream goes quiet part-way is noticed after at most the time that was left when
that call began (a network read timeout, not a total), and a tool's own database work.

Cancel: `POST .../cancel` sets `chat_sessions.cancel_requested_at`. The turn reads it
before each model call, after each tool, and about once a second during a model call. A
call stopped mid-stream is metered from what was seen (the provider's early input count
when it gave one, else an estimate, and an estimate of the text produced), marked
`estimated`.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal
from sova.api.v1.schemas import (
    ChatCitationEvent,
    ChatDoneEvent,
    ChatErrorEvent,
    ChatLaunchEvent,
    ChatMessageBody,
    ChatProposalEvent,
    ChatTextEvent,
    ChatToolCallEvent,
    ChatToolResultEvent,
    ChatUsageEvent,
)
from sova.chat import keys, metering, prompt, reader, sessions
from sova.chat.policy import PENDING_LAUNCH_TTL, TurnPolicy, allowed_tiers
from sova.config import Settings, get_settings
from sova.db import session_scope
from sova.intelligence.llm_json import merge_usage_by_model, usage_totals
from sova.models import AgentRun, ChatMessage, ChatSession, Event
from sova.providers.base import (
    RUNNABLE_STOP,
    STOP_END,
    STOP_MAX_TOKENS,
    STOP_REFUSAL,
    ChatStreamError,
    StopEvent,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolChatUnsupported,
    ToolSpec,
    UsageEvent,
)
from sova.tools import base as tool_base
from sova.tools import registry as tool_registry
from sova.tools.base import Origin, Tool, ToolError, ToolResult

log = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]
StreamItem = tuple[str, BaseModel]
CANCEL_POLL_S = 1.0
STALE_RUNNING = sessions.STALE_RUNNING  # 60 s past when a turn was last known alive
# How long past the turn timeout a turn inside one tool keeps beating (`_heartbeat`).
# 120 s: the slowest thing a tool does is the no-tools reader's model call, itself given
# what is left of the turn as its timeout, so a tool still running two minutes past the
# deadline is wedged, not slow. With the 60 s stale window the user's next message is
# refused for at most timeout + 180 s (270 s by default) without a cancel, and for the
# stale window alone after one.
HEARTBEAT_MAX_S = 120.0
RUNNING_SWEEP = 50
CHARS_PER_TOKEN = 3.2  # for the estimate of a call stopped mid-stream only
OUT_OF_BUDGET = (
    "the tool budget of this turn is used up: answer now with what you have, and say "
    "what you could not check"
)


@dataclass
class Turn:
    """Everything `stream_turn` needs, loaded by `begin_turn`. Holds no DB session."""

    principal: Principal
    session_id: uuid.UUID
    user_message_id: uuid.UUID
    message_id: uuid.UUID  # the assistant message
    run_id: uuid.UUID
    system: list[dict[str, Any]]
    history: list[dict[str, Any]]
    user_text: str
    refbook: prompt.RefBook
    policy: TurnPolicy
    tools: list[Tool]
    model: str | None
    reader_model: str | None
    reader_skill: str
    provider: keys.ResolvedProvider
    settings: Settings
    session_factory: SessionFactory
    month_spent: float  # at the start of the turn, without this turn
    month_allowance: float | None
    memory_ids: list[str] = field(default_factory=list)  # owner notes the turn is shown
    started: float = field(default_factory=time.monotonic)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    confirmed_launch: dict[str, Any] | None = None
    # A pending launch this message settled without running it: "expired" (confirmed
    # after its 30 minutes), "refused" (a `confirm_launch` that matches nothing pending)
    # or "unconfirmed" (an ordinary message while one was pending). "" = none.
    dropped_launch: str = ""
    dropped: dict[str, Any] | None = None  # the pending launch that was dropped, if any
    polled: float = 0.0  # when the cancel flag was last read
    deadline: float = 0.0  # monotonic; set when the stream starts


# ----------------------------------------------------------------------------- begin
def _refuse(status: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status, detail=detail)


def begin_turn(
    p: Principal,
    raw_session_id: str,
    body: ChatMessageBody,
    *,
    session_factory: SessionFactory = session_scope,
    settings: Settings | None = None,
    provider: keys.ResolvedProvider | None = None,
    now: datetime | None = None,
) -> Turn:
    """Check the request, then record it: the user's message, an assistant message in
    state `running`, and the turn's `agent_runs` row (agent `chat.default`, with the
    user). Raises HTTPException before anything is written: 403 (no chat, or previewing),
    404 (not the caller's session), 409 (a turn is already running), 429 (the daily
    budget or the monthly allowance is used up), 503 (no provider that can run tools)."""
    from sova.intelligence.agents import ensure_agent, start_run
    from sova.intelligence.cost import budget_guard
    from sova.intelligence.models import AGENT_REGISTRY, resolve_model

    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    sessions.ensure_chat(p)
    words = prompt.redact_secrets(body.content).strip()
    if not words:
        raise _refuse(422, "the message is empty")
    with session_factory() as session:  # not the caller's session: 404 before anything else
        sessions.owned(session, p, raw_session_id)
    if provider is None:
        try:
            provider = keys.provider_for(p, settings)
        except ToolChatUnsupported as exc:
            raise _refuse(503, str(exc)) from exc

    over_daily = False
    busy = ""
    with session_factory() as session:
        # One turn per USER at a time, decided under a per-user lock held for this short
        # transaction: two requests in two chats cannot both pass the checks below, so a
        # user cannot outrun their allowance (or the daily stop) by opening five chats.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"chat:{p.user.id}"}
        )
        row = sessions.owned(session, p, raw_session_id, lock=True)
        timeout = timedelta(seconds=float(settings.chat_turn_timeout_s))
        running = session.execute(
            select(ChatMessage, ChatSession.id)
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .where(ChatSession.user_id == uuid.UUID(p.user.id), ChatMessage.status == "running")
            .limit(RUNNING_SWEEP)  # one turn per user: more than one row is debris
        ).all()
        for old, old_session in running:
            if sessions.alive(old, timeout, now):
                busy = (
                    "a reply is still being written in this conversation"
                    if old_session == row.id
                    else "a reply is still being written in another chat"
                )
                continue
            _abandon(session, old, now)  # its process went away mid-turn
        usage = metering.usage(session, p, settings, now)
        if busy:
            refusal = ""
        elif not usage.available:
            over_daily = usage.reason_code == "daily_budget"
            refusal = usage.reason
        else:
            refusal = ""
            session_id = row.id
            actions_enabled = bool(row.actions_enabled)
            pending = row.pending_launch if isinstance(row.pending_launch, dict) else None
            earlier = sessions.messages_of(session, row.id, 60)
            session_tainted = row.read_untrusted_at is not None
            chat_skill, chat_version = prompt.skill_text(session, prompt.CHAT_SKILL)
            reader_skill, reader_version = prompt.skill_text(session, prompt.READER_SKILL)
            model = resolve_model(session, metering.CHAT_AGENT, settings)
            reader_model = resolve_model(session, metering.READER_AGENT, settings)
            notes = prompt.memory_block(session, p)

            # Any next message settles a pending launch. A confirmed one is cleared by
            # the transaction that queues it (`_run_confirmed_launch`), not here: a
            # stream that never starts must not lose it. Everything else is dropped now,
            # and the stream says so (`dropped_launch`).
            confirmed = None
            dropped = ""
            if pending:
                matches = bool(body.confirm_launch) and body.confirm_launch == pending.get("token")
                if matches and _pending_age(pending, now) <= PENDING_LAUNCH_TTL:
                    confirmed = pending
                else:
                    if matches:
                        dropped = "expired"
                    else:
                        dropped = "refused" if body.confirm_launch else "unconfirmed"
                    row.pending_launch = None
            elif body.confirm_launch:
                dropped = "refused"
            row.cancel_requested_at = None
            row.updated_at = now
            if not row.title:
                row.title = sessions.clean_title(words, sessions.FIRST_MESSAGE_TITLE_MAX)

            agent = ensure_agent(session, metering.CHAT_AGENT, *AGENT_REGISTRY[metering.CHAT_AGENT])
            user_message = ChatMessage(
                session_id=row.id, role="user", content=words, status="complete", created_at=now
            )
            session.add(user_message)
            session.flush()
            run = start_run(
                session,
                agent,
                "manual",
                {
                    "chat_session_id": str(row.id),
                    "user_message_id": str(user_message.id),
                    "chars": len(words),
                    "route": (prompt.redact(body.context.route)[0][:200] if body.context else None),
                    "skill_versions": {
                        prompt.CHAT_SKILL: chat_version,
                        prompt.READER_SKILL: reader_version,
                    },
                    "model": model,
                    "key_source": provider.source,
                    **notes.run_input(),
                },
            )
            run.user_id = uuid.UUID(p.user.id)
            assistant = ChatMessage(
                session_id=row.id,
                role="assistant",
                content="",
                status="running",
                agent_run_id=run.id,
                # One microsecond later: the two rows of a turn must sort user first.
                created_at=now + timedelta(microseconds=1),
            )
            session.add(assistant)
            session.flush()
            ids = (user_message.id, assistant.id, run.id)
    if busy:  # after the scope, so the sweep of abandoned turns above is kept
        raise _refuse(409, busy)
    if refusal:
        if over_daily:  # the audit row a budget stop always leaves, once a day
            with session_factory() as session:
                budget_guard(session, "chat", settings=settings, now=now)
        raise _refuse(429, refusal)

    try:
        return _build_turn(
            p,
            body,
            words,
            ids=ids,
            session_id=session_id,
            actions_enabled=actions_enabled,
            session_tainted=session_tainted,
            chat_skill=chat_skill,
            notes=notes,
            earlier=earlier,
            now=now,
            common={
                "model": model,
                "reader_model": reader_model,
                "reader_skill": reader_skill,
                "provider": provider,
                "settings": settings,
                "session_factory": session_factory,
                "month_spent": usage.month_spent_usd,
                "month_allowance": usage.month_allowance_usd,
                "confirmed_launch": confirmed,
                "dropped_launch": dropped,
                "dropped": pending if dropped and pending else None,
            },
        )
    except Exception as exc:
        # The rows are written; without this the reply would read `running` (and block
        # the user's next message) until the stale sweep.
        _close_rows(session_factory, session_id, ids[1], ids[2], exc)
        raise


def _build_turn(
    p: Principal,
    body: ChatMessageBody,
    words: str,
    *,
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID],
    session_id: uuid.UUID,
    actions_enabled: bool,
    session_tainted: bool,
    chat_skill: str,
    notes: Any,
    earlier: list[ChatMessage],
    now: datetime,
    common: dict[str, Any],
) -> Turn:
    settings: Settings = common["settings"]
    policy = TurnPolicy(
        actions_enabled=actions_enabled, tiers=allowed_tiers(p), session_tainted=session_tainted
    )
    tools = [t for t in tool_registry.tools_for(p) if policy.offered(t)]
    has_actions = any(t.tier != "read" for t in tools)
    if has_actions:
        actions = "available (drafts only; see Actions)"
    elif not actions_enabled and p.is_admin:
        actions = "switched off for this conversation"
    else:
        actions = "not available to this user"
    context = prompt.context_block(body.context)
    return Turn(
        principal=p,
        session_id=session_id,
        user_message_id=ids[0],
        message_id=ids[1],
        run_id=ids[2],
        system=[
            {"role": "system", "content": chat_skill, "cache": True},
            {"role": "system", "content": prompt.viewer_block(p, actions, now) + "\n" + notes.text},
        ],
        history=prompt.history(
            earlier, int(settings.chat_history_messages), int(settings.chat_history_chars)
        ),
        user_text=(context + "\n" if context else "") + words,
        refbook=prompt.RefBook(prompt.known_refs(earlier)),
        policy=policy,
        tools=tools,
        memory_ids=list(notes.ids),
        started_at=now,
        **common,
    )


def _close_rows(
    session_factory: SessionFactory,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    run_id: uuid.UUID,
    exc: BaseException,
) -> None:
    """Close the rows of a turn that could not be set up (no `Turn` exists yet)."""
    try:
        with session_factory() as session:
            now = datetime.now(UTC)
            message = session.get(ChatMessage, message_id)
            if message is not None and message.status == "running":
                message.status = "error"
            run = session.get(AgentRun, run_id)
            if run is not None and run.status == "running":
                run.status = "failed"
                run.finished_at = now
                run.error = f"{type(exc).__name__}: {_excerpt(str(exc), 200)}"
                run.output = {**(run.output or {}), "status": "error", "stop": "setup"}
    except Exception:
        log.exception("could not close chat turn %s", message_id)


_alive_at = sessions.alive_until  # the rule lives beside `ChatMessageOut.alive`


def read_untrusted(calls: list[dict[str, Any]]) -> bool:
    """Do these stored tool-call summaries hold a successful call of a tool whose output
    is untrusted (policy rule 5)? The fact `chat_sessions.read_untrusted_at` records."""
    untrusted = {t.name for t in tool_registry.TOOLS.values() if t.output_untrusted}
    return any(c.get("ok") is True and c.get("name") in untrusted for c in calls or [])


def _abandon(session: Session, message: ChatMessage, now: datetime) -> None:
    """Close a turn whose process went away: the message, and its run, which would
    otherwise read `running` for ever. The run keeps the usage its last checkpoint
    recorded, so what the dead turn cost stays in the ledger."""
    message.status = "error"
    run = session.get(AgentRun, message.agent_run_id) if message.agent_run_id else None
    if run is not None and run.status == "running":
        run.status = "failed"
        run.finished_at = now
        run.error = "abandoned: the process running this turn stopped before it finished"
        run.output = {**(run.output or {}), "status": "error", "stop": "abandoned"}
        message.tokens_in, message.tokens_out = run.tokens_in, run.tokens_out
        message.cost_usd = run.cost_usd


def _pending_age(pending: dict[str, Any], now: datetime) -> timedelta:
    try:
        return now - datetime.fromisoformat(pending["created_at"])
    except (KeyError, ValueError, TypeError):
        return timedelta(days=365)


# ---------------------------------------------------------------------------- stream
@dataclass
class _State:
    text: list[str] = field(default_factory=list)  # one entry per model call that spoke
    calls: list[dict[str, Any]] = field(default_factory=list)  # tool-call summaries
    usage: dict[str, dict[str, int]] = field(default_factory=dict)
    model: str | None = None
    tool_calls: int = 0
    status: str = "complete"
    stop: str = ""
    error: str | None = None
    estimated: bool = False
    backup: bool = False

    def drafted(self) -> bool:
        """A propose or launch call of this turn went through (a draft in Review, a
        launch request, a queued run): what a later failure does not undo."""
        return any(c.get("ok") and c.get("tier") in ("propose", "launch") for c in self.calls)

    def answer(self) -> str:
        return "\n\n".join(t.strip() for t in self.text if t.strip())


def _args_summary(arguments: dict[str, Any] | None) -> str:
    parts = []
    for key, value in (arguments or {}).items():
        if value in (None, "", [], {}):
            continue
        shown = value if isinstance(value, str | int | float | bool) else json.dumps(value)
        parts.append(f"{key}={' '.join(str(shown).split())[:60]}")
    return ", ".join(parts)[:200]


def _result_summary(result: ToolResult) -> str:
    """Counts and our own notes only: never a headline or any other fetched text."""
    data = result.data
    rows = None
    if isinstance(data, list):
        rows = len(data)
    elif isinstance(data, dict):
        for key in ("items", "rows", "groups", "bars"):
            if isinstance(data.get(key), list):
                rows = len(data[key])
                break
    parts = [f"{rows} row(s)"] if rows is not None else []
    if result.refs:
        parts.append(f"{len(result.refs)} citable")
    if result.truncated:
        parts.append("partial")
    return ", ".join(parts) or "ok"


class _Cancelled(Exception):
    pass


class _TimedOut(Exception):
    pass


# What a reply that did not end normally means, in plain words. Any stop reason that is
# not `end_turn`, `tool_use`, `max_tokens` or `refusal` lands here: the turn ends with an
# `error` event, never as if it were a complete answer.
STOPPED = {
    "model_context_window_exceeded": "This conversation has grown too long for the model. "
    "Start a new chat.",
    "pause_turn": "The model paused a step that this chat cannot resume. Please ask again.",
    "malformed_tool_use": "The model produced a malformed tool call. Please ask again.",
    "malformed_model_output": "The model's reply was malformed. Please ask again.",
}


def _block(name: str, body: dict[str, Any]) -> str:
    """A result block of our own (an error, a status), escaped like every other block."""
    text = tool_base.escape(json.dumps(body, separators=(",", ":"), ensure_ascii=False))
    return f'<tool_result tool="{name}" trust="sova">\n{text}\n</tool_result>'


def _note(text_: str) -> str:
    return "<sova_note>" + tool_base.escape(" ".join(text_.split())) + "</sova_note>\n"


def _excerpt(raw: str, n: int = 60) -> str:
    """A short, escaped piece of model output for a log or a summary: never the lot."""
    return json.dumps(raw[:n], ensure_ascii=True)


def _check(turn: Turn, deadline: float, *, poll: bool = True) -> None:
    """Raise when the turn has run out of time or the user asked it to stop. Called on
    every stream event, around every tool and around the reader; the database read for
    the cancel flag happens at most once per CANCEL_POLL_S."""
    now = time.monotonic()
    if now > deadline:
        raise _TimedOut()
    if poll and now - turn.polled >= CANCEL_POLL_S:
        turn.polled = now
        if _cancel_requested(turn):
            raise _Cancelled()


def _cancel_requested(turn: Turn) -> bool:
    with turn.session_factory() as session:
        at = session.execute(
            select(ChatSession.cancel_requested_at).where(ChatSession.id == turn.session_id)
        ).scalar_one_or_none()
    return at is not None


def _spent(turn: Turn, state: _State) -> float:
    return metering.cost_of(state.usage, turn.settings)


def _usage_output(state: _State) -> dict[str, Any]:
    totals = usage_totals(state.usage)
    if not any(totals.values()):
        return {}
    return {"_usage": totals, "_usage_by_model": state.usage, "_model": state.model}


def _checkpoint(turn: Turn, state: _State) -> None:
    """Write what the turn has cost so far onto its run, while it is still running. The
    cost ledger reads it at once, so the limits below, another process and the sweep of
    an abandoned turn all see spend that has already happened."""
    totals = usage_totals(state.usage)
    with turn.session_factory() as session:
        run = session.get(AgentRun, turn.run_id)
        if run is not None and run.status == "running":
            run.output = {**(run.output or {}), **_usage_output(state)}
            run.tokens_in = totals["input"] + totals["cache_read"] + totals["cache_write"]
            run.tokens_out = totals["output"]
            run.cost_usd = Decimal(str(round(_spent(turn, state), 6)))


def _over_budget(turn: Turn, state: _State) -> str | None:
    """The limits again, between model calls, READ FROM THE DATABASE: this turn's own
    spend is there (`_checkpoint`), and so is whatever else was spent meanwhile."""
    with turn.session_factory() as session:
        view = metering.usage(session, turn.principal, turn.settings)
    if view.reason_code == "monthly_allowance":
        return "this month's chat allowance is used up"
    if view.reason_code == "daily_budget":
        return "today's model budget is used up"
    return None


def _add_usage(state: _State, event: UsageEvent, *, estimated_out: int | None = None) -> None:
    usage = event.as_usage()
    if estimated_out is not None:
        usage["output"] = max(usage["output"], estimated_out)
    prompt_tokens = usage["input"] + usage["cache_read"] + usage["cache_write"]
    merge_usage_by_model(
        state.usage, {event.model: {**usage, "calls": 1, "max_prompt": prompt_tokens}}
    )
    state.model = event.model
    if event.raw.get("backup_for"):
        state.backup = True


def _estimate_input(messages: list[dict[str, Any]]) -> int:
    chars = 0
    for m in messages:
        chars += len(str(m.get("content") or ""))
        for r in m.get("results") or []:
            chars += len(str(r.get("content") or ""))
    return int(chars / CHARS_PER_TOKEN)


def _pending_launch(turn: Turn, tool: Tool, call: ToolCall) -> tuple[dict[str, Any], str]:
    """Record a launch the model asked for. Nothing is queued: the session keeps what
    would be launched until the user's next request confirms it or drops it."""
    try:
        args = tool.input_model.model_validate(call.arguments or {})
    except ValidationError as exc:
        raise ToolError(f"invalid arguments ({exc.error_count()} problem(s))", code="422") from exc
    with turn.session_factory() as session:
        try:
            event = session.get(Event, uuid.UUID(str(args.event_id)))
        except ValueError:
            event = None
        if event is None:
            raise ToolError("no such event", code="404")
        title = " ".join((event.title or "").split())[:120]
        from sova.api.v1.news import flagged as injection_flagged

        pending = {
            "token": uuid.uuid4().hex,
            "tool": tool.name,
            "args": args.model_dump(),
            "summary": f"Research swarm on event: {title}",
            "created_at": datetime.now(UTC).isoformat(),
            "message_id": str(turn.message_id),
            # The title above is fetched text: the confirm card marks a flagged one.
            "flagged": bool(injection_flagged(event.attrs)),
        }
        row = session.get(ChatSession, turn.session_id)
        row.pending_launch = pending
    note = (
        "Not queued yet. The user has been shown this request and must confirm it; it "
        "runs only if they do. Tell them so in one sentence."
    )
    return pending, note


def _run_confirmed_launch(turn: Turn, state: _State) -> Iterator[StreamItem]:
    """The user's request carried the token of the pending launch: run it now, in code,
    before the model is called. The model is only told what happened. The pending
    request is cleared in the transaction that queues the run, under the session's row
    lock: queued and cleared together, or neither."""
    pending = turn.confirmed_launch or {}
    flagged = pending.get("flagged") if isinstance(pending.get("flagged"), bool) else None
    tool = tool_registry.get(str(pending.get("tool")))
    call_id = f"confirm-{str(pending.get('token'))[:8]}"
    summary = str(pending.get("summary") or "")
    args = pending.get("args") or {}
    started = time.monotonic()
    try:
        if tool is None or tool.tier != "launch" or not turn.policy.offered(tool):
            raise ToolError("launching is not available in this conversation", code="403")
        with turn.session_factory() as session:
            row = session.execute(
                select(ChatSession).where(ChatSession.id == turn.session_id).with_for_update()
            ).scalar_one_or_none()
            waiting = row.pending_launch if row is not None else None
            if not isinstance(waiting, dict) or waiting.get("token") != pending.get("token"):
                raise ToolError("this request is no longer waiting for confirmation", code="409")
            result = tool_base.run(
                tool,
                session,
                turn.principal,
                args,
                Origin(kind="chat_message", id=str(turn.message_id), via="chat"),
            )
            row.pending_launch = None
    except ToolError as exc:
        _settle_pending(turn, str(pending.get("token")))  # refused is settled too
        state.calls.append(
            {
                "id": call_id,
                "name": str(pending.get("tool")),
                "tier": "launch",
                "args": _args_summary(args),
                "ok": False,
                "summary": str(exc)[:300],
                "refs": [],
                "ms": int((time.monotonic() - started) * 1000),
            }
        )
        yield (
            "launch",
            ChatLaunchEvent(
                status="refused",
                summary=f"{summary}: {exc}"[:400],
                event_id=args.get("event_id"),
                flagged=flagged,
            ),
        )
        turn.user_text = (
            _note(f"The user confirmed the launch, but it was refused: {exc}") + turn.user_text
        )
        return
    effect = result.effect or {}
    refs = turn.refbook.number(result.refs, untrusted=False)
    state.calls.append(
        {
            "id": call_id,
            "name": tool.name,
            "tier": "launch",
            "args": _args_summary(args),
            "ok": True,
            "summary": "queued for the worker",
            "refs": refs,
            "ms": int((time.monotonic() - started) * 1000),
        }
    )
    yield (
        "launch",
        ChatLaunchEvent(
            status="queued",
            summary=summary,
            run_id=effect.get("run_id"),
            event_id=effect.get("event_id"),
            flagged=flagged,
        ),
    )
    turn.user_text = (
        _note(
            f"The user confirmed the launch. Research run {effect.get('run_id')} is queued "
            f"for the worker's next intelligence pass (event {effect.get('event_id')}). It "
            "has not run yet."
        )
        + turn.user_text
    )


def _settle_pending(turn: Turn, token: str) -> None:
    """Clear the session's pending launch if it is still the one with `token`."""
    with turn.session_factory() as session:
        row = session.execute(
            select(ChatSession).where(ChatSession.id == turn.session_id).with_for_update()
        ).scalar_one_or_none()
        waiting = row.pending_launch if row is not None else None
        if isinstance(waiting, dict) and waiting.get("token") == token:
            row.pending_launch = None


EXPIRED_LAUNCH = (
    "That research request expired (a request can be confirmed for 30 minutes) and was "
    "not queued. Ask for it again to get a new one."
)
NO_SUCH_LAUNCH = (
    "That confirmation did not match a research request waiting in this chat. Nothing was queued."
)
DROPPED_NOTES = {
    "expired": "The user pressed confirm on a research launch, but that request had expired. "
    "NOTHING was queued. Say so plainly; if they still want it they must ask for it again.",
    "refused": "The user pressed confirm on a research launch, but no such request was "
    "waiting (it was already settled or replaced). NOTHING was queued. Say so plainly.",
    "unconfirmed": "A research launch was waiting for the user's confirmation. This message "
    "did not carry that confirmation (only the Queue research button does), so the request "
    "was dropped and NOTHING was queued. Do not say or imply that research was started.",
}


def _dropped_launch(turn: Turn) -> Iterator[StreamItem]:
    """A pending launch this message settled without running it: the user is shown that
    nothing was queued (when they pressed confirm), and the model is told in a fixed
    sentence so it cannot answer "queued"."""
    kind = turn.dropped_launch
    if kind in ("expired", "refused"):
        was = turn.dropped or {}
        expired = kind == "expired"
        flagged = was.get("flagged") if isinstance(was.get("flagged"), bool) else None
        yield (
            "launch",
            ChatLaunchEvent(
                status="expired" if expired else "refused",
                summary=EXPIRED_LAUNCH if expired else NO_SUCH_LAUNCH,
                event_id=(was.get("args") or {}).get("event_id") if expired else None,
                flagged=flagged if expired else None,
            ),
        )
    if kind in DROPPED_NOTES:
        turn.user_text = _note(DROPPED_NOTES[kind]) + turn.user_text


def _execute(turn: Turn, state: _State, call: ToolCall) -> tuple[dict[str, Any], list[StreamItem]]:
    """Run one tool call. Returns the result message for the model and the stream events
    (`tool_result`, and `proposal` / `launch` when the call had that effect)."""
    events: list[StreamItem] = []
    started = time.monotonic()
    tool = tool_registry.get(call.name)
    offered = tool is not None and any(t.name == call.name for t in turn.tools)
    tier = tool.tier if tool is not None else "read"
    summary: dict[str, Any] = {
        "id": call.id,
        "name": call.name,
        "tier": tier,
        "args": _args_summary(call.arguments),
        "ok": False,
        "summary": "",
        "refs": [],
        "truncated": False,
    }
    content = ""
    result: ToolResult | None = None
    invalid_input = False
    try:
        _check(turn, turn.deadline)
        if not offered or tool is None:
            raise ToolError(f"there is no tool named '{call.name}'", code="404")
        if call.invalid or call.arguments is None:
            invalid_input = True
            raise ToolError(call.invalid or "the tool input is not valid JSON", code="422")
        if state.tool_calls >= int(turn.settings.chat_max_tool_calls):
            raise ToolError(OUT_OF_BUDGET, code="429")
        state.tool_calls += 1
        refused = turn.policy.refusal(tool)
        if refused:
            raise ToolError(refused, code="403")
        turn.policy.attempt(tool)
        if tool.tier == "launch":
            denied = tool_base.authorize(tool, turn.principal)
            if denied:
                raise ToolError(denied, code="403")
            pending, note = _pending_launch(turn, tool, call)
            turn.policy.record(tool, True)
            summary |= {"ok": True, "summary": "waiting for the user's confirmation"}
            events.append(
                (
                    "launch",
                    ChatLaunchEvent(
                        status="needs_confirmation",
                        summary=pending["summary"],
                        token=pending["token"],
                        event_id=pending["args"].get("event_id"),
                        flagged=pending["flagged"],
                    ),
                )
            )
            content = _block(tool.name, {"status": "needs_confirmation", "note": note})
        else:
            with turn.session_factory() as session:
                result = tool_base.run(
                    tool,
                    session,
                    turn.principal,
                    call.arguments,
                    Origin(kind="chat_message", id=str(turn.message_id), via="chat"),
                )
            if result.document is not None:
                result = _read(turn, state, result)
            refs = turn.refbook.number(result.refs, untrusted=tool.output_untrusted)
            turn.policy.record(tool, True)
            content = tool_base.render(tool, result, refs=prompt.for_model(refs))
            summary |= {
                "ok": True,
                "summary": _result_summary(result),
                "refs": refs,
                "truncated": result.truncated,
            }
            effect = result.effect or {}
            if effect.get("kind") == "memory":
                summary["summary"] = "proposed for the owner's review"
                events.append(
                    (
                        "proposal",
                        ChatProposalEvent(
                            kind="memory",
                            proposal_id=effect["memory_id"],
                            action=effect["memory_kind"],
                            summary=effect["summary"],
                            status=effect["status"],
                        ),
                    )
                )
            if effect.get("kind") == "proposal":
                summary["summary"] = "drafted for the owner's review"
                events.append(
                    (
                        "proposal",
                        ChatProposalEvent(
                            proposal_id=effect["proposal_id"],
                            action=effect["action"],
                            summary=effect["summary"],
                            status=effect["status"],
                        ),
                    )
                )
    except ToolError as exc:
        summary["summary"] = str(exc)[:300]
        error: dict[str, Any] = {"error": str(exc)[:600]}
        if invalid_input:
            # The model gets its own input back so it can repair it; the stored summary
            # and the UI get only a short escaped excerpt.
            error["INVALID_JSON"] = call.raw[:500]
            summary["summary"] = f"{exc} (received {_excerpt(call.raw)})"
        content = _block(re.sub(r"[^A-Za-z0-9_]", "", call.name)[:60] or "tool", error)
    summary["ms"] = int((time.monotonic() - started) * 1000)
    state.calls.append(summary)
    events.insert(
        0,
        (
            "tool_result",
            ChatToolResultEvent(
                id=call.id,
                name=call.name,
                ok=summary["ok"],
                summary=summary["summary"],
                refs=prompt.chat_refs(summary["refs"]),
                truncated=summary["truncated"],
                ms=summary["ms"],
            ),
        ),
    )
    message = {
        "id": call.id,
        "name": call.name,
        "content": content,
        "is_error": not summary["ok"],
    }
    return message, events


def _read(turn: Turn, state: _State, result: ToolResult) -> ToolResult:
    """The document-reader step: a model call with NO tools turns the document into a
    few validated findings; the tool-holding model never sees the text. The call cannot
    be interrupted, so the clock and the cancel flag are read before it and after it.
    Whatever the reader's provider does, the tokens it reported are recorded and the
    tool-holding model gets one fixed sentence. The reader's own calls get what is left
    of the turn as their timeout (`reader.read_document`)."""
    _check(turn, turn.deadline)
    question = (result.data or {}).get("question") if isinstance(result.data, dict) else ""
    found, usage, error = reader.read_document(
        turn.provider.llm,
        turn.reader_skill,
        str(question or "what does this report say?"),
        result.document or "",
        model=turn.reader_model,
        max_tokens=int(turn.settings.chat_reader_max_tokens),
        remaining=lambda: turn.deadline - time.monotonic(),
    )
    merge_usage_by_model(state.usage, usage)
    if usage:
        _checkpoint(turn, state)
    _check(turn, turn.deadline)
    if error or found is None:
        raise ToolError(error or reader.UNREADABLE, code="502")
    data = dict(result.data) if isinstance(result.data, dict) else {}
    data.pop("question", None)
    data["reader"] = found
    notes = list(result.notes) + [
        "read by a separate reader with no tools; these are its findings, not the text"
    ]
    return ToolResult(data=data, refs=result.refs, notes=notes, truncated=result.truncated)


def _finish(turn: Turn, state: _State) -> tuple[list[dict[str, Any]], float, dict[str, int]]:
    """Close the turn in the database: the assistant message, the run, the session. A
    turn that was closed already keeps its stored state and gets its usage only."""
    answer = state.answer()
    cited = turn.refbook.cited(answer)
    totals = usage_totals(state.usage)
    cost = _spent(turn, state)
    now = datetime.now(UTC)
    output: dict[str, Any] = {
        "message_id": str(turn.message_id),
        "status": state.status,
        "stop": state.stop,
        "tools": [{"name": c["name"], "ok": c["ok"], "ms": c["ms"]} for c in state.calls],
        "citations": len(cited),
        "chars": len(answer),
    }
    output |= _usage_output(state)
    if state.estimated:
        output["usage_estimated"] = True
    if state.backup:
        output["backup_provider"] = True
    with turn.session_factory() as session:
        message = session.get(ChatMessage, turn.message_id)
        if message is not None and message.status != "running":
            # Already closed by someone else: the sweep of a later request took this
            # turn for dead (`_abandon`), or setup failed (`_close_rows`). What is stored
            # stands - a later turn may already have been built on it. Only what this
            # turn cost is recorded, on the message and on the run.
            state.status, state.stop = "error", "abandoned"
            message.tokens_in = totals["input"] + totals["cache_read"] + totals["cache_write"]
            message.tokens_out = totals["output"]
            message.cost_usd = Decimal(str(round(cost, 6)))
            run = session.get(AgentRun, turn.run_id)
            if run is not None:
                run.output = {**(run.output or {}), **_usage_output(state)}
                run.tokens_in = message.tokens_in
                run.tokens_out = message.tokens_out
                run.cost_usd = message.cost_usd
            return [], cost, totals
        if message is not None:
            message.content = answer
            message.refs = cited
            message.tool_calls = state.calls
            message.tokens_in = totals["input"] + totals["cache_read"] + totals["cache_write"]
            message.tokens_out = totals["output"]
            message.cost_usd = Decimal(str(round(cost, 6)))
            message.status = state.status
        run = session.get(AgentRun, turn.run_id)
        if run is not None:
            run.finished_at = now
            run.status = "failed" if state.status == "error" else "succeeded"
            run.output = output
            run.error = state.error
            run.tokens_in = totals["input"] + totals["cache_read"] + totals["cache_write"]
            run.tokens_out = totals["output"]
            run.cost_usd = Decimal(str(round(cost, 6)))
        row = session.get(ChatSession, turn.session_id)
        if row is not None:
            row.updated_at = now
            row.cancel_requested_at = None
            # Stamped in the transaction that stores the calls (`message.tool_calls`
            # above), and only there: a turn closed by someone else stores none.
            # Decided with the tool registry AS IT IS NOW. Unlike the search over stored
            # calls this column replaced, it is not retroactive: marking a tool
            # `output_untrusted` later does not taint conversations that called it
            # before. A migration that backfills the column is how to do that.
            if message is not None and row.read_untrusted_at is None:
                if read_untrusted(state.calls):
                    row.read_untrusted_at = now
    return cited, cost, totals


def _beat(turn: Turn, now: datetime | None = None) -> bool:
    """One heartbeat: `heartbeat_at = now` on the turn's message while it is still
    `running` AND its session is neither deleted nor asked to cancel. False otherwise, so
    the beater stops: after a cancel (or a delete) a turn stuck inside a tool stops
    proving it is alive, and the stale window alone (`STALE_RUNNING` past the later of
    its timeout and its last beat) frees the user's next message."""
    wanted = (
        select(ChatSession.id)
        .where(
            ChatSession.id == turn.session_id,
            ChatSession.cancel_requested_at.is_(None),
            ChatSession.deleted_at.is_(None),
        )
        .exists()
    )
    with turn.session_factory() as session:
        done = session.execute(
            update(ChatMessage)
            .where(ChatMessage.id == turn.message_id, ChatMessage.status == "running", wanted)
            .values(heartbeat_at=now or datetime.now(UTC))
        )
    return bool(done.rowcount)


def _heartbeat(turn: Turn, stop: threading.Event) -> None:
    """The beater thread of one turn. The turn's own thread can be inside a tool for
    minutes (a tool is not interrupted at the deadline), so the proof of life is written
    from here: every `chat_heartbeat_s` until the turn finishes, the message is closed by
    someone else, the user cancels or deletes the conversation (`_beat`), or
    `HEARTBEAT_MAX_S` past the turn timeout - after which a turn that still has not come
    back is swept like a dead one, so one wedged tool cannot block the user's chat for
    long. A failed beat is logged and tried again."""
    interval = float(turn.settings.chat_heartbeat_s)
    limit_s = float(turn.settings.chat_turn_timeout_s) + HEARTBEAT_MAX_S
    while not stop.wait(interval):
        if time.monotonic() - turn.started > limit_s:
            log.warning(
                "chat turn %s: heartbeat stopped %.0f s after the turn started",
                turn.message_id,
                limit_s,
            )
            return
        try:
            if not _beat(turn):
                return
        except Exception:
            log.exception("chat turn %s: heartbeat failed", turn.message_id)


def _start_heartbeat(turn: Turn) -> threading.Event | None:
    """Start the beater (None when `chat_heartbeat_s` is 0: off)."""
    if float(turn.settings.chat_heartbeat_s) <= 0:
        return None
    stop = threading.Event()
    threading.Thread(
        target=_heartbeat, args=(turn, stop), name=f"chat-beat-{turn.message_id}", daemon=True
    ).start()
    return stop


# The sentence a turn that ended with no text gets, by why it ended.
NO_ANSWER = {
    "max_steps": "I ran out of steps before I could put an answer together. The tool "
    "results above are what I looked at; please ask again more narrowly.",
    "budget": "I stopped before answering because the model budget ran out (see above). "
    "The tool results above are what I had looked at; nothing else was done.",
    "max_tokens": "The reply reached its length limit before any answer was written. "
    "Please ask again more narrowly.",
}
FAILED_CLEAN = "Nothing was changed; try again."
FAILED_AFTER_DRAFT = (
    "What this reply drafted or requested before the failure stands (see the cards "
    "above); nothing else was changed. Try again."
)
DEADLINE_SLACK_S = 0.05


def _timeout_words(settings: Settings) -> str:
    return f"Stopped: this reply took longer than {float(settings.chat_turn_timeout_s):g} seconds."


def close_unrun(turn: Turn) -> None:
    """Close a turn whose stream was never started (the client went away between the
    request and the first event, or the response could not be set up): the reply stops
    reading `running`, the run is closed, and a launch the request confirmed is still
    pending - nothing ran, so nothing is cleared."""
    state = _State(status="cancelled", stop="disconnected")
    try:
        _finish(turn, state)
    except Exception:
        log.exception("could not close chat turn %s", turn.message_id)


class TurnStream:
    """`stream_turn` as an iterator that closes its turn however it is dropped.

    A generator that is never started runs none of its code, `finally` included, so a
    response whose client vanished before the first chunk would leave the reply
    `running` until the stale sweep. This object is what the route hands to the
    response: `close()` (also called when it is garbage-collected) ends a started
    stream through the generator's own `finally` and an unstarted one with `close_unrun`."""

    def __init__(self, turn: Turn):
        self._turn = turn
        self._stream: Iterator[StreamItem] | None = None
        self._closed = False

    def __iter__(self) -> TurnStream:
        return self

    def __next__(self) -> StreamItem:
        if self._closed:
            raise StopIteration
        if self._stream is None:
            self._stream = stream_turn(self._turn)
        return next(self._stream)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._stream is None:
            close_unrun(self._turn)
        else:
            self._stream.close()  # type: ignore[attr-defined]

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # never raise from a finalizer
            log.exception("could not close chat turn %s", self._turn.message_id)


def stream_turn(turn: Turn) -> Iterator[StreamItem]:
    """Run the turn. Yields `(event name, payload model)` pairs in the order of the SSE
    contract; the last three are always `citation` (when the answer cites anything),
    `usage` and `done`. If the consumer goes away (the browser closed the stream) the
    turn is closed as cancelled and what it cost is still recorded."""
    state = _State()
    settings = turn.settings
    specs = [ToolSpec(t.name, t.description, t.input_schema()) for t in turn.tools]
    finished = False
    turn.deadline = deadline = turn.started + float(settings.chat_turn_timeout_s)
    beating = _start_heartbeat(turn)
    try:
        try:
            if turn.confirmed_launch:
                yield from _run_confirmed_launch(turn, state)
            elif turn.dropped_launch:
                yield from _dropped_launch(turn)
            messages: list[dict[str, Any]] = [
                *turn.system,
                *turn.history,
                {"role": "user", "content": turn.user_text},
            ]
            wrap_up = False
            max_steps = max(2, int(settings.chat_max_steps))
            for step in range(max_steps):
                _check(turn, deadline, poll=False)
                if _cancel_requested(turn):
                    raise _Cancelled()
                turn.polled = time.monotonic()
                over = _over_budget(turn, state) if step else None
                if over:
                    state.stop = "budget"
                    yield ("error", ChatErrorEvent(code="budget", message=f"Stopped: {over}."))
                    break
                # The last model call is kept for the answer: tool calls made in the
                # one before it are refused with "answer now".
                last_step = step >= max_steps - 2
                calls: list[ToolCall] = []
                stop: StopEvent | None = None
                spoke: list[str] = []
                partial: UsageEvent | None = None
                final_usage = False
                # One attempt, with what is left of the turn as its network timeout.
                stream = turn.provider.provider.stream_chat(
                    messages,
                    specs,
                    model=turn.model,
                    max_tokens=settings.chat_max_output_tokens,
                    timeout_s=max(0.05, deadline - time.monotonic()),
                )
                try:
                    for event in stream:
                        if isinstance(event, TextDelta):
                            spoke.append(event.text)
                            yield ("text", ChatTextEvent(delta=event.text))
                        elif isinstance(event, ToolCallEvent):
                            calls.append(event.call)
                        elif isinstance(event, UsageEvent):
                            if event.partial:
                                partial = event
                            else:
                                final_usage = True
                                _add_usage(state, event)
                        elif isinstance(event, StopEvent):
                            stop = event
                        # Every event, whatever it is, a `Heartbeat` included: a model
                        # that thinks for a minute before its first word must not outlive
                        # the turn's clock or a cancel.
                        if stop is None:
                            _check(turn, deadline)
                finally:
                    close = getattr(stream, "close", None)
                    if callable(close):
                        close()  # an abandoned provider stream releases its connection
                    if spoke:
                        state.text.append("".join(spoke))
                    if not final_usage and (spoke or partial is not None):
                        # Stopped mid-call: meter what was seen (module docstring).
                        seen = partial or UsageEvent(
                            model=turn.model or "unknown", tokens_in=_estimate_input(messages)
                        )
                        produced = int(len("".join(spoke)) / CHARS_PER_TOKEN) + 1
                        _add_usage(state, seen, estimated_out=produced)
                        state.estimated = True
                    _checkpoint(turn, state)
                if stop is None:
                    raise ChatStreamError("the model's reply ended without a stop reason")
                state.stop = stop.reason
                if stop.reason == STOP_REFUSAL:
                    state.status = "error"
                    state.error = f"refusal: {str(stop.detail or 'no category')[:80]}"
                    yield (
                        "error",
                        ChatErrorEvent(
                            code="refusal",
                            message="The model declined to answer this request.",
                        ),
                    )
                    break
                if stop.reason == STOP_MAX_TOKENS:
                    yield (
                        "error",
                        ChatErrorEvent(
                            code="max_tokens",
                            message="The reply reached the length limit and was cut off.",
                        ),
                    )
                    break
                if stop.reason in (STOP_END, "stop_sequence"):
                    break  # a finished answer; a tool call beside it is not run
                if stop.reason != RUNNABLE_STOP:
                    # Second line behind the adapters: nothing but `tool_use` runs tools,
                    # and nothing unexpected passes for a complete answer.
                    state.status = "error"
                    state.error = f"stopped: {re.sub(r'[^a-z_]', '', str(stop.reason))[:40]}"
                    yield (
                        "error",
                        ChatErrorEvent(
                            code="stopped",
                            message=STOPPED.get(
                                stop.reason, "The model stopped before finishing its reply."
                            ),
                        ),
                    )
                    break
                if not calls:
                    break
                if spoke:
                    yield ("text", ChatTextEvent(delta="\n\n"))
                messages.append(stop.message)
                results = []
                for call in calls:
                    tool = tool_registry.get(call.name)
                    yield (
                        "tool_call",
                        ChatToolCallEvent(
                            id=call.id,
                            name=call.name,
                            tier=tool.tier if tool is not None else "read",
                            args=_args_summary(call.arguments),
                        ),
                    )
                    if wrap_up or last_step:
                        state.tool_calls = max(state.tool_calls, int(settings.chat_max_tool_calls))
                    message, events = _execute(turn, state, call)
                    results.append(message)
                    yield from events
                    turn.polled = 0.0  # a tool boundary: read the cancel flag now
                    _check(turn, deadline)
                messages.append({"role": "tool", "results": results})
                if state.tool_calls >= int(settings.chat_max_tool_calls):
                    wrap_up = True  # one more model call, to answer with what it has
            else:
                state.stop = "max_steps"
            if not state.answer() and state.status == "complete" and not state.error:
                state.text.append(NO_ANSWER.get(state.stop, NO_ANSWER["max_steps"]))
                yield ("text", ChatTextEvent(delta=state.text[-1]))
        except _Cancelled:
            state.status, state.stop = "cancelled", "cancelled"
        except _TimedOut:
            state.stop = "timeout"
            yield ("error", ChatErrorEvent(code="timeout", message=_timeout_words(settings)))
        except ToolChatUnsupported as exc:
            state.status, state.error = "error", str(exc)
            yield ("error", ChatErrorEvent(code="provider", message=str(exc)))
        except ChatStreamError as exc:
            state.status, state.error = "error", str(exc)
            yield (
                "error",
                ChatErrorEvent(code="provider", message="The model's reply was cut short."),
            )
        except Exception as exc:
            if time.monotonic() >= deadline - DEADLINE_SLACK_S:
                # The call was given what was left of the turn as its timeout and ran
                # into it: the turn's own limit, not a provider failure.
                log.info("chat turn %s: %s at the deadline", turn.message_id, type(exc).__name__)
                state.stop = "timeout"
                yield ("error", ChatErrorEvent(code="timeout", message=_timeout_words(settings)))
            else:
                log.exception("chat turn %s failed", turn.message_id)
                state.status = "error"
                # The exception's own words can quote a request or a reply: keep the type
                # and a short, escaped piece.
                state.error = f"{type(exc).__name__}: {_excerpt(str(exc), 200)}"
                yield (
                    "error",
                    ChatErrorEvent(
                        code="provider",
                        message=f"The model call failed ({type(exc).__name__}). "
                        + (FAILED_AFTER_DRAFT if state.drafted() else FAILED_CLEAN),
                    ),
                )
        cited, cost, totals = _finish(turn, state)
        finished = True
        if cited:
            yield ("citation", ChatCitationEvent(refs=prompt.chat_refs(cited)))
        spent = turn.month_spent + cost
        yield (
            "usage",
            ChatUsageEvent(
                tokens_in=totals["input"],
                tokens_out=totals["output"],
                cache_read_tokens=totals["cache_read"],
                cache_write_tokens=totals["cache_write"],
                cost_usd=round(cost, 6),
                model=state.model,
                estimated=state.estimated,
                month_spent_usd=round(spent, 6),
                month_allowance_usd=turn.month_allowance,
                month_remaining_usd=None
                if turn.month_allowance is None
                else round(max(0.0, turn.month_allowance - spent), 6),
                memory_ids=turn.memory_ids,
            ),
        )
        yield (
            "done",
            ChatDoneEvent(
                session_id=str(turn.session_id),
                user_message_id=str(turn.user_message_id),
                message_id=str(turn.message_id),
                status=state.status,
                stop_reason=state.stop,
                agent_run_id=str(turn.run_id),
            ),
        )
    finally:
        if beating is not None:
            beating.set()
        if not finished:  # the reader of the stream went away, or the close itself failed
            if state.status == "complete":
                state.status, state.stop = "cancelled", "disconnected"
            try:
                _finish(turn, state)
            except Exception:
                log.exception("could not close chat turn %s", turn.message_id)
