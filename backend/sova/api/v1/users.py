"""Users, their section grants and plans (P5 plan §4). Admin only; every change is
audited with the admin as the actor. Creating a user row gives nobody a way in: there is
no login before P6, and the API stays on loopback."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1.access import (
    MAX_DELAY_HOURS,
    Principal,
    access_out,
    merged_capabilities,
    user_out,
)
from sova.api.v1.schemas import (
    AccessLimits,
    AccessOptions,
    AccessOut,
    AccessPatch,
    AdminOnlySection,
    GrantableSection,
    MutationResult,
    PlanOut,
    UserCreate,
    UserWithAccess,
)
from sova.execution.manual import NAME as MANUAL
from sova.models import Plan, Portfolio, PortfolioGrant, User, UserAccess
from sova.models.tenancy import ADMIN_SECTIONS, CAPABILITIES, GRANTABLE_SECTIONS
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


# The largest number any limit may hold (an allowance, a count, hours): a bound that
# keeps a typo from becoming "unlimited" and a float from overflowing downstream.
LIMIT_MAX = 1_000_000_000

# What each grantable section shows, and why each admin-only area cannot be granted
# (P5 plan §4). The keys are checked against `models.tenancy` when the module loads, so a
# section added there without words here fails at import, not on screen.
SECTION_WORDS: dict[str, tuple[str, str]] = {
    "performance": (
        "Performance",
        "Desk figures, the strategy board, equity curves, strategy statistics",
    ),
    "portfolio": ("Portfolio", "Allocation, exposure, the treemap"),
    "positions": ("Positions", "Positions, orders, fills, decisions, the audit drawer"),
    "calls": ("Calls", "The predictions ledger, the scoreboard, calibration"),
    "themes": ("Themes", "Themes, watch lists, the graph, the map"),
    "news": ("News", "The event stream, the ticker, sources"),
    "reports": ("Reports", "Written reports, one report kind at a time"),
}
ADMIN_ONLY_WORDS: dict[str, tuple[str, str]] = {
    "review": (
        "Review",
        "Accepting or rejecting notes, skill versions and proposals changes how the "
        "agents behave: the owner's decision only.",
    ),
    "ops": (
        "Operations",
        "Jobs, cost, the doctor and the audit log show the whole system, every user's "
        "spend included.",
    ),
    "controls": (
        "Controls",
        "Pause, flatten, allocation and risk limits move the fund: never granted.",
    ),
    "access": ("Access", "Deciding who sees what is the owner's."),
}
assert set(SECTION_WORDS) == set(GRANTABLE_SECTIONS), "SECTION_WORDS is out of step"
assert set(ADMIN_ONLY_WORDS) == set(ADMIN_SECTIONS), "ADMIN_ONLY_WORDS is out of step"
REASON_MIN, REASON_MAX = 3, 500


def access_options(session: Session) -> AccessOptions:
    """What an access row can hold: the sections that can be granted and what each shows,
    the admin-only areas and why, the report kinds that exist, and the bounds
    `update_access` validates against. Read only."""
    from sova.api.v1 import reports
    from sova.config import get_settings

    plans = [
        key
        for key in session.execute(select(Plan.key).order_by(Plan.key)).scalars()
        if key != "owner"
    ]
    return AccessOptions(
        grantable=[
            GrantableSection(key=key, label=SECTION_WORDS[key][0], contains=SECTION_WORDS[key][1])
            for key in GRANTABLE_SECTIONS
        ],
        admin_only=[
            AdminOnlySection(
                key=key, label=ADMIN_ONLY_WORDS[key][0], reason=ADMIN_ONLY_WORDS[key][1]
            )
            for key in ADMIN_SECTIONS
        ],
        report_kinds=sorted(reports.known_kinds(get_settings())),
        limits=AccessLimits(
            capabilities=list(CAPABILITIES),
            plans=plans,
            delay_hours_max=MAX_DELAY_HOURS,
            number_max=LIMIT_MAX,
            reason_min=REASON_MIN,
            reason_max=REASON_MAX,
        ),
    )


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
        for name, change in body.overrides.items():
            _check_limits(name, change.model_extra or {})
    if body.report_kinds is not None:
        _check_report_kinds(body.report_kinds)


def _check_limits(capability: str, limits: dict) -> None:
    """A capability limit that is a number is finite, not negative and bounded; the
    intelligence delay must BE such a number, at most `access.MAX_DELAY_HOURS`. Stored
    junk would otherwise only be caught at read time, where it hides everything."""
    for key, value in limits.items():
        is_number = isinstance(value, int | float) and not isinstance(value, bool)
        if capability == "intelligence" and key == "delay_hours":
            if not is_number or not (0 <= value <= MAX_DELAY_HOURS):
                raise HTTPException(
                    status_code=422,
                    detail=f"intelligence.delay_hours must be a number of hours from 0 to "
                    f"{MAX_DELAY_HOURS}",
                )
            continue
        if is_number and not (0 <= value <= LIMIT_MAX):  # NaN and the infinities fail too
            raise HTTPException(
                status_code=422,
                detail=f"{capability}.{key} must be a finite number from 0 to {LIMIT_MAX}",
            )


def _check_report_kinds(kinds: list[str]) -> None:
    """Report kinds an invited user may be given: ones that exist. `*` (every kind,
    present and future) is the owner's and is not grantable."""
    from sova.api.v1 import reports
    from sova.config import get_settings

    if "*" in kinds:
        raise HTTPException(
            status_code=422, detail="'*' (every report kind) is the owner's; name the kinds"
        )
    known = reports.known_kinds(get_settings())
    unknown = sorted(set(kinds) - known)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown report kind: {', '.join(unknown)} (known: {', '.join(sorted(known))})",
        )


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
        select(Portfolio.id).where(
            Portfolio.owner_id == actor_id,
            Portfolio.is_active.is_(True),
            Portfolio.name != MANUAL,  # the owner's own account is never shared
        )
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
