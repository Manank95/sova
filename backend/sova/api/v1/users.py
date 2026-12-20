"""Users, their section grants and plans (P5 plan §4). Admin only; every change is
audited with the admin as the actor. Creating a user row gives nobody a way in: there is
no login before P6, and the API stays on loopback."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal, access_out, merged_capabilities, user_out
from sova.api.v1.schemas import (
    AccessOut,
    AccessPatch,
    MutationResult,
    PlanOut,
    UserCreate,
    UserWithAccess,
)
from sova.models import Plan, Portfolio, PortfolioGrant, User, UserAccess
from sova.models.tenancy import CAPABILITIES, GRANTABLE_SECTIONS
from sova.services import audit


def list_plans(session: Session) -> list[PlanOut]:
    return [
        PlanOut(key=plan.key, name=plan.name, capabilities=merged_capabilities(plan, None))
        for plan in session.execute(select(Plan).order_by(Plan.key)).scalars()
    ]


def list_users(session: Session) -> list[UserWithAccess]:
    out = []
    for user in session.execute(select(User).order_by(User.created_at)).scalars():
        if user.role == "owner":
            shown = AccessOut(
                sections=list(GRANTABLE_SECTIONS),
                report_kinds=["*"],
                hide_amounts=False,
                plan_key="owner",
            )
        else:
            shown = access_out(session.get(UserAccess, user.id))
        out.append(UserWithAccess(**user_out(user).model_dump(), access=shown))
    return out


def _validated(session: Session, body: AccessPatch) -> None:
    if body.sections is not None:
        unknown = sorted(set(body.sections) - set(GRANTABLE_SECTIONS))
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"not grantable: {', '.join(unknown)} (admin-only areas cannot be granted)",
            )
    if body.plan_key is not None and session.get(Plan, body.plan_key) is None:
        raise HTTPException(status_code=422, detail=f"no plan '{body.plan_key}'")
    if body.plan_key == "owner":
        raise HTTPException(status_code=422, detail="the owner plan cannot be assigned")
    if body.overrides is not None:
        unknown = sorted(set(body.overrides) - set(CAPABILITIES))
        if unknown:
            raise HTTPException(status_code=422, detail=f"unknown capability: {', '.join(unknown)}")


def create_user(session: Session, p: Principal, body: UserCreate) -> MutationResult:
    """An invited user with no sections, amounts hidden, and a view grant on the admin's
    portfolio. The admin then switches sections on."""
    email = body.email.strip().lower()
    if session.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="a user with this email exists")
    if body.plan_key == "owner" or session.get(Plan, body.plan_key) is None:
        raise HTTPException(status_code=422, detail=f"plan '{body.plan_key}' cannot be assigned")
    actor_id = uuid.UUID(p.actor.id)
    user = User(email=email, display_name=body.display_name.strip(), role="invited")
    session.add(user)
    session.flush()
    session.add(
        UserAccess(
            user_id=user.id,
            sections=[],
            report_kinds=[],
            hide_amounts=True,
            plan_key=body.plan_key,
            overrides={},
            updated_by=actor_id,
        )
    )
    for portfolio_id in session.execute(
        select(Portfolio.id).where(Portfolio.owner_id == actor_id, Portfolio.is_active.is_(True))
    ).scalars():
        session.add(
            PortfolioGrant(
                portfolio_id=portfolio_id, user_id=user.id, scope="view", granted_by=actor_id
            )
        )
    entry = audit.record(
        session,
        "user",
        "user.created",
        actor_id=p.actor.id,
        object_type="user",
        object_id=str(user.id),
        after={"email": email, "plan_key": body.plan_key},
        context={"reason": body.reason},
    )
    session.flush()
    return MutationResult(audit_id=entry.id, detail=str(user.id))


def update_access(
    session: Session, p: Principal, user_id: str, body: AccessPatch
) -> MutationResult:
    try:
        target = session.get(User, uuid.UUID(user_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="user id must be a UUID") from exc
    if target is None:
        raise HTTPException(status_code=404, detail="no such user")
    if target.role == "owner":
        raise HTTPException(status_code=422, detail="an owner's access is not configurable")
    _validated(session, body)
    access = session.get(UserAccess, target.id)
    if access is None:
        access = UserAccess(user_id=target.id, sections=[], report_kinds=[], overrides={})
        session.add(access)
        session.flush()
    before = access_out(access).model_dump(mode="json", exclude={"updated_at"})
    if body.sections is not None:
        access.sections = [s for s in GRANTABLE_SECTIONS if s in set(body.sections)]
    if body.report_kinds is not None:
        access.report_kinds = sorted(set(body.report_kinds))
    if body.hide_amounts is not None:
        access.hide_amounts = body.hide_amounts
    if body.plan_key is not None:
        access.plan_key = body.plan_key
    if body.overrides is not None:
        access.overrides = {
            name: change.model_dump(exclude_none=True) for name, change in body.overrides.items()
        }
    access.updated_by = uuid.UUID(p.actor.id)
    access.updated_at = datetime.now(UTC)
    session.flush()
    entry = audit.record(
        session,
        "user",
        "user.access_changed",
        actor_id=p.actor.id,
        object_type="user",
        object_id=str(target.id),
        before=before,
        after=access_out(access).model_dump(mode="json", exclude={"updated_at"}),
        context={"reason": body.reason},
    )
    session.flush()
    return MutationResult(audit_id=entry.id)
