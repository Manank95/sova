"""`/api/v1` routes of P5 M5: skills, skill versions and the weekly review
(sova/api/v1/skill_review.py). Admin only. Reads use `Admin`; the two decisions use
`AdminWrite` (a human admin acting as themselves, never while previewing), an
`Idempotency-Key` and a reason, and write one audit row each. Parameter and allocation
proposals are decided through `/proposals/{id}/accept|reject` (chat_routes.py)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query

from sova.api.v1 import controls, skill_review
from sova.api.v1.access import Admin, AdminWrite
from sova.api.v1.schemas import (
    MutationResult,
    ReasonBody,
    ReviewInbox,
    ReviewRunsOut,
    SkillActivateBody,
    SkillsOut,
    SkillVersionDetail,
    SkillVersionsOut,
)
from sova.config import get_settings
from sova.db import session_scope

router = APIRouter()
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.get("/skills", response_model=SkillsOut)
def get_skills(p: Admin) -> SkillsOut:
    """Every skill: the version in force, what is staged, and the trial of a version the
    owner put into force."""
    with session_scope() as session:
        return skill_review.list_skills(session, p)


@router.get("/skills/{key}/versions", response_model=SkillVersionsOut)
def get_skill_versions(key: str, p: Admin) -> SkillVersionsOut:
    with session_scope() as session:
        return skill_review.versions(session, p, key)


@router.get("/skill-versions/{version_id}", response_model=SkillVersionDetail)
def get_skill_version(version_id: str, p: Admin) -> SkillVersionDetail:
    """The text, a unified diff against the version in force (computed here), the
    evaluation and the trial. `model_written`: the text is the reviewer's, untrusted."""
    with session_scope() as session:
        return skill_review.detail(session, p, version_id)


@router.post("/skill-versions/{version_id}/activate", response_model=MutationResult)
def activate_skill_version(
    version_id: str,
    body: SkillActivateBody,
    p: AdminWrite,
    idempotency_key: IdempotencyKey = None,
) -> MutationResult:
    """Staged -> active (the previous one retired), or a retired one back into force (the
    rollback). 409 when the version in force is not `expected_active_id`; 422 for a
    reviewer draft without `unevaluated_ack`, or one the policy now refuses."""
    with session_scope() as session:
        return controls.idempotent(
            session,
            p,
            idempotency_key,
            f"POST /skill-versions/{version_id}/activate",
            body,
            lambda: skill_review.activate(session, p, version_id, body),
        )


@router.post("/skill-versions/{version_id}/reject", response_model=MutationResult)
def reject_skill_version(
    version_id: str, body: ReasonBody, p: AdminWrite, idempotency_key: IdempotencyKey = None
) -> MutationResult:
    with session_scope() as session:
        return controls.idempotent(
            session,
            p,
            idempotency_key,
            f"POST /skill-versions/{version_id}/reject",
            body,
            lambda: skill_review.reject(session, p, version_id, body),
        )


@router.get("/review/inbox", response_model=ReviewInbox)
def get_review_inbox(p: Admin) -> ReviewInbox:
    """What waits for the owner, per queue: action, parameter and allocation proposals,
    proposed notes, staged skill versions."""
    with session_scope() as session:
        return skill_review.inbox(session, p)


@router.get("/review/runs", response_model=ReviewRunsOut)
def get_review_runs(p: Admin, limit: Annotated[int, Query(ge=1, le=100)] = 20) -> ReviewRunsOut:
    """The weekly review's runs, newest first: when, what it cost, what it drafted, what
    the policy refused and what it was not shown."""
    with session_scope() as session:
        return skill_review.review_runs(session, p, get_settings(), limit)
