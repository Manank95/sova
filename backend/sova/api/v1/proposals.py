"""Proposals: owner actions an agent drafted (P5 plan §8, the propose tier).

A proposal does nothing. It stores the exact request the owner would send, the agent's
reason, the rows it rests on and the state it was drafted against. The owner accepts or
rejects it from Review:

- `accept` runs the SAME function the dashboard control runs (`controls.pause`,
  `resume`, `flatten`, `set_target`, `theme_views.merge`) with the admin's principal, so
  every guard of that control applies, and stores the action's audit id on the proposal.
- A proposal whose ground has moved since it was drafted is refused (409), by comparing
  the stored `expected` snapshot with the state now: the stale-screen rule of the
  admin-guarded controls (lessons/0028), applied to a draft that may be days old.
- A proposal is decided once; an open one older than `TTL` reads `expired` and cannot be
  accepted.

What can be proposed is `ACTIONS` and nothing else. Allocation bounds and risk limits
are not here and must never be (controls.py): nothing may propose them.

P5 M5 adds two kinds that only the weekly review drafts (sova/intelligence/review.py):
`allocation` (the `set_target` action, accepted through `controls.set_target` exactly as
an `action` one) and `param` (accepted through `controls.set_strategy_param`, which checks
the review's allowlist and bounds again). Neither is in `ACTIONS`, so chat's propose tool
can never draft them; both carry the review's evidence in `payload.review`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1 import calls as call_views
from sova.api.v1 import controls, theme_views
from sova.api.v1.access import Principal, portfolio_for, visible_before
from sova.api.v1.schemas import (
    ChatRef,
    MutationResult,
    ProposalAccept,
    ProposalOut,
    ProposalsOut,
    ReasonBody,
    ReviewProposalDetail,
    TargetBody,
    ThemeMergeBody,
)
from sova.api.v1.strategies import get_strategy
from sova.execution import portfolio as ledger
from sova.models import ChatMessage, Portfolio, Proposal, Theme
from sova.services import audit

TTL = timedelta(days=14)
DRAFTED, ACCEPTED, REJECTED = "proposal.drafted", "proposal.accepted", "proposal.rejected"
MAX_EVIDENCE = 12


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StrategyParams(_Params):
    strategy: str = Field(min_length=1, max_length=100)


class TargetParams(StrategyParams):
    target_pct: float = Field(ge=0, le=100)


class MergeParams(_Params):
    keep: str = Field(max_length=60)
    drop: str = Field(max_length=60)


# action -> (params model, method, path template, one-line summary)
ACTIONS: dict[str, tuple[type[_Params], str, str, str]] = {
    "pause": (StrategyParams, "POST", "/api/v1/strategies/{strategy}/pause", "Pause {strategy}"),
    "resume": (
        StrategyParams,
        "POST",
        "/api/v1/strategies/{strategy}/resume",
        "Resume {strategy}",
    ),
    "flatten": (
        StrategyParams,
        "POST",
        "/api/v1/strategies/{strategy}/flatten",
        "Flatten {strategy} (close every position, cancel queued buys)",
    ),
    "set_target": (
        TargetParams,
        "PUT",
        "/api/v1/portfolio/allocations/{strategy}",
        "Set the allocation target of {strategy} to {target_pct}%",
    ),
    "theme_merge": (MergeParams, "POST", "/api/v1/themes/merge", "Merge theme {drop} into {keep}"),
}


def _theme(session: Session, raw: str) -> Theme:
    theme = theme_views.get_theme(session, raw, None)
    if theme is None:
        raise HTTPException(status_code=404, detail="no such theme")
    return theme


def validated(action: str, params: dict[str, Any]) -> _Params:
    if action not in ACTIONS:
        raise HTTPException(
            status_code=422,
            detail=f"'{action}' cannot be proposed; the actions are {', '.join(ACTIONS)}",
        )
    try:
        return ACTIONS[action][0].model_validate(params or {})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid parameters: {exc}") from exc


def snapshot(
    session: Session, portfolio: Portfolio, action: str, params: _Params
) -> dict[str, Any]:
    """The state an action depends on, as plain values. Stored when a proposal is
    drafted and compared when it is accepted."""
    if isinstance(params, MergeParams):
        out = {}
        for side in ("keep", "drop"):
            theme = _theme(session, getattr(params, side))
            out[side] = {
                "id": str(theme.id),
                "status": theme.status,
                "merged_into": (theme.attrs or {}).get("merged_into"),
            }
        return out
    s = get_strategy(session, params.strategy)
    # The target is part of the snapshot: a payload that names another strategy than the
    # one it was drafted against no longer matches it.
    snap: dict[str, Any] = {"strategy": s.key, "status": s.status}
    if action == "flatten":
        held = ledger.positions_by_symbol(session, portfolio, s.id)
        snap["held"] = sorted(sym for sym, q in held.items() if q > 0)
        snap["queued_buys"] = len(controls._pending_buys(session, portfolio, s))
    if action == "set_target":
        base = controls._owner_row(session, portfolio, s, datetime.now(UTC))
        snap |= {
            "target_pct": controls._pct3(base.target_pct),
            "min_pct": controls._pct3(base.min_pct),
            "max_pct": controls._pct3(base.max_pct),
        }
    return snap


def _precheck(action: str, params: _Params, snap: dict[str, Any]) -> None:
    """Refuse a draft the control would refuse outright, so the agent hears it now."""
    status = snap.get("status")
    if action == "pause" and status not in controls.TRADING:
        raise HTTPException(
            status_code=409, detail=f"only a trading strategy can be paused; it is '{status}'"
        )
    if action == "resume" and status != "paused":
        raise HTTPException(
            status_code=409, detail=f"only a paused strategy can be resumed; it is '{status}'"
        )
    if action == "flatten" and not snap.get("held") and not snap.get("queued_buys"):
        raise HTTPException(status_code=409, detail="nothing to flatten: no position, no buy")
    if action == "set_target" and controls._same(snap.get("target_pct"), params.target_pct):
        raise HTTPException(status_code=409, detail="the target is already that")
    if action == "theme_merge" and snap["keep"]["id"] == snap["drop"]["id"]:
        raise HTTPException(status_code=422, detail="keep and drop are the same theme")


def _request(action: str, params: _Params, snap: dict[str, Any]) -> dict[str, Any]:
    _, method, path, _ = ACTIONS[action]
    values = params.model_dump()
    body: dict[str, Any] = {}
    if action == "set_target":
        body = {"target_pct": params.target_pct}
    if action == "theme_merge":  # the route takes ids; a T-ref was resolved for the draft
        body = {"keep": snap["keep"]["id"], "drop": snap["drop"]["id"]}
    return {"method": method, "path": path.format(**values), "body": body}


def canonical_summary(action: str, params: _Params) -> str:
    """The stored one-line summary: the action and its target by key or id, nothing
    else. It is derived from the payload, so `consistent` can tell a row whose payload
    was changed after it was drafted."""
    return ACTIONS[action][3].format(**params.model_dump())[:300]


def _admin(p: Principal) -> None:
    if not p.is_admin or p.viewing_as:
        raise HTTPException(status_code=403, detail="admin only")


# Direction controls (LRE/RLE/PDF/LRO/RLO, the isolates, LRM/RLM, ALM). A model-written theme
# title is placed inside our own sentence ("Merge theme “A” (T-…) into “B” (T-…)"); an
# override inside it would reverse our words on the line the owner reads before a merge that
# cannot be undone (lessons/0029). They carry no meaning in a title, so they are dropped.
_BIDI_CONTROLS = dict.fromkeys(
    [*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C]
)


def strip_bidi(text: str) -> str:
    return text.translate(_BIDI_CONTROLS)


def describe(
    session: Session, p: Principal, action: str, params: _Params
) -> tuple[str, list[ChatRef]]:
    """(summary to show, targets). What the owner reads is computed from the payload
    that would run, never taken from a stored sentence. A theme merge names both themes
    by their current titles (as this caller's plan may read them); the titles are
    model-written, so the targets are marked untrusted."""
    if isinstance(params, MergeParams):
        themes = {side: _theme(session, getattr(params, side)) for side in ("keep", "drop")}
        titles = call_views.theme_titles(
            session,
            [(t.id, t.title, t.last_analysed_at) for t in themes.values()],
            visible_before(p),
        )
        targets = []
        for side, theme in themes.items():
            title = " ".join(strip_bidi(str(titles.get(theme.id) or "")).split())[:100]
            targets.append(
                ChatRef(
                    kind="theme",
                    id=str(theme.id),
                    label=f"{side}: {title or theme_views.ref_of(theme.id)}",
                    untrusted=True,
                )
            )
        names = [
            f"\u201c{t.label.split(': ', 1)[1]}\u201d ({theme_views.ref_of(uuid.UUID(t.id))})"
            for t in targets
        ]
        return f"Merge theme {names[1]} into {names[0]}"[:300], targets
    s = get_strategy(session, params.strategy)
    return canonical_summary(action, params), [ChatRef(kind="strategy", id=s.key, label=s.name)]


def consistent(session: Session, row: Proposal) -> tuple[_Params, dict[str, Any]]:
    """(validated params, the request they mean) of a stored proposal, or 409 when the
    stored summary or request does not follow from the stored payload: the row was
    changed after it was drafted, and what it says is not what it would do."""
    payload = row.payload or {}
    action = str(payload.get("action") or "")
    params = validated(action, payload.get("params") or {})
    ids = {}
    if isinstance(params, MergeParams):
        ids = {
            side: {"id": str(_theme(session, getattr(params, side)).id)}
            for side in ("keep", "drop")
        }
    request = _request(action, params, ids)
    if row.summary != canonical_summary(action, params) or payload.get("request") != request:
        raise HTTPException(
            status_code=409,
            detail="inconsistent proposal: its stored summary or request does not match its "
            "payload. It cannot be accepted; reject it and ask for a fresh one.",
        )
    return params, request


def draft(
    session: Session,
    p: Principal,
    action: str,
    params: dict[str, Any],
    reason: str,
    evidence: list[dict[str, Any]],
    *,
    created_by_kind: str,
    created_by_id: str | None,
) -> tuple[Proposal, bool]:
    """Write a `proposed` row and one `proposal.drafted` audit entry. Returns (row,
    created): an identical open proposal is returned instead of a second one
    (lessons/0022). Admin only; the caller has checked that."""
    _admin(p)
    checked = validated(action, params)
    portfolio = portfolio_for(session, p)
    snap = snapshot(session, portfolio, action, checked)
    _precheck(action, checked, snap)
    request = _request(action, checked, snap)
    payload = {"action": action, "params": checked.model_dump(), "request": request}
    twin = (
        session.execute(
            select(Proposal)
            .where(
                Proposal.kind == "action",
                Proposal.status == "proposed",
                Proposal.created_at > datetime.now(UTC) - TTL,
                Proposal.payload["action"].astext == action,
                Proposal.payload["params"] == checked.model_dump(),
            )
            .order_by(Proposal.created_at.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    if twin is not None:
        return twin, False
    row = Proposal(
        kind="action",
        payload=payload,
        summary=canonical_summary(action, checked),
        reason=" ".join((reason or "").split())[:2000],
        evidence=[
            {"kind": str(e.get("kind"))[:40], "id": str(e.get("id"))[:100]}
            | ({"label": str(e["label"])[:120]} if e.get("label") else {})
            for e in (evidence or [])[:MAX_EVIDENCE]
            if e.get("kind") and e.get("id")
        ],
        status="proposed",
        created_by_kind=created_by_kind,
        created_by_id=created_by_id,
        created_for=uuid.UUID(p.user.id),
        expected=snap,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        "agent",
        DRAFTED,
        actor_id=created_by_kind,
        object_type="proposal",
        object_id=str(row.id),
        after={"action": action, "params": checked.model_dump(), "summary": row.summary},
        context={"created_by_id": created_by_id, "for_user": p.user.id},
    )
    session.flush()
    return row, True


# ------------------------------------------------------------- review kinds (P5 M5)
REVIEW_KINDS = ("param", "allocation")


class ParamParams(_Params):
    strategy: str = Field(min_length=1, max_length=100)
    key: str = Field(min_length=1, max_length=100)
    value: float


def param_params(row: Proposal) -> ParamParams:
    payload = row.payload or {}
    if payload.get("action") != "set_param":
        raise HTTPException(status_code=422, detail="a param proposal must name set_param")
    try:
        return ParamParams.model_validate(payload.get("params") or {})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid parameters: {exc}") from exc


def param_snapshot(session: Session, params: ParamParams) -> dict[str, Any]:
    """The state a parameter proposal depends on: the strategy, its status and the value
    of the key in force (the row's value, else the class default)."""
    from sova.execution.registry import available
    from sova.intelligence import review_policy

    s = get_strategy(session, params.strategy)
    cls = available().get(s.key)
    defaults = dict(getattr(cls, "default_config", {}) or {}) if cls else {}
    return {
        "strategy": s.key,
        "status": s.status,
        "key": params.key,
        "value": review_policy.current_value(dict(s.config or {}), defaults, params.key),
    }


def param_consistent(row: Proposal) -> ParamParams:
    """409 when the stored summary or request does not follow from the payload."""
    from sova.intelligence.review import _param_request, param_summary

    params = param_params(row)
    value = (row.payload or {}).get("params", {}).get("value")
    if row.summary != param_summary(params.strategy, params.key, value) or (row.payload or {}).get(
        "request"
    ) != _param_request(params.strategy, params.key, value):
        raise HTTPException(
            status_code=409,
            detail="inconsistent proposal: its stored summary or request does not match its "
            "payload. It cannot be accepted; reject it and ask for a fresh one.",
        )
    return params


def _review_detail(row: Proposal) -> ReviewProposalDetail | None:
    review = (row.payload or {}).get("review")
    if row.kind not in REVIEW_KINDS or not isinstance(review, dict):
        return None
    try:
        return ReviewProposalDetail.model_validate(review)
    except ValueError:
        return None


# --------------------------------------------------------------------------- reads
def _expired(row: Proposal, now: datetime) -> bool:
    return row.status == "proposed" and row.created_at < now - TTL


def _out(
    session: Session,
    p: Principal,
    row: Proposal,
    portfolio: Portfolio | None,
    sessions: dict[str, str],
    now: datetime,
) -> ProposalOut:
    payload = row.payload or {}
    action = str(payload.get("action") or "")
    status = "expired" if _expired(row, now) else row.status
    stale, detail = None, ""
    summary, request, targets = row.summary, payload.get("request") or {}, []
    try:
        # Shown is what WOULD run: the request and the summary built from the payload,
        # whatever the row says. A row that disagrees with itself is then marked stale.
        current = None
        if row.kind == "param":
            params = param_params(row)
            request, summary, targets = _param_shown(session, row, params)
            param_consistent(row)
            if status == "proposed":
                current = param_snapshot(session, params)
        else:
            params = validated(action, payload.get("params") or {})
            request, summary, targets = _action_shown(session, p, action, params)
            consistent(session, row)
            if status == "proposed" and portfolio is not None:
                current = snapshot(session, portfolio, action, params)
        if current is not None:
            stale = current != (row.expected or {})
            if stale:
                detail = _moved(row.expected or {}, current)
    except HTTPException as exc:
        if status == "proposed":
            stale, detail = True, str(exc.detail)
    return ProposalOut(
        id=str(row.id),
        kind=row.kind,
        action=action,
        summary=summary,
        targets=targets,
        reason=row.reason,
        # A chat draft's refs may carry headline labels; the weekly review's are built from
        # our own fields (symbols, keys, figures): not marked as fetched text.
        evidence=[
            ChatRef(**e, untrusted=row.created_by_kind != "agent_run") for e in row.evidence or []
        ],
        status=status,
        request=request,
        expected=row.expected or {},
        stale=stale,
        stale_detail=detail,
        created_at=row.created_at,
        created_by_kind=row.created_by_kind,
        created_by_id=row.created_by_id,
        chat_session_id=sessions.get(row.created_by_id or ""),
        decided_at=row.decided_at,
        decided_by=str(row.decided_by) if row.decided_by else None,
        decision_reason=row.decision_reason,
        audit_id=row.audit_id,
        review=_review_detail(row),
    )


def _action_shown(
    session: Session, p: Principal, action: str, params: _Params
) -> tuple[dict[str, Any], str, list[ChatRef]]:
    """(request, summary, targets) of an action or allocation proposal's payload."""
    ids = {}
    if isinstance(params, MergeParams):
        ids = {
            side: {"id": str(_theme(session, getattr(params, side)).id)}
            for side in ("keep", "drop")
        }
    request = _request(action, params, ids)
    summary, targets = describe(session, p, action, params)
    return request, summary, targets


def _param_shown(
    session: Session, row: Proposal, params: ParamParams
) -> tuple[dict[str, Any], str, list[ChatRef]]:
    """The same for a review's parameter proposal."""
    from sova.intelligence.review import _param_request, param_summary

    value = (row.payload or {}).get("params", {}).get("value")
    s = get_strategy(session, params.strategy)
    return (
        _param_request(params.strategy, params.key, value),
        param_summary(params.strategy, params.key, value),
        [ChatRef(kind="strategy", id=s.key, label=s.name)],
    )


def _moved(expected: dict[str, Any], current: dict[str, Any]) -> str:
    changed = [
        f"{key}: {expected.get(key)!r} -> {current.get(key)!r}"
        for key in sorted(set(expected) | set(current))
        if expected.get(key) != current.get(key)
    ]
    return "the state it was drafted against has changed (" + "; ".join(changed)[:400] + ")"


def _chat_sessions(session: Session, rows: list[Proposal]) -> dict[str, str]:
    ids = []
    for row in rows:
        if row.created_by_kind == "chat_message" and row.created_by_id:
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


def list_proposals(
    session: Session,
    p: Principal,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 100,
    now: datetime | None = None,
) -> ProposalsOut:
    now = now or datetime.now(UTC)
    stmt = select(Proposal).order_by(Proposal.created_at.desc()).limit(max(1, min(limit, 200)))
    if kind:
        stmt = stmt.where(Proposal.kind == kind)
    if status == "expired":
        stmt = stmt.where(Proposal.status == "proposed", Proposal.created_at < now - TTL)
    elif status == "proposed":
        stmt = stmt.where(Proposal.status == "proposed", Proposal.created_at >= now - TTL)
    elif status:
        stmt = stmt.where(Proposal.status == status)
    rows = list(session.execute(stmt).scalars())
    portfolio = portfolio_for(session, p) if p.portfolio_ids else None
    sessions = _chat_sessions(session, rows)
    open_count = session.execute(
        select(func.count())
        .select_from(Proposal)
        .where(Proposal.status == "proposed", Proposal.created_at >= now - TTL)
    ).scalar_one()
    return ProposalsOut(
        items=[_out(session, p, row, portfolio, sessions, now) for row in rows],
        open=int(open_count),
    )


# ------------------------------------------------------------------------ decisions
def _locked(session: Session, raw_id: str) -> Proposal:
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="proposal id must be a UUID") from exc
    row = session.execute(
        select(Proposal).where(Proposal.id == ident).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such proposal")
    return row


def _open(row: Proposal, now: datetime) -> None:
    if row.status != "proposed":
        raise HTTPException(status_code=409, detail=f"this proposal was already {row.status}")
    if _expired(row, now):
        raise HTTPException(
            status_code=409,
            detail=f"this proposal expired ({TTL.days} days old); ask for a fresh one",
        )


def accept(
    session: Session,
    p: Principal,
    raw_id: str,
    body: ReasonBody | ProposalAccept,
    now: datetime | None = None,
) -> MutationResult:
    """Run the proposed action as the admin, through the control's own function, once.
    Call inside `controls.idempotent`, behind `AdminWrite`."""
    _admin(p)
    now = now or datetime.now(UTC)
    row = _locked(session, raw_id)
    _open(row, now)
    action = str((row.payload or {}).get("action") or "")
    if row.kind == "param":
        return _accept_param(session, p, row, body, now)
    allowed = (row.kind == "action" and action in ACTIONS) or (
        row.kind == "allocation" and action == "set_target"
    )
    if not allowed:
        raise HTTPException(
            status_code=422, detail="this kind of proposal cannot be accepted from here"
        )
    # What runs is what the payload says, and only if the row still says the same thing.
    params, _ = consistent(session, row)
    portfolio = portfolio_for(session, p)
    current = snapshot(session, portfolio, action, params)
    if current != (row.expected or {}):
        raise HTTPException(
            status_code=409,
            detail="stale proposal: " + _moved(row.expected or {}, current) + ". Reject it "
            "and ask again.",
        )
    reason = f"{body.reason} (proposal {str(row.id)[:8]})"[:500]
    if action == "pause":
        result = controls.pause(session, p, params.strategy, ReasonBody(reason=reason), portfolio)
    elif action == "resume":
        result = controls.resume(session, p, params.strategy, ReasonBody(reason=reason))
    elif action == "flatten":
        result = controls.flatten(session, p, portfolio, params.strategy, ReasonBody(reason=reason))
    elif action == "set_target":
        result = controls.set_target(
            session,
            p,
            portfolio,
            params.strategy,
            TargetBody(target_pct=params.target_pct, reason=reason),
        )
    else:
        result = theme_views.merge(
            session,
            p,
            ThemeMergeBody(keep=current["keep"]["id"], drop=current["drop"]["id"], reason=reason),
            now,
        )
    row.status = "accepted"
    row.decided_by = uuid.UUID(p.actor.id)
    row.decided_at = now
    row.decision_reason = body.reason
    row.audit_id = result.audit_id
    entry = audit.record(
        session,
        "user",
        ACCEPTED,
        actor_id=p.actor.id,
        object_type="proposal",
        object_id=str(row.id),
        before={"status": "proposed"},
        after={"status": "accepted", "action": action, "action_audit_id": result.audit_id},
        context={"via": "api", "reason": body.reason},
    )
    session.flush()
    return MutationResult(
        audit_id=result.audit_id,
        detail=f"proposal accepted: {result.detail}",
        before=result.before,
        after={**(result.after or {}), "proposal_id": str(row.id), "proposal_audit_id": entry.id},
    )


def _accept_param(
    session: Session,
    p: Principal,
    row: Proposal,
    body: ReasonBody | ProposalAccept,
    now: datetime,
) -> MutationResult:
    """A review's parameter change, through `controls.set_strategy_param` with the value
    the owner's screen showed (`body.expected.value`) and the value it was drafted against
    both required to be the one in force."""
    params = param_consistent(row)
    shown = getattr(body, "expected", None)
    if shown is None:
        raise HTTPException(
            status_code=422,
            detail="send the value in force this screen showed (`expected.value`)",
        )
    current = param_snapshot(session, params)
    if current != (row.expected or {}):
        raise HTTPException(
            status_code=409,
            detail="stale proposal: " + _moved(row.expected or {}, current) + ". Reject it "
            "and ask again.",
        )
    reason = f"{body.reason} (proposal {str(row.id)[:8]})"[:500]
    result = controls.set_strategy_param(
        session,
        p,
        params.strategy,
        params.key,
        (row.payload or {}).get("params", {}).get("value"),
        shown.value,
        reason,
        proposal_id=str(row.id),
        via_review=True,
    )
    row.status = "accepted"
    row.decided_by = uuid.UUID(p.actor.id)
    row.decided_at = now
    row.decision_reason = body.reason
    row.audit_id = result.audit_id
    entry = audit.record(
        session,
        "user",
        ACCEPTED,
        actor_id=p.actor.id,
        object_type="proposal",
        object_id=str(row.id),
        before={"status": "proposed"},
        after={"status": "accepted", "action": "set_param", "action_audit_id": result.audit_id},
        context={"via": "api", "reason": body.reason},
    )
    session.flush()
    return MutationResult(
        audit_id=result.audit_id,
        detail=f"proposal accepted: {result.detail}",
        before=result.before,
        after={**(result.after or {}), "proposal_id": str(row.id), "proposal_audit_id": entry.id},
    )


def reject(
    session: Session, p: Principal, raw_id: str, body: ReasonBody, now: datetime | None = None
) -> MutationResult:
    _admin(p)
    now = now or datetime.now(UTC)
    row = _locked(session, raw_id)
    if row.status != "proposed":
        raise HTTPException(status_code=409, detail=f"this proposal was already {row.status}")
    row.status = "rejected"
    row.decided_by = uuid.UUID(p.actor.id)
    row.decided_at = now
    row.decision_reason = body.reason
    entry = audit.record(
        session,
        "user",
        REJECTED,
        actor_id=p.actor.id,
        object_type="proposal",
        object_id=str(row.id),
        before={"status": "proposed"},
        after={"status": "rejected"},
        context={"via": "api", "reason": body.reason},
    )
    session.flush()
    return MutationResult(
        audit_id=entry.id,
        detail="proposal rejected; nothing was changed",
        after={"proposal_id": str(row.id)},
    )
