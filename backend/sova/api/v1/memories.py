"""Owner memory: the notes a user keeps for Sova's agents (P5 M4, plan §10).

Every function here acts on the CALLER'S OWN notes: each query takes `p.user.id`, and a
note of anyone else is "not found". Writes are not admin-only: anyone whose plan has the
`agents` capability with `memory: true` keeps notes of their own (an admin always may).
An admin previewing someone (`viewing_as`) reads that person's notes, read-only, through
`list_memories`: notes steer agents, so the owner must be able to see what a family
member's agents are told. Chat transcripts stay private under the same preview (chat
refuses while previewing, sova/chat/sessions.py): a conversation is what the person said,
a note is a standing instruction to software the owner runs. Every write refuses while
previewing (the routes say so with `MemoryWriter`, and `_writer` checks again for callers
that are not routes, such as the chat tool).

Nothing is ever hard-deleted: a delete marks the note `deleted`, an edit keeps the old
row as `superseded`, and every write's audit row holds the text before and after. The
reason is optional on create, edit, delete and restore (a short "why" is welcome, never
required: an undo must be one click) and required on accept and reject, which decide on
someone else's words.

Writes, each one `audit_log` row whose id is kept on the note (`audit_ids`):
- `create`: the user writes a note; it is active at once.
- `propose`: an agent (chat, `sova mcp`, later the weekly reviewer) writes a PROPOSED note;
  nothing reads it until the user accepts it. No agent has any other write path.
- `accept` (as proposed, or with an edited text, kind or scope: a new active note written
  by the user that supersedes the proposal) and `reject`.
- `edit`: a new active note that supersedes the old one (the old text is kept).
- `delete` (soft) and `restore`.

The content rule (`sova.intelligence.memories.refusal`) runs on every write that puts a
text in force (create, propose, edit, accept, restore): a 422 names what a note can never
do. A note identical or near-identical to an active or proposed one of the same user and
scope is not written twice (lessons/0022): the existing note is returned, except that a
user writing what an agent has proposed and is still waiting gets a 409 (accept it: a
proposal is not in force). An agent may not propose again, word for word, a note the user
rejected in the last 28 days. An empty scope is refused, never read as a default, and
anyone but the owner keeps `chat` notes only (the shared agents read the owner's). Writes
of one user are serialised by an advisory lock, so two racing requests cannot both pass
the duplicate check.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from sova.api.v1.access import NO_MEMORY, Principal
from sova.api.v1.proposals import strip_bidi
from sova.api.v1.schemas import (
    ChatRef,
    MemoriesOut,
    MemoryAccept,
    MemoryCounts,
    MemoryCreate,
    MemoryEdit,
    MemoryOut,
    MemoryReason,
    MemoryScope,
    MutationResult,
    ReasonBody,
)
from sova.intelligence import memories as rules
from sova.models import ChatMessage, Memory
from sova.services import audit

PROPOSED = "memory.proposed"
CREATED = "memory.created"
ACCEPTED = "memory.accepted"
REJECTED = "memory.rejected"
EDITED = "memory.edited"
DELETED = "memory.deleted"
RESTORED = "memory.restored"
ACTIONS = (PROPOSED, CREATED, ACCEPTED, REJECTED, EDITED, DELETED, RESTORED)
MAX_EVIDENCE = 12
LIST_MAX = 500
OPEN = ("proposed", "active")  # the states a duplicate is looked for in
# An agent may not propose again, word for word, a note the user rejected this recently
# (lessons/0022): the user said no, and a model asked again next turn would ask for ever.
REJECTED_REPEAT_WINDOW = timedelta(days=28)


# --------------------------------------------------------------------------- access
def _reader(p: Principal) -> None:
    if not p.has_memory:
        raise HTTPException(status_code=403, detail=f"plan '{p.plan}' {NO_MEMORY}")


def _writer(p: Principal) -> None:
    if p.viewing_as:
        raise HTTPException(status_code=403, detail="exit 'view as' before changing anything")
    _reader(p)


def _uid(p: Principal) -> uuid.UUID:
    return uuid.UUID(p.user.id)


def _lock_user(session: Session, p: Principal) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"memory:{p.user.id}"}
    )


def _mine(session: Session, p: Principal, raw_id: str, *, lock: bool = True) -> Memory:
    try:
        ident = uuid.UUID(str(raw_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="memory id must be a UUID") from exc
    stmt = select(Memory).where(Memory.id == ident, Memory.user_id == _uid(p))
    if lock:
        stmt = stmt.with_for_update()
    row = session.execute(stmt).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such memory")
    return row


# ----------------------------------------------------------------------------- rules
def _checked(p: Principal, text_: str, scope: str | None) -> tuple[str, str]:
    """(stored text, scope), or 422 with the reason the note is refused. An empty scope
    is refused, never read as a default: who reads a note is always said (lessons/0031).
    Anyone but the owner keeps `chat` notes only: the shared agents read the owner's."""
    scope = (scope or "").strip()
    refused = rules.scope_refusal(scope, shared=p.is_admin)
    if refused:
        raise HTTPException(status_code=422, detail=refused)
    # The stored form (NFKC): its length is the length an agent is shown.
    clean = rules.clean_text(text_)
    if len(clean) < 3 or rules.visible_length(clean) < 3:
        raise HTTPException(
            status_code=422, detail="memory_text: a note needs at least 3 visible characters"
        )
    if len(clean) > 500:
        raise HTTPException(status_code=422, detail="memory_text: a note is at most 500 characters")
    refused = rules.refusal(clean)
    if refused:
        raise HTTPException(status_code=422, detail=refused)
    return clean, scope


def _twin(
    session: Session,
    p: Principal,
    text_: str,
    scope: str,
    *,
    besides: uuid.UUID | None = None,
    states: tuple[str, ...] = OPEN,
) -> Memory | None:
    """A note of the caller in `states` (active or proposed), same scope, that says the
    same thing. An active one is preferred to a proposed one."""
    stmt = select(Memory).where(
        Memory.user_id == _uid(p), Memory.scope == scope, Memory.status.in_(states)
    )
    if besides is not None:
        stmt = stmt.where(Memory.id != besides)
    found = [
        row
        for row in session.execute(stmt.order_by(Memory.created_at)).scalars()
        if rules.near_duplicate(row.text, text_)
    ]
    return next((r for r in found if r.status == "active"), found[0] if found else None)


def _rejected_before(session: Session, p: Principal, text_: str, now: datetime) -> Memory | None:
    """An agent's note with these exact words (case, punctuation and spacing aside) that
    the user rejected within REJECTED_REPEAT_WINDOW, in any scope."""
    want = rules.fingerprint(text_)
    rows = session.execute(
        select(Memory)
        .where(
            Memory.user_id == _uid(p),
            Memory.status == "rejected",
            Memory.created_by_kind == "agent",
            Memory.decided_at >= now - REJECTED_REPEAT_WINDOW,
        )
        .order_by(Memory.decided_at.desc())
    ).scalars()
    return next((r for r in rows if rules.fingerprint(r.text) == want), None)


def _evidence(items: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    out = []
    for e in (items or [])[:MAX_EVIDENCE]:
        if not e.get("kind") or not e.get("id"):
            continue
        item = {"kind": str(e["kind"])[:40], "id": str(e["id"])[:100]}
        if e.get("label"):
            item["label"] = " ".join(strip_bidi(str(e["label"])).split())[:120]
        out.append(item)
    return out


def _snapshot(row: Memory) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "status": row.status,
        "kind": row.kind,
        "scope": row.scope,
        "text": row.text,
    }


def _audit(
    session: Session,
    p: Principal,
    action: str,
    row: Memory,
    *,
    before: dict[str, Any] | None,
    actor_kind: str = "user",
    actor_id: str | None = None,
    reason: str = "",
    via: str = "api",
    extra: dict[str, Any] | None = None,
    also: tuple[Memory, ...] = (),
) -> int:
    """The one audit row of a write. Its id is kept on the note it wrote and on `also`
    (the note an edit superseded)."""
    entry = audit.record(
        session,
        actor_kind,
        action,
        actor_id=actor_id or p.actor.id,
        object_type="memory",
        object_id=str(row.id),
        before=before,
        after=_snapshot(row),
        context={"for_user": p.user.id, "via": via, "reason": reason, **(extra or {})},
    )
    session.flush()
    for note in (row, *also):
        note.audit_ids = [*(note.audit_ids or []), int(entry.id)]
    return int(entry.id)


# ----------------------------------------------------------------------------- reads
def scope_label(scope: str) -> str:
    return rules.READERS.get(scope, (scope, "", ""))[0]


def scopes(p: Principal | None = None) -> list[MemoryScope]:
    """Who a note of this caller can be for. The owner: every reader. Anyone else: `chat`
    only, since the shared agents read the owner's notes and nobody else's."""
    shared = p is None or p.is_admin
    return [
        MemoryScope(key=key, label=label, kind=kind, description=what)  # type: ignore[arg-type]
        for key, (label, kind, what) in rules.READERS.items()
        if rules.scope_refusal(key, shared=shared) is None
    ]


def _chat_sessions(session: Session, rows: list[Memory]) -> dict[str, str]:
    ids = []
    for row in rows:
        if row.created_via == "chat" and row.created_by_id:
            try:
                ids.append(uuid.UUID(row.created_by_id))
            except ValueError:
                continue
    if not ids:
        return {}
    found = session.execute(
        select(ChatMessage.id, ChatMessage.session_id).where(ChatMessage.id.in_(ids))
    )
    return {str(mid): str(sid) for mid, sid in found}


def out(row: Memory, chats: dict[str, str], successors: dict[uuid.UUID, uuid.UUID]) -> MemoryOut:
    # Only where it is shown: the rule costs a millisecond or two a row.
    flagged = row.status in (*OPEN, "deleted")
    refused = (rules.refusal(row.text) or rules.scope_refusal(row.scope) or "") if flagged else ""
    return MemoryOut(
        id=str(row.id),
        kind=row.kind,  # type: ignore[arg-type]
        scope=row.scope,
        scope_label=scope_label(row.scope),
        text=row.text,
        status=row.status,  # type: ignore[arg-type]
        created_at=row.created_at,
        created_by_kind=row.created_by_kind,  # type: ignore[arg-type]
        created_by_id=row.created_by_id,
        created_via=row.created_via,
        chat_session_id=chats.get(row.created_by_id or ""),
        reason=row.reason or "",
        evidence=[ChatRef(**e, untrusted=True) for e in row.evidence or []],
        decided_at=row.decided_at,
        decided_by=str(row.decided_by) if row.decided_by else None,
        decision_reason=row.decision_reason,
        deleted_at=row.deleted_at,
        supersedes_id=str(row.supersedes_id) if row.supersedes_id else None,
        superseded_by_id=str(successors[row.id]) if row.id in successors else None,
        # Deleted notes too: a restore is refused for the same reason, and says so first.
        refused=refused,
        audit_ids=list(row.audit_ids or []),
    )


def list_memories(
    session: Session,
    p: Principal,
    status: str | None = None,
    kind: str | None = None,
    scope: str | None = None,
    limit: int = 200,
) -> MemoriesOut:
    """The caller's notes, newest first, each with where it came from."""
    _reader(p)
    uid = _uid(p)
    stmt = (
        select(Memory)
        .where(Memory.user_id == uid)
        .order_by(Memory.created_at.desc(), Memory.id)
        .limit(max(1, min(int(limit), LIST_MAX)))
    )
    if status:
        stmt = stmt.where(Memory.status == status)
    if kind:
        stmt = stmt.where(Memory.kind == kind)
    if scope:
        stmt = stmt.where(Memory.scope == scope)
    rows = list(session.execute(stmt).scalars())
    successors = {
        old: new
        for new, old in session.execute(
            select(Memory.id, Memory.supersedes_id).where(
                Memory.user_id == uid, Memory.supersedes_id.in_([r.id for r in rows])
            )
        )
    }
    counts = {
        str(s): int(n)
        for s, n in session.execute(
            select(Memory.status, func.count()).where(Memory.user_id == uid).group_by(Memory.status)
        )
    }
    chats = _chat_sessions(session, rows)
    return MemoriesOut(
        items=[out(r, chats, successors) for r in rows],
        counts=counts,
        open=counts.get("proposed", 0),
        block_max_chars=rules.BLOCK_MAX_CHARS,
        read_only=p.viewing_as,
    )


def counts(session: Session, p: Principal) -> MemoryCounts:
    """The caller's notes by status, for the shell's "waiting" badge: one GROUP BY, no rows."""
    _reader(p)
    by_status = {
        str(s): int(n)
        for s, n in session.execute(
            select(Memory.status, func.count())
            .where(Memory.user_id == _uid(p))
            .group_by(Memory.status)
        )
    }
    return MemoryCounts(counts=by_status, open=by_status.get("proposed", 0))


def get_memory(session: Session, p: Principal, raw_id: str) -> MemoryOut:
    _reader(p)
    row = _mine(session, p, raw_id, lock=False)
    successor = session.execute(
        select(Memory.id).where(Memory.supersedes_id == row.id, Memory.user_id == _uid(p))
    ).scalar_one_or_none()
    return out(row, _chat_sessions(session, [row]), {row.id: successor} if successor else {})


# ---------------------------------------------------------------------------- writes
def _result(
    audit_id: int, row: Memory, detail: str, before: dict[str, Any] | None
) -> MutationResult:
    return MutationResult(audit_id=audit_id, detail=detail, before=before, after=_snapshot(row))


def create(
    session: Session, p: Principal, body: MemoryCreate, *, via: str = "api"
) -> MutationResult:
    """A note the user writes: active at once. `detail` is the note's id; an identical
    note already ACTIVE is returned instead (`after.duplicate_of`). One that an agent
    proposed and that is still waiting is not the user's note in force: 409, accept it."""
    _writer(p)
    clean, scope = _checked(p, body.text, body.scope)
    _lock_user(session, p)
    twin = _twin(session, p, clean, scope)
    if twin is not None and twin.status != "active":
        raise HTTPException(
            status_code=409,
            detail=f"memory_waiting: the same note is waiting in Review ({str(twin.id)[:8]}), "
            "proposed by an agent and not in force; accept it there instead",
        )
    if twin is not None:
        return MutationResult(
            audit_id=(twin.audit_ids or [0])[-1],
            detail=str(twin.id),
            after={**_snapshot(twin), "duplicate_of": str(twin.id)},
        )
    now = datetime.now(UTC)
    row = Memory(
        user_id=_uid(p),
        created_at=now,
        kind=body.kind,
        scope=scope,
        text=clean,
        status="active",
        created_by_kind="user",
        created_by_id=p.actor.id,
        created_via=via,
        reason=body.reason,
        evidence=[],
        decided_at=now,
        decided_by=uuid.UUID(p.actor.id),
        audit_ids=[],
    )
    session.add(row)
    session.flush()
    audit_id = _audit(session, p, CREATED, row, before=None, reason=body.reason, via=via)
    return _result(audit_id, row, str(row.id), None)


def propose(
    session: Session,
    p: Principal,
    kind: str,
    text_: str,
    scope: str,
    reason: str,
    evidence: list[dict[str, Any]] | None,
    *,
    created_by_id: str | None,
    via: str,
) -> tuple[Memory, bool]:
    """An agent's note, PROPOSED: nothing reads it until the user accepts it. Returns
    (row, created); a note already active or proposed is returned instead of a second."""
    _writer(p)
    if kind not in rules.KINDS:
        raise HTTPException(status_code=422, detail=f"memory_kind: one of {', '.join(rules.KINDS)}")
    clean, scope = _checked(p, text_, scope)
    _lock_user(session, p)
    twin = _twin(session, p, clean, scope)
    if twin is not None:
        return twin, False
    now = datetime.now(UTC)
    said_no = _rejected_before(session, p, clean, now)
    if said_no is not None:
        raise HTTPException(
            status_code=409,
            detail="memory_rejected: the user rejected this same note on "
            f"{said_no.decided_at.date().isoformat()}; do not propose it again. If they "
            "want it now, they write it themselves in Review, Owner notes",
        )
    row = Memory(
        user_id=_uid(p),
        created_at=now,
        kind=kind,
        scope=scope,
        text=clean,
        status="proposed",
        created_by_kind="agent",
        created_by_id=created_by_id,
        created_via=via,
        reason=" ".join(strip_bidi(reason or "").split())[:2000],
        evidence=_evidence(evidence),
        audit_ids=[],
    )
    session.add(row)
    session.flush()
    _audit(
        session,
        p,
        PROPOSED,
        row,
        before=None,
        actor_kind="agent",
        actor_id=via,
        via=via,
        extra={"created_by_id": created_by_id},
    )
    return row, True


def _successor(
    session: Session,
    p: Principal,
    old: Memory,
    *,
    kind: str,
    scope: str,
    text_: str,
    reason: str,
    via: str,
    now: datetime,
) -> Memory:
    """A new active note that replaces `old` (kept as `superseded`). Its author is the
    user when the TEXT changed; with the same words in another kind or scope the words
    are still the agent's, so the new note keeps the agent as its author (and the user's
    decision on it, which the CHECK requires) and its reason."""
    same_words = text_ == old.text
    row = Memory(
        user_id=_uid(p),
        created_at=now,
        kind=kind,
        scope=scope,
        text=text_,
        status="active",
        created_by_kind=old.created_by_kind if same_words else "user",
        created_by_id=old.created_by_id if same_words else p.actor.id,
        created_via=old.created_via if same_words else via,
        reason=old.reason if same_words and old.created_by_kind == "agent" else reason,
        # The rows a proposal rested on stay with the note the user made of it.
        evidence=list(old.evidence or []),
        decided_at=now,
        decided_by=uuid.UUID(p.actor.id),
        decision_reason=reason or None,
        supersedes_id=old.id,
        audit_ids=[],
    )
    session.add(row)
    old.status = "superseded"
    session.flush()
    return row


def edit(session: Session, p: Principal, raw_id: str, body: MemoryEdit) -> MutationResult:
    """Supersede an active note with a new one; the old text is kept. 409 when the note
    is no longer active (edited, deleted or decided since the screen read it)."""
    _writer(p)
    _lock_user(session, p)
    old = _mine(session, p, raw_id)
    if old.status != "active":
        raise HTTPException(
            status_code=409, detail=f"this note is {old.status}; only an active note can be edited"
        )
    kind = body.kind or old.kind
    clean, scope = _checked(p, body.text, body.scope or old.scope)
    if clean == old.text and kind == old.kind and scope == old.scope:
        raise HTTPException(status_code=409, detail="the note already says that")
    twin = _twin(session, p, clean, scope, besides=old.id)
    if twin is not None:
        raise HTTPException(
            status_code=409, detail=f"another note already says that ({str(twin.id)[:8]})"
        )
    before = _snapshot(old)
    row = _successor(
        session,
        p,
        old,
        kind=kind,
        scope=scope,
        text_=clean,
        reason=body.reason,
        via="api",
        now=datetime.now(UTC),
    )
    audit_id = _audit(
        session,
        p,
        EDITED,
        row,
        before=before,
        reason=body.reason,
        extra={"supersedes": str(old.id)},
        also=(old,),
    )
    return _result(audit_id, row, str(row.id), before)


def delete(session: Session, p: Principal, raw_id: str, body: MemoryReason) -> MutationResult:
    """Soft delete: no agent is shown the note any more; `restore` brings it back."""
    _writer(p)
    _lock_user(session, p)
    row = _mine(session, p, raw_id)
    if row.status != "active":
        raise HTTPException(
            status_code=409, detail=f"this note is {row.status}; only an active note can be deleted"
        )
    before = _snapshot(row)
    row.status = "deleted"
    row.deleted_at = datetime.now(UTC)
    session.flush()
    audit_id = _audit(session, p, DELETED, row, before=before, reason=body.reason)
    return _result(audit_id, row, str(row.id), before)


def restore(session: Session, p: Principal, raw_id: str, body: MemoryReason) -> MutationResult:
    """Undo a delete. The content rule is applied again (it may be stricter now), and a
    note that now duplicates an active one is not restored beside it."""
    _writer(p)
    _lock_user(session, p)
    row = _mine(session, p, raw_id)
    if row.status != "deleted":
        raise HTTPException(
            status_code=409,
            detail=f"this note is {row.status}; only a deleted note can be restored",
        )
    _checked(p, row.text, row.scope)
    twin = _twin(session, p, row.text, row.scope, besides=row.id)
    if twin is not None:
        raise HTTPException(
            status_code=409, detail=f"another note already says that ({str(twin.id)[:8]})"
        )
    before = _snapshot(row)
    row.status = "active"
    row.deleted_at = None
    session.flush()
    audit_id = _audit(session, p, RESTORED, row, before=before, reason=body.reason)
    return _result(audit_id, row, str(row.id), before)


def accept(session: Session, p: Principal, raw_id: str, body: MemoryAccept) -> MutationResult:
    """A proposed note goes into force: as it is, or edited (a new note superseding the
    proposal: the user's own when its text changed, still the agent's when only the kind
    or the scope did). The content rule runs again either way."""
    _writer(p)
    _lock_user(session, p)
    row = _mine(session, p, raw_id)
    if row.status != "proposed":
        raise HTTPException(status_code=409, detail=f"this note was already {row.status}")
    kind = body.kind or row.kind
    clean, scope = _checked(
        p, body.text if body.text is not None else row.text, body.scope or row.scope
    )
    twin = _twin(session, p, clean, scope, besides=row.id)
    if twin is not None:
        raise HTTPException(
            status_code=409,
            detail=f"another note already says that ({str(twin.id)[:8]}); reject this one",
        )
    now = datetime.now(UTC)
    before = _snapshot(row)
    row.decided_at, row.decided_by, row.decision_reason = now, uuid.UUID(p.actor.id), body.reason
    edited = clean != row.text or kind != row.kind or scope != row.scope
    if not edited:
        row.status = "active"
        session.flush()
        audit_id = _audit(session, p, ACCEPTED, row, before=before, reason=body.reason)
        return _result(audit_id, row, str(row.id), before)
    new = _successor(
        session,
        p,
        row,
        kind=kind,
        scope=scope,
        text_=clean,
        reason=body.reason,
        via="review",
        now=now,
    )
    audit_id = _audit(
        session,
        p,
        ACCEPTED,
        new,
        before=before,
        reason=body.reason,
        via="review",
        extra={"edited": True, "proposal_id": str(row.id)},
        also=(row,),
    )
    return _result(audit_id, new, str(new.id), before)


def reject(session: Session, p: Principal, raw_id: str, body: ReasonBody) -> MutationResult:
    _writer(p)
    _lock_user(session, p)
    row = _mine(session, p, raw_id)
    if row.status != "proposed":
        raise HTTPException(status_code=409, detail=f"this note was already {row.status}")
    before = _snapshot(row)
    row.status = "rejected"
    row.decided_at, row.decided_by, row.decision_reason = (
        datetime.now(UTC),
        uuid.UUID(p.actor.id),
        body.reason,
    )
    session.flush()
    audit_id = _audit(session, p, REJECTED, row, before=before, reason=body.reason)
    return _result(audit_id, row, str(row.id), before)
