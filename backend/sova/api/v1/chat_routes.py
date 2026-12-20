"""`/api/v1` routes of P5 M3: chat, proposals and research runs.

Chat is the caller's own and needs the plan's `chat` capability; it is refused while an
admin previews another user (`ChatUser`). The message endpoint answers with server-sent
events; everything that can refuse a message is decided before the stream starts
(`sova.chat.loop.begin_turn`), so a refusal is a status code, not an event.

`sova.chat` is imported inside the handlers: it imports the tool registry, which
imports this package's services.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from sova.api.v1 import controls, proposals, research
from sova.api.v1.access import Admin, AdminWrite, Caller, Principal
from sova.api.v1.schemas import (
    ChatCancelOut,
    ChatMessageBody,
    ChatSessionCreate,
    ChatSessionDetail,
    ChatSessionOut,
    ChatSessionRename,
    ChatStreamEvents,
    ChatToolInfo,
    ChatUsage,
    MutationResult,
    ProposalAccept,
    ProposalsOut,
    ReasonBody,
    ResearchRunBody,
    ResearchRunOut,
)
from sova.config import get_settings
from sova.db import session_scope

router = APIRouter()
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def require_chat(p: Caller) -> Principal:
    from sova.chat import sessions

    sessions.ensure_chat(p)
    return p


ChatUser = Annotated[Principal, Depends(require_chat)]


def _sse(event: str, data: str) -> str:
    return f"event: {event}\ndata: {data}\n\n"


# ------------------------------------------------------------------------------ chat
@router.get("/chat/sessions", response_model=list[ChatSessionOut])
def chat_sessions(
    p: ChatUser, limit: Annotated[int, Query(ge=1, le=100)] = 50
) -> list[ChatSessionOut]:
    from sova.chat import sessions

    with session_scope() as session:
        return sessions.list_sessions(session, p, limit)


@router.post("/chat/sessions", response_model=ChatSessionOut, status_code=201)
def chat_session_create(p: ChatUser, body: ChatSessionCreate | None = None) -> ChatSessionOut:
    from sova.chat import sessions

    with session_scope() as session:
        return sessions.create_session(session, p, body or ChatSessionCreate())


@router.get("/chat/usage", response_model=ChatUsage)
def chat_usage(p: ChatUser) -> ChatUsage:
    """This month's chat spend against the plan's allowance, and today's model spend
    against the daily budget."""
    from sova.chat import metering
    from sova.intelligence.models import resolve_model

    settings = get_settings()
    with session_scope() as session:
        model = resolve_model(session, metering.CHAT_AGENT, settings)
        return metering.usage(session, p, settings, model=model)


@router.get("/chat/tools", response_model=list[ChatToolInfo])
def chat_tools(p: ChatUser) -> list[ChatToolInfo]:
    """The tools this caller's chat may use, by tier."""
    from sova.chat.policy import TurnPolicy, allowed_tiers
    from sova.tools import registry

    policy = TurnPolicy(tiers=allowed_tiers(p))
    return [
        ChatToolInfo(
            name=t.name,
            tier=t.tier,
            description=t.description,
            untrusted_output=t.output_untrusted,
        )
        for t in registry.tools_for(p)
        if policy.offered(t)
    ]


@router.get("/chat/sessions/{session_id}", response_model=ChatSessionDetail)
def chat_session(session_id: str, p: ChatUser) -> ChatSessionDetail:
    from sova.chat import sessions

    with session_scope() as session:
        return sessions.get_session(session, p, session_id)


@router.patch("/chat/sessions/{session_id}", response_model=ChatSessionOut)
def chat_session_rename(session_id: str, body: ChatSessionRename, p: ChatUser) -> ChatSessionOut:
    """Rename the caller's own session: `title`, 1 to 120 characters of plain text after
    trimming. 404 for anyone else's; 403 while previewing or without chat. Not audited."""
    from sova.chat import sessions

    with session_scope() as session:
        return sessions.rename_session(session, p, session_id, body.title)


@router.delete("/chat/sessions/{session_id}", response_model=MutationResult)
def chat_session_delete(session_id: str, p: ChatUser) -> MutationResult:
    """Soft delete, audited. The caller's own session only."""
    from sova.chat import sessions

    with session_scope() as session:
        return sessions.delete_session(session, p, session_id)


@router.post("/chat/sessions/{session_id}/cancel", response_model=ChatCancelOut)
def chat_cancel(session_id: str, p: ChatUser) -> ChatCancelOut:
    """Ask the reply being written to stop. Works from any process: the flag is stored."""
    from sova.chat import sessions

    with session_scope() as session:
        return ChatCancelOut(**sessions.request_cancel(session, p, session_id))


@router.post(
    "/chat/sessions/{session_id}/messages",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-sent events. Each message is `event: <name>` and "
            "`data: <JSON>`; the names and their payloads are the fields of "
            "ChatStreamEvents. Order: text, tool_call, tool_result (and proposal or "
            "launch after the tool_result that caused it) as they happen; error at most "
            "once; then citation (if the answer cites rows), usage, done.",
            "model": ChatStreamEvents,
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
def chat_message(session_id: str, body: ChatMessageBody, p: ChatUser) -> StreamingResponse:
    from sova.chat import loop

    turn = loop.begin_turn(p, session_id, body)  # every refusal happens here, as a status
    # Not a generator function: one that is never started runs no cleanup. `TurnStream`
    # closes the turn when it is dropped, started or not (the `map` holds the only
    # reference to it).
    stream = loop.TurnStream(turn)
    try:
        return StreamingResponse(
            map(lambda item: _sse(item[0], item[1].model_dump_json()), stream),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    except Exception:
        stream.close()
        raise


# ------------------------------------------------------------------------- proposals
@router.get("/proposals", response_model=ProposalsOut)
def get_proposals(
    p: Admin,
    kind: Literal["action", "param", "allocation"] | None = None,
    status: Literal["proposed", "accepted", "rejected", "expired"] | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> ProposalsOut:
    with session_scope() as session:
        return proposals.list_proposals(session, p, kind, status, limit)


def _book_errors(p: Principal, exc: Exception) -> HTTPException | None:
    from sova.api.v1 import access
    from sova.execution.fx import FxRateMissing
    from sova.execution.portfolio import LedgerError

    if isinstance(exc, FxRateMissing | LedgerError):
        return HTTPException(
            status_code=503, detail=f"the book cannot be valued: {access.ledger_text(p, exc)}"
        )
    return None


@router.post("/proposals/{proposal_id}/accept", response_model=MutationResult)
def accept_proposal(
    proposal_id: str, body: ProposalAccept, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """Run the proposed action through the control it names, as the admin. Refused (409)
    when the proposal was already decided, has expired, or was drafted against a state
    that has since changed. A `param` proposal (P5 M5) also needs `expected.value`, the
    value in force the screen showed; it is applied by `controls.set_strategy_param`."""
    with session_scope() as session:
        try:
            return controls.idempotent(
                session,
                p,
                idempotency_key,
                f"POST /proposals/{proposal_id}/accept",
                body,
                lambda: proposals.accept(session, p, proposal_id, body),
            )
        except Exception as exc:
            known = _book_errors(p, exc)
            if known is None:
                raise
            raise known from exc


@router.post("/proposals/{proposal_id}/reject", response_model=MutationResult)
def reject_proposal(
    proposal_id: str, body: ReasonBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    with session_scope() as session:
        return controls.idempotent(
            session,
            p,
            idempotency_key,
            f"POST /proposals/{proposal_id}/reject",
            body,
            lambda: proposals.reject(session, p, proposal_id, body),
        )


# -------------------------------------------------------------------------- research
@router.post("/research/runs", response_model=MutationResult, status_code=202)
def post_research_run(
    body: ResearchRunBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """Queue a research swarm on a stored event for the worker (research.py). `detail`
    is the run id for `GET /research/runs/{id}`."""
    with session_scope() as session:
        return controls.idempotent(
            session,
            p,
            idempotency_key,
            "POST /research/runs",
            body,
            lambda: research.queue_swarm(
                session, p, get_settings(), body.event_id, body.reason, via="api"
            ),
        )


@router.get("/research/runs/{run_id}", response_model=ResearchRunOut)
def get_research_run(run_id: str, p: Admin) -> ResearchRunOut:
    with session_scope() as session:
        return research.run_status(session, p, get_settings(), run_id)
