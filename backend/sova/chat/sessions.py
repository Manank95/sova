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
from datetime import UTC, datetime, timedelta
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


# A running reply is closed as abandoned this long after it was last known alive.
STALE_RUNNING = timedelta(seconds=60)
TITLE_MAX = 120  # a rename
CREATE_TITLE_MAX = 200  # a title given when the session is created
FIRST_MESSAGE_TITLE_MAX = 80  # the title a first message sets


def alive_until(row: ChatMessage, timeout: timedelta) -> datetime:
    """Until when a running reply counts as alive: the LATER of the end of its own time
    (start plus the turn timeout) and its newest heartbeat (written by the process
    running it). The sweep in `chat.loop.begin_turn` closes it `STALE_RUNNING` after this.

    So a reply is never closed before start + timeout + 60 s, heartbeat or not: a process
    that dies ten seconds in still blocks the user's next message until then, exactly as
    before the column existed. What the heartbeat changes is only the far side: a live
    turn inside one slow tool PAST its timeout is left alone while it beats (ledger B73),
    and once its beats stop (it finished being wedged, its process died, or the user
    cancelled) it is closed 60 s after the last one."""
    ends = row.created_at + timeout
    beat = row.heartbeat_at
    return max(ends, beat) if beat is not None else ends


def alive(row: ChatMessage, timeout: timedelta, now: datetime) -> bool:
    """Would the next message still be refused because of this reply? The one rule the
    sweep and `ChatMessageOut.alive` share."""
    return row.status == "running" and alive_until(row, timeout) > now - STALE_RUNNING


# Format characters a title keeps: the joiners that hold an emoji sequence or an Indic
# conjunct together. Every other format control goes, the direction overrides and
# isolates first among them (lessons/0029: they reorder the text beside the title).
TITLE_KEEP = ("\u200c", "\u200d")  # ZERO WIDTH NON-JOINER, ZERO WIDTH JOINER


def clean_title(raw: str, limit: int = TITLE_MAX) -> str:
    """A title as plain text, at most `limit` characters: redacted like a message,
    control characters and format controls removed (newlines, direction overrides and
    isolates, zero-width spaces, byte-order marks; ZWJ and ZWNJ stay), whitespace
    collapsed. The one function every writer of `chat_sessions.title` uses: a new
    session, a rename, and the title a first message sets."""
    import unicodedata

    kept = "".join(
        " " if ch.isspace() else ch
        for ch in redact(raw or "")[0]
        if ch.isspace()
        or ch in TITLE_KEEP
        or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    # A joiner left at an edge by the cut joins nothing.
    return " ".join(kept.split())[:limit].strip("\u200c\u200d ")


def rename_session(session: Session, p: Principal, raw_id: str, title: str) -> ChatSessionOut:
    """Change the title of the caller's own session (404 otherwise; refused while
    previewing and without chat, `ensure_chat`). Not audited, like creating a session
    and like the title a first message sets: a title is the user's label for their own
    conversation. `updated_at` is not moved, so the list keeps its order."""
    ensure_chat(p)
    cleaned = clean_title(title, limit=10**6)  # refused when too long, never cut
    if not 1 <= len(cleaned) <= TITLE_MAX:
        raise HTTPException(
            status_code=422, detail=f"the title must be 1 to {TITLE_MAX} characters of text"
        )
    row = owned(session, p, raw_id, lock=True)
    row.title = cleaned
    session.flush()
    total = session.execute(
        select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id == row.id)
    ).scalar_one()
    return session_out(row, int(total))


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


def message_out(
    row: ChatMessage,
    memory_ids: list[str] | None = None,
    *,
    now: datetime | None = None,
    timeout: timedelta | None = None,
) -> ChatMessageOut:
    if timeout is None:
        from sova.config import get_settings

        timeout = timedelta(seconds=float(get_settings().chat_turn_timeout_s))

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
        heartbeat_at=row.heartbeat_at,
        alive=alive(row, timeout, now or datetime.now(UTC)),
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
        # Redacted and cleaned like every title (`clean_title`): it is stored and listed.
        title=clean_title(body.title, limit=CREATE_TITLE_MAX),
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
