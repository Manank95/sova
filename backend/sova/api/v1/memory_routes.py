"""`/api/v1` routes of P5 M4: owner memory (sova/api/v1/memories.py).

The caller's own notes only. Reads and writes need the plan's `agents.memory` (an admin
always has it): writes are NOT admin-only, a family member whose plan has memory keeps
notes of their own. Reads work while an admin previews someone: the previewed person's
notes, read-only (notes steer agents the owner runs; chat transcripts stay private, see
memories.py). Every write needs an `Idempotency-Key`, writes one audit row (text before
and after), and is refused while previewing (`MemoryWriter`). Nothing is hard-deleted.
The reason is optional on create, edit, delete and restore, required on accept and
reject.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query

from sova.api.v1 import controls, memories
from sova.api.v1.access import MemoryReader, MemoryWriter
from sova.api.v1.schemas import (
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
from sova.db import session_scope

router = APIRouter()
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
Status = Literal["proposed", "active", "superseded", "deleted", "rejected"]
Kind = Literal["preference", "decision", "correction", "fact"]


@router.get("/memories", response_model=MemoriesOut)
def get_memories(
    p: MemoryReader,
    status: Status | None = None,
    kind: Kind | None = None,
    scope: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=memories.LIST_MAX)] = 200,
) -> MemoriesOut:
    with session_scope() as session:
        return memories.list_memories(session, p, status, kind, scope, limit)


# Declared before `/memories/{memory_id}` so "count" and "scopes" are never read as ids.
@router.get("/memories/count", response_model=MemoryCounts)
def get_memory_count(p: MemoryReader) -> MemoryCounts:
    """The caller's notes by status: what the shell's "waiting" badge asks on every page."""
    with session_scope() as session:
        return memories.counts(session, p)


@router.get("/memories/scopes", response_model=list[MemoryScope])
def get_memory_scopes(p: MemoryReader) -> list[MemoryScope]:
    """Who a note of the caller can be for. The owner: every agent that reads notes,
    `chat`, and `all`. Anyone else: `chat` only (the shared agents read the owner's notes)."""
    return memories.scopes(p)


@router.get("/memories/{memory_id}", response_model=MemoryOut)
def get_memory(memory_id: str, p: MemoryReader) -> MemoryOut:
    with session_scope() as session:
        return memories.get_memory(session, p, memory_id)


def _write(p, key: str | None, route: str, body, fn) -> MutationResult:
    with session_scope() as session:
        return controls.idempotent(session, p, key, route, body, lambda: fn(session))


@router.post("/memories", response_model=MutationResult, status_code=201)
def post_memory(
    body: MemoryCreate, p: MemoryWriter, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """A note in force at once. `detail` is its id. A 422 names what a note can never
    say (risk limits, allocations, promotion, live trading, access, the safety rules)."""
    return _write(
        p,
        idempotency_key,
        "POST /memories",
        body,
        lambda session: memories.create(session, p, body),
    )


@router.patch("/memories/{memory_id}", response_model=MutationResult)
def patch_memory(
    memory_id: str, body: MemoryEdit, p: MemoryWriter, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """Edit = a new note that supersedes this one (`detail` is the new id). 409 when this
    note is no longer active."""
    return _write(
        p,
        idempotency_key,
        f"PATCH /memories/{memory_id}",
        body,
        lambda session: memories.edit(session, p, memory_id, body),
    )


@router.delete("/memories/{memory_id}", response_model=MutationResult)
def delete_memory(
    memory_id: str,
    p: MemoryWriter,
    body: MemoryReason | None = None,
    idempotency_key: IdempotencyKey = None,
) -> MutationResult:
    """Soft delete; `POST .../restore` undoes it."""
    body = body or MemoryReason()
    return _write(
        p,
        idempotency_key,
        f"DELETE /memories/{memory_id}",
        body,
        lambda session: memories.delete(session, p, memory_id, body),
    )


@router.post("/memories/{memory_id}/restore", response_model=MutationResult)
def restore_memory(
    memory_id: str,
    p: MemoryWriter,
    body: MemoryReason | None = None,
    idempotency_key: IdempotencyKey = None,
) -> MutationResult:
    body = body or MemoryReason()
    return _write(
        p,
        idempotency_key,
        f"POST /memories/{memory_id}/restore",
        body,
        lambda session: memories.restore(session, p, memory_id, body),
    )


@router.post("/memories/{memory_id}/accept", response_model=MutationResult)
def accept_memory(
    memory_id: str, body: MemoryAccept, p: MemoryWriter, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    """A proposed note goes into force, as proposed or as edited here (`detail` is the
    id of the note in force). 409 when it was already decided."""
    return _write(
        p,
        idempotency_key,
        f"POST /memories/{memory_id}/accept",
        body,
        lambda session: memories.accept(session, p, memory_id, body),
    )


@router.post("/memories/{memory_id}/reject", response_model=MutationResult)
def reject_memory(
    memory_id: str, body: ReasonBody, p: MemoryWriter, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    return _write(
        p,
        idempotency_key,
        f"POST /memories/{memory_id}/reject",
        body,
        lambda session: memories.reject(session, p, memory_id, body),
    )
