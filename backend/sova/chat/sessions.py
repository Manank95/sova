"""Chat sessions and their stored messages. Every function takes the caller's principal
and reads only that user's rows; a session id that belongs to someone else is a 404,
and nothing here works while an admin is previewing another user (`ensure_chat`).

Where the words are. The project plan says "transcript stored as agent runs". As built,
the text of a conversation lives in `chat_messages` ONLY. Each turn still has its
`agent_runs` row (agent `chat.default`, with the user, the tokens, the cost, the tools
called), which points at the session and the messages by id and holds no text. Reason:
`agent_runs` is read by the operations views, the activity feed and the cost report, and
a second copy of a user's words there would outlive a deleted session and be shown where
nobody expects a transcript. One place means one thing to scope, to delete and to export.

Messages are plain rows: anyone with access to the database can read them. A deleted
session is hidden from the API (`deleted_at`), not erased.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal
from sova.api.v1.schemas import (
    ChatMessageOut,
    ChatPendingLaunch,
    ChatRef,
    ChatSessionCreate,
    ChatSessionDetail,
    ChatSessionOut,
    ChatToolCall,
    MutationResult,
)
from sova.chat.prompt import redact
from sova.models import AgentRun, ChatMessage, ChatSession
from sova.services import audit

MAX_SESSIONS = 100
MAX_MESSAGES = 200


def ensure_chat(p: Principal) -> None:
    """Chat is the caller's own. While previewing ("view as") the effective user is
    someone else and the actor is the admin: reading that user's conversations would
    expose them, writing would put words in their mouth, so neither is allowed."""
    if p.viewing_as:
        raise HTTPException(
            status_code=403, detail="chat is not available while previewing another user"
        )
    if not p.capability("chat").enabled:
        raise HTTPException(status_code=403, detail=f"plan '{p.plan}' does not include chat")


def owned(session: Session, p: Principal, raw_id: str, *, lock: bool = False) -> ChatSession:
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="session id must be a UUID") from exc
    stmt = select(ChatSession).where(
        ChatSession.id == ident,
        ChatSession.user_id == uuid.UUID(p.user.id),
        ChatSession.deleted_at.is_(None),
    )
    row = session.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such chat session")
    return row


def _pending(row: ChatSession) -> ChatPendingLaunch | None:
    raw = row.pending_launch
    if not isinstance(raw, dict) or not raw.get("token"):
        return None
    try:
        return ChatPendingLaunch(
            token=raw["token"],
            tool=raw.get("tool") or "",
            summary=raw.get("summary") or "",
            event_id=(raw.get("args") or {}).get("event_id"),
            created_at=datetime.fromisoformat(raw["created_at"]),
            flagged=raw["flagged"] if isinstance(raw.get("flagged"), bool) else None,
        )
    except (KeyError, ValueError, TypeError):
        return None


def session_out(row: ChatSession, messages: int = 0) -> ChatSessionOut:
    return ChatSessionOut(
        id=str(row.id),
        title=row.title,
        created_at=row.created_at,
        updated_at=row.updated_at,
        actions_enabled=row.actions_enabled,
        messages=messages,
        pending_launch=_pending(row),
    )


def message_out(row: ChatMessage, memory_ids: list[str] | None = None) -> ChatMessageOut:
    def refs(items: Any) -> list[ChatRef]:
        fields = ChatRef.model_fields
        return [
            ChatRef(**{k: v for k, v in r.items() if k in fields})
            for r in items or []
            if isinstance(r, dict) and r.get("kind") and r.get("id")
        ]

    calls = []
    for call in row.tool_calls or []:
        if not isinstance(call, dict):
            continue
        calls.append(
            ChatToolCall(
                id=str(call.get("id") or ""),
                name=str(call.get("name") or ""),
                tier=call.get("tier") if call.get("tier") in ("propose", "launch") else "read",
                args=str(call.get("args") or ""),
                ok=bool(call.get("ok", True)),
                summary=str(call.get("summary") or ""),
                refs=refs(call.get("refs")),
                truncated=bool(call.get("truncated")),
                ms=int(call.get("ms") or 0),
            )
        )
    return ChatMessageOut(
        id=str(row.id),
        role=row.role,
        content=row.content,
        status=row.status,
        created_at=row.created_at,
        refs=refs(row.refs),
        tool_calls=calls,
        tokens_in=row.tokens_in,
        tokens_out=row.tokens_out,
        cost_usd=float(row.cost_usd) if row.cost_usd is not None else None,
        agent_run_id=str(row.agent_run_id) if row.agent_run_id else None,
        memory_ids=list(memory_ids or []),
    )


def _memory_ids(session: Session, rows: list[ChatMessage]) -> dict[uuid.UUID, list[str]]:
    """The owner notes each turn's run was shown (`agent_runs.input.memory_ids`)."""
    from sova.intelligence.memories import RUN_KEY

    runs = [m.agent_run_id for m in rows if m.agent_run_id]
    if not runs:
        return {}
    found = session.execute(
        select(AgentRun.id, AgentRun.input[RUN_KEY]).where(
            AgentRun.id.in_(runs), AgentRun.input.has_key(RUN_KEY)
        )
    )
    return {rid: [str(i) for i in ids or [] if i] for rid, ids in found}


def list_sessions(session: Session, p: Principal, limit: int = 50) -> list[ChatSessionOut]:
    ensure_chat(p)
    counts = (  # of this user's sessions only, not an aggregate over every chat
        select(ChatMessage.session_id, func.count().label("n"))
        .join(ChatSession, ChatSession.id == ChatMessage.session_id)
        .where(ChatSession.user_id == uuid.UUID(p.user.id), ChatSession.deleted_at.is_(None))
        .group_by(ChatMessage.session_id)
        .subquery()
    )
    rows = session.execute(
        select(ChatSession, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.session_id == ChatSession.id)
        .where(ChatSession.user_id == uuid.UUID(p.user.id), ChatSession.deleted_at.is_(None))
        .order_by(ChatSession.updated_at.desc())
        .limit(max(1, min(int(limit), MAX_SESSIONS)))
    ).all()
    return [session_out(row, int(n)) for row, n in rows]


def create_session(session: Session, p: Principal, body: ChatSessionCreate) -> ChatSessionOut:
    ensure_chat(p)
    row = ChatSession(
        user_id=uuid.UUID(p.user.id),
        # Redacted like a message: a title is stored and listed.
        title=" ".join(redact(body.title)[0].split())[:200],
        actions_enabled=bool(body.actions_enabled),
    )
    session.add(row)
    session.flush()
    return session_out(row)


def messages_of(session: Session, session_id: uuid.UUID, limit: int) -> list[ChatMessage]:
    """The newest `limit` messages, oldest first."""
    rows = (
        session.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return list(reversed(rows))


def get_session(session: Session, p: Principal, raw_id: str) -> ChatSessionDetail:
    ensure_chat(p)
    row = owned(session, p, raw_id)
    total = session.execute(
        select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id == row.id)
    ).scalar_one()
    items = messages_of(session, row.id, MAX_MESSAGES)
    seen = _memory_ids(session, items)
    return ChatSessionDetail(
        **session_out(row, int(total)).model_dump(),
        items=[message_out(m, seen.get(m.agent_run_id)) for m in items],
        truncated=int(total) > len(items),
    )


def delete_session(session: Session, p: Principal, raw_id: str) -> MutationResult:
    """Soft delete: the session leaves every list and can no longer be read or written
    through the API. Its rows stay (the usage they recorded is part of the cost
    ledger). One `chat.session_deleted` audit row."""
    ensure_chat(p)
    row = owned(session, p, raw_id, lock=True)
    now = datetime.now(UTC)
    row.deleted_at = now
    row.cancel_requested_at = now  # a turn still running stops at its next step
    row.pending_launch = None
    entry = audit.record(
        session,
        "user",
        "chat.session_deleted",
        actor_id=p.actor.id,
        object_type="chat_session",
        object_id=str(row.id),
        after={"deleted_at": now.isoformat()},
        context={"via": "api"},
    )
    session.flush()
    return MutationResult(audit_id=entry.id, detail="chat session deleted")


def request_cancel(session: Session, p: Principal, raw_id: str) -> dict[str, Any]:
    """Ask the running turn of this session to stop. The flag is a column, so the
    process that runs the turn need not be the one that received this request; the turn
    reads it between its model and tool steps and while text is streaming."""
    ensure_chat(p)
    row = owned(session, p, raw_id, lock=True)
    running = session.execute(
        select(func.count())
        .select_from(ChatMessage)
        .where(ChatMessage.session_id == row.id, ChatMessage.status == "running")
    ).scalar_one()
    if running:
        row.cancel_requested_at = datetime.now(UTC)
        session.flush()
    return {"ok": True, "running": bool(running)}
