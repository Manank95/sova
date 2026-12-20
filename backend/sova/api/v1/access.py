"""Who is calling, what they may see, and what they may spend (P5 plan §4).

`principal()` is the one dependency every `/api/v1` handler takes. It never authenticates
by itself: the transport gate stays `sova.api.auth` (loopback with `SOVA_API_AUTH=none`,
or the bearer token), and both of those mean "the owner". P6 adds an identity provider
behind the same function; handlers do not change.

- Sections decide what a user may see (`require_section`). Admin-only areas are not
  sections a grant can hold (`require_admin`).
- A plan decides what a user may spend (`require_capability`): chat, agents, intelligence.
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
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1.schemas import AccessOut, Capability, Me, Money, UserOut
from sova.db import session_scope
from sova.models import Plan, Portfolio, PortfolioGrant, User, UserAccess
from sova.models.tenancy import ADMIN_SECTIONS, CAPABILITIES, GRANTABLE_SECTIONS

VIEW_AS_HEADER = "x-sova-view-as"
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
        return section in self.sections

    def capability(self, name: str) -> Capability:
        return self.capabilities.get(name) or Capability(enabled=False)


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
    portfolios = session.execute(
        select(Portfolio.id).where(Portfolio.owner_id == owner.id, Portfolio.is_active.is_(True))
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
        if not p.can_see(section):
            raise HTTPException(status_code=403, detail=f"section '{section}' is not granted")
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
    )
