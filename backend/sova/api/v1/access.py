"""Who is calling, what they may see, and what they may spend (P5 plan §4).

`principal()` is the one dependency every `/api/v1` handler takes. It never authenticates
by itself: the transport gate stays `sova.api.auth` (loopback with `SOVA_API_AUTH=none`,
or the bearer token), and both of those mean "the owner". P6 adds an identity provider
behind the same function; handlers do not change.

- Sections decide what a user may see (`require_section`). Admin-only areas are not
  sections a grant can hold (`require_admin`).
- A plan decides what a user may spend (`require_capability`): chat, agents, intelligence.
  Intelligence gates the three sections that are the shared engine's output (calls,
  themes, news): with it switched off they read as not available everywhere
  (`Principal.can_see`), and with `delay_hours` they are read that long ago
  (`visible_before`). The delay covers what the engine concluded, not what the fund did:
  a delayed user who also holds `positions` sees live orders and fills, including those
  a call they cannot read yet has caused. That is inherent; do not grant both where the
  delay must hold.
- `X-Sova-View-As: <user id>` lets an admin receive exactly what that user would receive.
  It can only lower what the caller sees, and every mutation refuses while it is set.
- Amounts leave the API only as `Money`; `money()` hides the number for a principal with
  `hide_amounts`, so redaction happens on the server. `qty()` hides quantities by the same
  rule and `free_text()` blanks owner-facing prose that quotes them; `price()` is for
  per-unit prices, which are market data and are not hidden.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1.schemas import AccessOut, Capability, DisplayPrefs, Me, Money, UserOut
from sova.db import session_scope
from sova.execution.manual import NAME as MANUAL
from sova.models import Plan, Portfolio, PortfolioGrant, User, UserAccess
from sova.models.tenancy import ADMIN_SECTIONS, CAPABILITIES, GRANTABLE_SECTIONS

VIEW_AS_HEADER = "x-sova-view-as"
# Sections that are the shared engine's output: gated by the plan's `intelligence`
# capability as well as by the grant (P5 plan §4: "restrictions follow cost").
INTELLIGENCE_SECTIONS = ("calls", "themes", "news")
NO_INTELLIGENCE = "your plan does not include intelligence"
# The longest delay a plan may carry. Anything above it (or not a finite number of
# hours) is not a delay anybody meant: it hides the engine's output altogether.
MAX_DELAY_HOURS = 24 * 365 * 10
ALL_SECTIONS = GRANTABLE_SECTIONS + ADMIN_SECTIONS


@dataclass(frozen=True)
class Principal:
    """The effective caller. `actor` is the authenticated user; `user` differs from it
    only while an admin is previewing someone (`viewing_as`)."""

    user: UserOut
    actor: UserOut
    is_admin: bool
    plan: str
    sections: tuple[str, ...]
    report_kinds: tuple[str, ...]
    capabilities: dict[str, Capability]
    hide_amounts: bool
    portfolio_ids: tuple[uuid.UUID, ...] = field(default=())
    viewing_as: bool = False

    def can_see(self, section: str) -> bool:
        """Granted, and - for the shared engine's output (calls, themes, news) - on a
        plan that includes intelligence. A plan with `intelligence.enabled = false` sees
        none of it anywhere: no route, no feed item, no search hit, no derived count."""
        if section not in self.sections:
            return False
        return section not in INTELLIGENCE_SECTIONS or self.has_intelligence

    @property
    def has_intelligence(self) -> bool:
        return self.is_admin or self.capability("intelligence").enabled

    def capability(self, name: str) -> Capability:
        return self.capabilities.get(name) or Capability(enabled=False)

    @property
    def has_memory(self) -> bool:
        """Owner memory (P5 M4): the plan's `agents` capability with `memory: true`, or an
        admin, whose own notes stay readable and deletable whatever a plan says."""
        if self.is_admin:
            return True
        agents = self.capability("agents")
        return agents.enabled and agents.limits.get("memory") is True


def user_out(user: User) -> UserOut:
    return UserOut(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
    )


def merged_capabilities(
    plan: Plan | None, overrides: dict[str, Any] | None
) -> dict[str, Capability]:
    """Plan entitlements with the user's overrides on top; an unknown or missing
    capability is disabled (fail closed)."""
    out: dict[str, Capability] = {}
    for name in CAPABILITIES:
        merged: dict[str, Any] = {}
        merged.update((plan.entitlements if plan else {}).get(name) or {})
        merged.update((overrides or {}).get(name) or {})
        enabled = bool(merged.pop("enabled", False))
        out[name] = Capability(enabled=enabled, limits=merged)
    return out


def access_out(access: UserAccess | None) -> AccessOut:
    if access is None:
        return AccessOut(sections=[], report_kinds=[], hide_amounts=True, plan_key="family")
    return AccessOut(
        sections=list(access.sections),
        report_kinds=list(access.report_kinds),
        hide_amounts=access.hide_amounts,
        plan_key=access.plan_key,
        overrides=dict(access.overrides or {}),
        updated_at=access.updated_at,
    )


def _owner(session: Session) -> User:
    owner = (
        session.execute(
            select(User)
            .where(User.role == "owner", User.is_active.is_(True))
            .order_by(User.created_at)
        )
        .scalars()
        .first()
    )
    if owner is None:
        raise HTTPException(status_code=503, detail="no owner user yet: run `sova paper init`")
    return owner


def _for_owner(session: Session, owner: User) -> Principal:
    # Never the manual account: it is read through its own routes only, so no fund figure,
    # feed or tool can include it (sova/execution/manual.py).
    portfolios = session.execute(
        select(Portfolio.id).where(
            Portfolio.owner_id == owner.id,
            Portfolio.is_active.is_(True),
            Portfolio.name != MANUAL,
        )
    ).scalars()
    out = user_out(owner)
    return Principal(
        user=out,
        actor=out,
        is_admin=True,
        plan="owner",
        sections=ALL_SECTIONS,
        report_kinds=("*",),
        capabilities=merged_capabilities(session.get(Plan, "owner"), None),
        hide_amounts=False,
        portfolio_ids=tuple(portfolios),
    )


def _for_invited(session: Session, user: User, actor: User) -> Principal:
    access = session.get(UserAccess, user.id)
    plan_key = access.plan_key if access else "family"
    grants = session.execute(
        select(PortfolioGrant.portfolio_id).where(
            PortfolioGrant.user_id == user.id, PortfolioGrant.revoked_at.is_(None)
        )
    ).scalars()
    return Principal(
        user=user_out(user),
        actor=user_out(actor),
        is_admin=False,
        plan=plan_key,
        sections=tuple(s for s in (access.sections if access else ()) if s in GRANTABLE_SECTIONS),
        report_kinds=tuple(access.report_kinds) if access else (),
        capabilities=merged_capabilities(
            session.get(Plan, plan_key), access.overrides if access else None
        ),
        hide_amounts=access.hide_amounts if access else True,
        portfolio_ids=tuple(dict.fromkeys(grants)),
        viewing_as=user.id != actor.id,
    )


def resolve(session: Session, view_as: str | None) -> Principal:
    """The principal for a request that has passed the transport gate."""
    owner = _owner(session)
    if not view_as:
        return _for_owner(session, owner)
    try:
        target_id = uuid.UUID(view_as)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Sova-View-As must be a user id") from exc
    if target_id == owner.id:  # viewing as yourself is not a preview
        return _for_owner(session, owner)
    target = session.get(User, target_id)
    if target is None or not target.is_active:
        raise HTTPException(status_code=404, detail="no such user to view as")
    return _for_invited(session, target, owner)


def principal(request: Request) -> Principal:
    with session_scope() as session:
        return resolve(session, request.headers.get(VIEW_AS_HEADER))


Caller = Annotated[Principal, Depends(principal)]


def require_section(section: str):
    def dependency(p: Caller) -> Principal:
        if section not in p.sections:
            raise HTTPException(status_code=403, detail=f"section '{section}' is not granted")
        if not p.can_see(section):  # granted, but the plan has intelligence switched off
            raise HTTPException(status_code=403, detail=NO_INTELLIGENCE)
        return p

    return dependency


def require_capability(name: str):
    def dependency(p: Caller) -> Principal:
        if not p.capability(name).enabled:
            raise HTTPException(status_code=403, detail=f"plan '{p.plan}' does not include {name}")
        return p

    return dependency


def require_admin(p: Caller) -> Principal:
    """Admin-only reads (operations, review, access)."""
    if not p.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    return p


def require_admin_write(p: Caller) -> Principal:
    """Every mutation: a human admin acting as themselves, never while previewing."""
    if p.viewing_as:
        raise HTTPException(status_code=403, detail="exit 'view as' before changing anything")
    if not p.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    return p


Admin = Annotated[Principal, Depends(require_admin)]
AdminWrite = Annotated[Principal, Depends(require_admin_write)]
Performance = Annotated[Principal, Depends(require_section("performance"))]
# `PortfolioView`, not `Portfolio`: that name is the ORM model in this module.
PortfolioView = Annotated[Principal, Depends(require_section("portfolio"))]
Positions = Annotated[Principal, Depends(require_section("positions"))]
Calls = Annotated[Principal, Depends(require_section("calls"))]
Themes = Annotated[Principal, Depends(require_section("themes"))]
News = Annotated[Principal, Depends(require_section("news"))]
Reports = Annotated[Principal, Depends(require_section("reports"))]


NO_MEMORY = "does not include memory"


def require_memory(p: Caller) -> Principal:
    """Owner memory, read side: the caller's own notes. An admin previewing someone reads
    that person's notes, as that person would (writes refuse while previewing)."""
    if not p.has_memory:
        raise HTTPException(status_code=403, detail=f"plan '{p.plan}' {NO_MEMORY}")
    return p


def require_memory_write(p: Caller) -> Principal:
    """Owner memory, write side: the caller's own notes, never while previewing."""
    if p.viewing_as:
        raise HTTPException(status_code=403, detail="exit 'view as' before changing anything")
    return require_memory(p)


MemoryReader = Annotated[Principal, Depends(require_memory)]
MemoryWriter = Annotated[Principal, Depends(require_memory_write)]

# An `intelligence.delay_hours` nobody can read as a sane number of hours hides
# everything (fail closed) instead of meaning "no delay".
_NOTHING_VISIBLE = datetime(1970, 1, 1, tzinfo=UTC)


def intelligence_delay(p: Principal) -> timedelta | None:
    """The plan's delay on the shared engine's output, or None when the caller reads it
    live. Raises ValueError for anything that is not a finite number of hours between 0
    and MAX_DELAY_HOURS (a string, a boolean, NaN, a negative, 1e400)."""
    raw = p.capability("intelligence").limits.get("delay_hours")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | float | Decimal):
        raise ValueError("delay_hours must be a number of hours")
    try:
        hours = float(raw)
    except OverflowError as exc:  # an integer too large for a float
        raise ValueError("delay_hours is out of range") from exc
    if hours != hours or hours < 0 or hours > MAX_DELAY_HOURS:
        raise ValueError(f"delay_hours must be between 0 and {MAX_DELAY_HOURS}")
    return timedelta(hours=hours) if hours > 0 else None


def visible_before(p: Principal, now: datetime | None = None) -> datetime | None:
    """The newest instant of intelligence output (events, themes, predictions and what
    is derived from them) this caller may read: None when their plan is live, else
    `now - intelligence.delay_hours`. Every read of those tables takes this cutoff, so a
    delayed plan sees the views as they stood then: rows that came later are left out,
    and a score, a triage or an analysis written later reads as not yet done. The owner
    and the seeded family plan have no delay.

    What a delay cannot hide. Trading rows are not intelligence: a delayed viewer who
    also holds `positions` sees orders, fills and positions live, including the ones a
    call registered inside the delay caused (a `call_follower` buy an hour ago names the
    instrument and the direction of a call they may not read until tomorrow). The delay
    covers the engine's reasoning and its scores, not what the fund did with them; a
    plan that must hide both should not be granted `positions`. Feed health on
    `/sources` (last error, last skip) is operational and is shown as it is now."""
    try:
        delay = intelligence_delay(p)
    except (TypeError, ValueError, OverflowError):
        return _NOTHING_VISIBLE
    if delay is None:
        return None
    return (now or datetime.now(UTC)) - delay


def money(p: Principal, amount: Decimal | int | float | str | None, currency: str) -> Money:
    """An amount for this caller: hidden (None) when they may not see amounts."""
    if amount is None or p.hide_amounts:
        return Money(amount=None, currency=currency)
    return Money(
        amount=str(Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        currency=currency,
    )


def qty(p: Principal, quantity: Decimal | int | float | str | None) -> str | None:
    """A quantity for this caller, hidden by the same rule as `money()`: units times a
    public price is an amount."""
    if quantity is None or p.hide_amounts:
        return None
    return format(Decimal(str(quantity)).normalize(), "f")


def price(amount: Decimal | int | float | str | None, currency: str) -> Money:
    """A per-unit price (a mark, a fill price, an average cost). Not hidden: a price is
    market data, and without the quantity it says nothing about the size of the book.
    Kept to 8 places because crypto and small-cap prices need more than cents."""
    if amount is None:
        return Money(amount=None, currency=currency)
    value = Decimal(str(amount)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    text = format(value.normalize(), "f")
    if "." not in text or len(text.split(".")[1]) < 2:
        text = format(value.quantize(Decimal("0.01")), "f")
    return Money(amount=text, currency=currency)


def free_text(p: Principal, text: str | None) -> str:
    """Text written for the owner (decision reasons, risk-check details, rationales)
    quotes notionals and sizes, so it is an amount channel (lessons/0027): blank for a
    viewer whose amounts are hidden."""
    return "" if p.hide_amounts or not text else text


def ledger_text(p: Principal, exc: Exception) -> str:
    """Why the ledger could not produce a figure. Its messages name symbols and quote
    quantities ("fills today (bought 12, sold 3) exceed the position held"), so a viewer
    whose amounts are hidden gets a plain sentence instead."""
    return "the ledger could not produce this figure" if p.hide_amounts else str(exc)


def portfolio_for(session: Session, p: Principal) -> Portfolio:
    """The portfolio this caller reads: their own, else the first one granted to them."""
    if not p.portfolio_ids:
        raise HTTPException(status_code=404, detail="no portfolio is visible to this user")
    portfolio = (
        session.execute(
            select(Portfolio)
            .where(Portfolio.id.in_(p.portfolio_ids))
            .order_by(Portfolio.created_at)
        )
        .scalars()
        .first()
    )
    if portfolio is None:
        raise HTTPException(status_code=404, detail="no portfolio is visible to this user")
    return portfolio


def me(session: Session, p: Principal) -> Me:
    base = "USD"
    if p.portfolio_ids:
        base = portfolio_for(session, p).base_currency
    return Me(
        user=p.user,
        is_admin=p.is_admin,
        plan=p.plan,
        sections=list(p.sections),
        report_kinds=list(p.report_kinds),
        capabilities=p.capabilities,
        hide_amounts=p.hide_amounts,
        viewing_as=p.user if p.viewing_as else None,
        base_currency=base,
        memory=p.has_memory,
        display=display_of(session, p),
    )


def display_of(session: Session, p: Principal) -> DisplayPrefs | None:
    """The saved Display choices of the person at the screen: the ACTOR's row, so an
    admin's own look stays while they preview someone. None when nothing is saved, or
    when what is stored no longer fits the shipped sets (a palette that was removed)."""
    from pydantic import ValidationError

    stored = session.execute(
        select(User.display).where(User.id == uuid.UUID(p.actor.id))
    ).scalar_one_or_none()
    if not isinstance(stored, dict):
        return None
    try:
        return DisplayPrefs.model_validate(stored)
    except ValidationError:
        return None


def save_display(session: Session, p: Principal, body: DisplayPrefs) -> DisplayPrefs:
    """`PUT /me/display`: the caller's own row and nothing else. Refused while previewing
    (the row would be the admin's, chosen on someone else's screen). Not audited: a look
    is not a permission, a setting or money."""
    if p.viewing_as:
        raise HTTPException(status_code=403, detail="exit 'view as' before changing anything")
    # Not previewing, so the actor is the caller: the same row `display_of` reads.
    user = session.get(User, uuid.UUID(p.actor.id))
    if user is None:
        raise HTTPException(status_code=404, detail="no such user")
    user.display = body.model_dump()
    session.flush()
    return body
