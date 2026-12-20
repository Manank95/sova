"""Proposals and owner research launches: the rules a review of P5 M3 found missing.

- A proposal the control would refuse is not drafted, and one already stored that the
  control would refuse now reads stale with the control's reason.
- A twin is the same action drafted against the same state, and nothing else.
- What a proposal says is what it writes: the target at the stored precision, a theme id
  in one spelling, a parameter proposal whose evidence names the change it applies.
- Owner launches are serialised, and a launch on an event triage already queued raises
  that queue entry instead of being refused.

Everything runs on the rolled-back `db_session` against rows the test makes for itself.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text

from sova import cli
from sova.api.v1 import access, controls, proposals, research
from sova.api.v1.schemas import BoundsBody, BoundsValues, ReasonBody, TargetBody
from sova.config import get_settings
from sova.intelligence import review
from sova.intelligence.agents import ensure_agent, publish
from sova.models import AgentMessage, AuditLog, Proposal
from sova.tools import base, registry
from sova.tools.base import Origin, ToolError
from tests.conftest import ENGINE, own_rows_only, requires_db
from tests.test_api_v1_m1 import SATURDAY, _book, _family, _owner_of
from tests.test_tools_registry import _event

pytestmark = requires_db
SETTINGS = get_settings()
WHY = "the owner asked for this in a test"


def _propose(session, owner, **arguments):
    done = base.run(
        registry.TOOLS["propose_action"],
        session,
        owner,
        {"reason": WHY, **arguments},
        Origin("mcp"),
    )
    return session.get(Proposal, uuid.UUID(done.data["proposal_id"])), done


def _refused(session, owner, **arguments) -> ToolError:
    before = session.execute(select(func.count()).select_from(Proposal)).scalar_one()
    with pytest.raises(ToolError) as refused:
        _propose(session, owner, **arguments)
    after = session.execute(select(func.count()).select_from(Proposal)).scalar_one()
    assert after == before  # nothing was put in Review
    return refused.value


def _listed(session, owner, row):
    found = proposals.list_proposals(session, owner).items
    return next(p for p in found if p.id == str(row.id))


# ------------------------------------------------- what the control would refuse
def test_a_target_outside_the_bounds_or_past_the_budget_is_not_drafted(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    cli._ensure_base_allocation(db_session, s.portfolio, s.row, 10)  # bounds 0..20
    db_session.flush()

    outside = _refused(db_session, owner, action="set_target", strategy=key, target_pct=95)
    assert outside.code == "422" and "outside the stored bounds 0.000..20.000%" in str(outside)

    # Inside the bounds but past what is outside the reserve (80 % of this book).
    controls.set_bounds(
        db_session,
        owner,
        s.portfolio,
        key,
        BoundsBody(
            min_pct=0,
            max_pct=100,
            expected=BoundsValues(
                min_pct=0, max_pct=20, loss_limit_pct=None, profit_limit_pct=None
            ),
            confirm=key,
            reason="wide bounds for the test",
        ),
    )
    over = _refused(db_session, owner, action="set_target", strategy=key, target_pct=90)
    assert over.code == "422" and "outside the reserve" in str(over)
    # The control says the same thing in the same words.
    with pytest.raises(HTTPException) as control:
        controls.set_target(
            db_session, owner, s.portfolio, key, TargetBody(target_pct=90, reason="all in")
        )
    assert control.value.detail == str(over)

    row, done = _propose(db_session, owner, action="set_target", strategy=key, target_pct=15)
    assert done.effect["created"] and _listed(db_session, owner, row).stale is False


def test_a_resume_the_control_would_refuse_is_not_drafted(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    s.row.status = "paused"  # paused some other way: no audited pause from 'paper'
    db_session.flush()
    refused = _refused(db_session, owner, action="resume", strategy=s.row.key)
    assert refused.code == "409" and "no audited pause from 'paper'" in str(refused)

    s.row.status = "paper"
    db_session.flush()
    controls.pause(db_session, owner, s.row.key, ReasonBody(reason="pause it properly"))
    row, done = _propose(db_session, owner, action="resume", strategy=s.row.key)
    assert done.effect["created"] and _listed(db_session, owner, row).stale is False


def test_a_flatten_with_every_close_queued_is_not_drafted_and_a_stored_one_reads_stale(
    db_session,
):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    stored, _ = _propose(db_session, owner, action="flatten", strategy=key)
    assert _listed(db_session, owner, stored).stale is False

    done = controls.flatten(
        db_session, owner, s.portfolio, key, ReasonBody(reason="by hand"), now=SATURDAY
    )
    assert done.after["queued"] == 1  # Saturday: the close waits for the next open

    # Same state as drafted (the position is still held), but the control would refuse.
    view = _listed(db_session, owner, stored)
    assert view.stale is True and "already flattening" in view.stale_detail
    with pytest.raises(HTTPException) as accept:
        proposals.accept(db_session, owner, str(stored.id), ReasonBody(reason="accept it"))
    assert accept.value.status_code == 409 and accept.value.detail == view.stale_detail

    proposals.reject(db_session, owner, str(stored.id), ReasonBody(reason="no longer needed"))
    again = _refused(db_session, owner, action="flatten", strategy=key)
    assert again.code == "409" and "already flattening" in str(again)


def test_a_merge_that_would_drop_call_linked_money_is_not_drafted(db_session):
    from tests.test_api_v1_m2 import _book_principal, _linked_position, _nonce, _theme

    now = datetime.now(UTC)
    tag = _nonce()
    holds = _theme(db_session, f"Holds money {tag}", created=now - timedelta(days=2))
    empty = _theme(db_session, f"Holds nothing {tag}", created=now - timedelta(days=2))
    s = _linked_position(db_session, holds, now)
    owner = _book_principal(db_session, s.portfolio)

    refused = _refused(
        db_session, owner, action="theme_merge", keep=str(empty.id), drop=str(holds.id)
    )
    assert refused.code == "409" and "count toward no theme's exposure cap" in str(refused)
    row, done = _propose(
        db_session, owner, action="theme_merge", keep=str(holds.id), drop=str(empty.id)
    )
    assert done.effect["created"] and _listed(db_session, owner, row).stale is False


# ------------------------------------------------------------------------- twins
def test_a_twin_is_the_same_action_against_the_same_state(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    cli._ensure_base_allocation(db_session, s.portfolio, s.row, 10)
    db_session.flush()
    want = {"action": "set_target", "strategy": key, "target_pct": 9}

    first, done = _propose(db_session, owner, **want)
    same, again = _propose(db_session, owner, **want)
    assert done.effect["created"] and not again.effect["created"] and same.id == first.id

    controls.set_target(
        db_session, owner, s.portfolio, key, TargetBody(target_pct=8, reason="changed by hand")
    )
    fresh, third = _propose(db_session, owner, **want)
    assert third.effect["created"] and fresh.id != first.id
    assert fresh.expected["target_pct"] == "8.000" and first.expected["target_pct"] == "10.000"
    assert _listed(db_session, owner, first).stale is True  # the old one says so
    assert _listed(db_session, owner, fresh).stale is False
    accepted = proposals.accept(db_session, owner, str(fresh.id), ReasonBody(reason="accept it"))
    assert accepted.detail.endswith("target 8.000% -> 9.000%")


# ----------------------------------------------------- it says what it will write
def test_a_target_is_proposed_at_the_precision_it_is_stored_in(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    cli._ensure_base_allocation(db_session, s.portfolio, s.row, 10)
    db_session.flush()
    row, done = _propose(
        db_session, owner, action="set_target", strategy=s.row.key, target_pct=7.123456789
    )
    assert row.payload["params"]["target_pct"] == 7.123
    assert row.payload["request"]["body"] == {"target_pct": 7.123}
    assert done.data["summary"] == f"Set the allocation target of {s.row.key} to 7.123%"
    accepted = proposals.accept(db_session, owner, str(row.id), ReasonBody(reason="accept it"))
    assert accepted.after["target_pct"] == "7.123"


def test_a_theme_id_has_one_spelling_and_anything_else_is_refused(db_session):
    from tests.test_api_v1_m2 import _nonce, _theme

    owner = access.resolve(db_session, None)
    keep = _theme(db_session, f"Keep {_nonce()}")
    drop = _theme(db_session, f"Drop {_nonce()}")
    first, _ = _propose(
        db_session, owner, action="theme_merge", keep=str(keep.id), drop=str(drop.id)
    )
    second, done = _propose(
        db_session,
        owner,
        action="theme_merge",
        keep=str(keep.id).upper(),
        drop="{" + str(drop.id) + "}",
    )
    assert second.id == first.id and not done.effect["created"]
    assert first.payload["params"] == {"keep": str(keep.id), "drop": str(drop.id)}
    assert first.summary == f"Merge theme {drop.id} into {keep.id}"
    bad = _refused(db_session, owner, action="theme_merge", keep="T-1234abcd", drop=str(drop.id))
    assert bad.code == "422" and "must be a UUID" in str(bad)


def test_a_field_of_another_action_is_refused_not_ignored(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    for arguments, word in (
        ({"action": "pause", "strategy": key, "target_pct": 0}, "pause does not take target_pct"),
        ({"action": "flatten", "strategy": key, "keep": str(uuid.uuid4())}, "does not take keep"),
        ({"action": "theme_merge", "strategy": key, "keep": "a", "drop": "b"}, "does not take"),
        ({"action": "theme_merge", "keep": str(uuid.uuid4())}, "theme_merge needs drop"),
        ({"action": "set_target", "strategy": key}, "set_target needs target_pct"),
        ({"action": "pause"}, "pause needs strategy"),
    ):
        refused = _refused(db_session, owner, **arguments)
        assert refused.code == "422" and word in str(refused), arguments
    assert s.row.status == "paper"


def _param_row(session, owner, strategy: str, review_fields=None) -> Proposal:
    value = 30
    detail = {"strategy": strategy, "key": "lookback_days", "current": 20, "proposed": value}
    row = Proposal(
        kind="param",
        payload={
            "action": "set_param",
            "params": {"strategy": strategy, "key": "lookback_days", "value": value},
            "request": review._param_request(strategy, "lookback_days", value),
            "review": {**detail, **(review_fields or {})},
        },
        summary=review.param_summary(strategy, "lookback_days", value),
        reason="drafted by a test",
        evidence=[],
        status="proposed",
        created_by_kind="agent_run",
        created_by_id=str(uuid.uuid4()),
        created_for=uuid.UUID(owner.user.id),
        expected={"strategy": strategy, "status": "paper", "key": "lookback_days", "value": 20},
    )
    session.add(row)
    session.flush()
    return row


@pytest.mark.parametrize(
    "edited", [{"proposed": 45}, {"key": "skip_days"}, {"strategy": "another_strategy"}]
)
def test_a_parameter_proposal_whose_evidence_names_another_change_is_refused(db_session, edited):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    good = _param_row(db_session, owner, s.row.key)
    assert proposals.param_consistent(good).value == 30  # the evidence and the payload agree

    row = _param_row(db_session, owner, s.row.key, edited)
    view = _listed(db_session, owner, row)
    assert view.stale is True and view.stale_detail.startswith("inconsistent proposal")
    from sova.api.v1.schemas import ParamExpected, ProposalAccept

    body = ProposalAccept(reason="apply it", expected=ParamExpected(value=20))
    with pytest.raises(HTTPException) as refused:
        proposals.accept(db_session, owner, str(row.id), body)
    assert refused.value.status_code == 409
    assert "describes another strategy, key or value" in refused.value.detail
    assert "lookback_days" not in (s.row.config or {})  # nothing was written


def test_a_decided_proposal_is_listed_without_being_checked_again(db_session, monkeypatch):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    row, _ = _propose(db_session, owner, action="pause", strategy=s.row.key)
    proposals.reject(db_session, owner, str(row.id), ReasonBody(reason="not now"))
    for name in ("consistent", "snapshot", "_control_check"):
        monkeypatch.setattr(
            proposals, name, lambda *a, **k: pytest.fail("a decided row was checked again")
        )
    view = _listed(db_session, owner, row)
    assert view.status == "rejected" and view.stale is None
    assert view.summary == f"Pause {s.row.key}"


# ---------------------------------------------------------------- owner launches
def test_a_launch_holds_one_lock_until_its_transaction_ends(db_session):
    """What a test on one rolled-back connection can show: after `queue_swarm`, the
    launch lock is held by this transaction, so a second session cannot take it (a second
    launch waits there, then reads the first one's audit row once it commits). The wait
    itself is not exercised: that needs two committing writers on the live database."""
    own_rows_only(db_session, AgentMessage)
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    try_lock = text("SELECT pg_try_advisory_xact_lock(hashtext(:key))")
    with ENGINE.connect() as other, other.begin():
        assert other.execute(try_lock, {"key": research.LAUNCH_LOCK}).scalar() is True
    event = _event(db_session, f"Lock me {uuid.uuid4().hex[:6]}")
    used = research.launches_today(db_session)
    research.queue_swarm(db_session, owner, SETTINGS, str(event.id), "the first one")
    with ENGINE.connect() as other, other.begin():
        assert other.execute(try_lock, {"key": research.LAUNCH_LOCK}).scalar() is False
        # ... and until the first commits, the second session still counts the old total:
        # the reason the count has to be read under the lock.
        assert research.launches_today(db_session) == used + 1
        seen = other.execute(
            text("SELECT count(*) FROM audit_log WHERE action = :a AND object_id = :o"),
            {"a": research.QUEUED_ACTION, "o": str(event.id)},
        ).scalar()
        assert seen == 0
    # A refused launch took the lock too (it is the first statement), and wrote nothing.
    with pytest.raises(HTTPException):
        research.queue_swarm(db_session, owner, SETTINGS, str(uuid.uuid4()), "no such event")
    assert research.launches_today(db_session) == used + 1


def test_a_launch_on_an_event_triage_queued_raises_that_message_in_place(db_session):
    own_rows_only(db_session, AgentMessage)
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    event = _event(db_session, f"Triage queued me {uuid.uuid4().hex[:6]}", importance=0.5)
    triage = ensure_agent(db_session, "triage", "Triage", "orchestrator")
    queued_at = datetime.now(UTC) - timedelta(hours=20)
    message = publish(
        db_session,
        triage,
        research.TOPIC,
        {"event_id": str(event.id), "importance": 0.5, "priority": 0.2, "horizon": "days"},
    )
    message.created_at = queued_at  # old enough to expire soon
    db_session.flush()
    used = research.launches_today(db_session)

    # The cap comes first: a launch over it leaves triage's message as it was.
    full = SETTINGS.model_copy(update={"research_owner_daily_cap": used})
    with pytest.raises(HTTPException) as capped:
        research.queue_swarm(db_session, owner, full, str(event.id), "one too many")
    assert capped.value.status_code == 429 and message.body["priority"] == 0.2

    done = research.queue_swarm(
        db_session, owner, SETTINGS, str(event.id), "now, please", via="chat"
    )
    assert done.detail == str(message.id)  # the same queue entry, not a second one
    waiting = db_session.execute(
        select(AgentMessage).where(AgentMessage.body["event_id"].astext == str(event.id))
    ).scalars()
    assert [m.id for m in waiting] == [message.id]
    body = message.body
    assert body["owner_requested"] is True and body["priority"] >= research.OWNER_PRIORITY
    assert body["requested_by"] == owner.actor.id and body["requested_via"] == "chat"
    assert body["reason"] == "now, please" and body["horizon"] == "days"  # triage's keys kept
    assert message.created_at > queued_at  # its age restarts: it will not expire as old news
    entry = db_session.get(AuditLog, done.audit_id)
    assert entry.action == research.QUEUED_ACTION and entry.object_id == str(message.id)
    assert entry.before == {"priority": 0.2} and entry.after["raised_in_place"] is True
    assert research.launches_today(db_session) == used + 1  # it counts against the cap

    status = research.run_status(db_session, owner, SETTINGS, done.detail)
    assert status.state == "queued" and status.requested_via == "chat"
    with pytest.raises(HTTPException) as twice:  # now it is the owner's: no second raise
        research.queue_swarm(db_session, owner, SETTINGS, str(event.id), "again")
    assert twice.value.status_code == 409 and str(message.id) in twice.value.detail

    family = _family(db_session, s.portfolio, ("news",))
    with pytest.raises(HTTPException) as hidden:
        research.run_status(db_session, family, SETTINGS, done.detail)
    assert hidden.value.status_code == 403
