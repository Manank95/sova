"""Skills, skill versions and the weekly review in Review (P5 M5; plan §5 "Review", §6.5).

Reads: every skill with its version in force and what waits (`list_skills`), one skill's
versions with the scored calls that record each (`versions`), one version with its text,
a unified diff against the version in force computed here, its evaluation and, once
activated, its trial against the version it replaced (`detail`), the inbox counts
(`inbox`) and the weekly review's runs (`review_runs`).

Owner actions (admin, `AdminWrite`, an `Idempotency-Key`, a reason, one audit row each,
refused while previewing):

- `activate`: a staged version goes into force and the previous one is retired; a retired
  one is the rollback, through the same call. The screen sends the id of the version in
  force it showed (`expected_active_id`; a mismatch is 409, lessons/0028). A version the
  reviewer drafted was never measured before activation (`evaluation.evaluated` false),
  so activating it needs `unevaluated_ack`; its text must still pass
  `review_policy.check_content` at that moment (outside the reviewer region it must be the
  seed file's text, byte for byte).
- `reject`: a staged version is marked `rejected`, kept, and never loaded.

Neither is a tool, a chat action or an MCP call (tests/test_tools_registry.py). The text
of a reviewer draft is model-written: `model_written` says so on every payload, and the
screen renders it as untrusted text.
"""

from __future__ import annotations

import difflib
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal
from sova.api.v1.schemas import (
    ChatRef,
    DiffLine,
    DiffSegment,
    FactBlock,
    MutationResult,
    ReasonBody,
    ReviewInbox,
    ReviewModelText,
    ReviewRefusal,
    ReviewRunOut,
    ReviewRunsOut,
    SkillActivateBody,
    SkillEvaluation,
    SkillRow,
    SkillsOut,
    SkillVersionDetail,
    SkillVersionRef,
    SkillVersionRow,
    SkillVersionsOut,
    TrialFigures,
)
from sova.config import Settings
from sova.intelligence import review as reviewer
from sova.intelligence import review_policy as policy
from sova.models import Agent, Prediction, Proposal, Skill, SkillVersion
from sova.services import audit

MAX_DIFF_LINES = 2000


def _admin(p: Principal) -> None:
    if not p.is_admin or p.viewing_as:
        raise HTTPException(status_code=403, detail="admin only")


def origin_of(v: SkillVersion) -> str:
    return str((v.evaluation or {}).get("origin") or ("seed pack" if v.params else "?"))


def model_written(v: SkillVersion) -> bool:
    return (v.evaluation or {}).get("origin") == reviewer.ORIGIN


def ref(v: SkillVersion, skill_key: str) -> SkillVersionRef:
    return SkillVersionRef(
        id=str(v.id),
        skill=skill_key,
        version=v.version,
        status=v.status,  # type: ignore[arg-type]
        origin=origin_of(v),
        created_at=v.created_at,
        promoted_at=v.promoted_at,
        promoted_by=v.promoted_by,
    )


def _agent_id(session: Session, key: str | None) -> uuid.UUID | None:
    if not key:
        return None
    return session.execute(select(Agent.id).where(Agent.key == key)).scalar_one_or_none()


def call_stats(session: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """skill_version_id -> {scored, brier, hit_rate, open} over live calls."""
    if not ids:
        return {}
    out: dict[uuid.UUID, dict[str, Any]] = {
        i: {"scored": 0, "brier": None, "hit_rate": None, "open": 0} for i in ids
    }
    sums: dict[uuid.UUID, list[float]] = {i: [0.0, 0.0] for i in ids}
    for sv, status, brier, outcome in session.execute(
        select(
            Prediction.skill_version_id, Prediction.status, Prediction.brier, Prediction.outcome
        ).where(Prediction.skill_version_id.in_(ids), Prediction.mode == "live")
    ):
        row = out[sv]
        if status == "open":
            row["open"] += 1
        elif status == "scored" and brier is not None:
            row["scored"] += 1
            sums[sv][0] += float(brier)
            sums[sv][1] += 1.0 if (outcome or {}).get("hit") else 0.0
    for i, row in out.items():
        if row["scored"]:
            row["brier"] = round(sums[i][0] / row["scored"], 4)
            row["hit_rate"] = round(sums[i][1] / row["scored"], 4)
    return out


def _scored(
    session: Session,
    version_id: uuid.UUID,
    *,
    since: datetime | None = None,
    before: datetime | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """{n, brier, hit_rate, steered, open} of the live calls made under a version,
    registered from `since` and/or before `before`; `limit` keeps the latest that many
    scored ones."""
    from sova.intelligence.scorer import is_steered

    cond = [Prediction.skill_version_id == version_id, Prediction.mode == "live"]
    if since is not None:
        cond.append(Prediction.registered_at >= since)
    if before is not None:
        cond.append(Prediction.registered_at < before)
    stmt = (
        select(
            Prediction.brier,
            Prediction.outcome,
            Prediction.attrs,
            Prediction.instrument_id,
            Prediction.horizon_end,
        )
        .where(*cond, Prediction.status == "scored", Prediction.brier.is_not(None))
        .order_by(Prediction.registered_at.desc())
    )
    if limit:
        stmt = stmt.limit(limit)
    rows = session.execute(stmt).all()
    waiting = session.execute(
        select(func.count()).select_from(Prediction).where(*cond, Prediction.status == "open")
    ).scalar_one()
    n = len(rows)
    return {
        "n": n,
        "brier": round(sum(float(r[0]) for r in rows) / n, 4) if n else None,
        "hit_rate": round(sum(1 for r in rows if (r[1] or {}).get("hit")) / n, 4) if n else None,
        "steered": sum(1 for r in rows if is_steered(r[2])),
        "open": int(waiting or 0),
        "briers": [float(r[0]) for r in rows],
        "keys": [(r[3], r[4]) for r in rows],
    }


MIN_SIDE = 10  # scored calls on each side before the trial line names a winner
_T95 = (6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812)


def t95(df: float) -> float:
    """The 0.95 quantile of Student's t (a two-sided 90 % interval): the table up to 10
    degrees of freedom, then the Cornish-Fisher expansion around the normal 1.645 (within
    0.001 of the table from 10 on). Few calls give a wide interval, as they should."""
    if df <= 1:
        return _T95[0]
    if df < 10:
        lo = int(df)
        return _T95[lo - 1] + (_T95[lo] - _T95[lo - 1]) * (df - lo)
    z = 1.6449
    return (
        z
        + (z**3 + z) / (4 * df)
        + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)
        + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * df**3)
    )


def difference(mine: dict[str, Any], theirs: dict[str, Any]) -> dict[str, Any]:
    """New-version Brier minus the previous version's, with a 90 % interval. Calls on the
    same instrument and horizon end pair (`forecast_eval.paired_summary`, as the M2
    scoreboard does) when at least MIN_PAIRS do; otherwise the two sets are from different
    periods and the interval is the mean difference +/- t standard errors of two means
    (Welch: Student's t at the Welch-Satterthwaite degrees of freedom, so two or three
    calls give a wide interval instead of a confident one)."""
    import math

    from sova.api.v1.calls import MIN_PAIRS
    from sova.intelligence.forecast_eval import paired_summary

    a, b = mine.get("briers") or [], theirs.get("briers") or []
    pairs = dict(zip(theirs.get("keys") or [], b, strict=False))
    paired = [x - pairs[k] for x, k in zip(a, mine.get("keys") or [], strict=False) if k in pairs]
    if len(paired) >= MIN_PAIRS:
        summ = paired_summary(paired, with_ci=True)
        return {"diff": summ["mean_diff"], "ci90": summ["ci90"], "paired": True}
    if len(a) < 2 or len(b) < 2:
        return {"diff": None, "ci90": None, "paired": False}

    def var(xs: list[float]) -> float:
        m = sum(xs) / len(xs)
        return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)

    diff = sum(a) / len(a) - sum(b) / len(b)
    va, vb = var(a) / len(a), var(b) / len(b)
    se = math.sqrt(va + vb)
    if se == 0:  # every call on a side scored alike: no spread to build an interval from
        return {"diff": round(diff, 4), "ci90": None, "paired": False}
    df = (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
    half = t95(df) * se
    return {
        "diff": round(diff, 4),
        "ci90": [round(diff - half, 4), round(diff + half, 4)],
        "paired": False,
    }


def trial(session: Session, v: SkillVersion, skill_key: str) -> TrialFigures | None:
    """The trial of a version the OWNER put into force: its calls registered SINCE it went
    into force (a version back in force after a rollback starts again from zero) against
    the previous version's last `PREVIOUS_LAST` scored calls made before that moment.
    `steered` counts calls made with owner notes in the prompt (lessons/0031). None for a
    version the seed pack put into force."""
    from sova.knowledge.seed_loader import owner_chosen

    if v.status != "active" or not owner_chosen(v) or v.promoted_at is None:
        return None
    agent = policy.SKILL_AGENTS.get(skill_key) or (v.evaluation or {}).get("agent")
    mine = _scored(session, v.id, since=v.promoted_at)
    info = (v.evaluation or {}).get("trial") or {}
    prev_id = info.get("previous_version_id") or (
        str(v.parent_version_id) if v.parent_version_id else None
    )
    prev = session.get(SkillVersion, uuid.UUID(prev_id)) if prev_id else None
    theirs = (
        _scored(session, prev.id, before=v.promoted_at, limit=reviewer.PREVIOUS_LAST)
        if prev
        else {"n": 0, "brier": None, "hit_rate": None, "steered": 0}
    )
    n, brier = mine["n"], mine["brier"]
    ready = n >= reviewer.JUDGE_AFTER
    cmp = difference(mine, theirs) if prev is not None else {"diff": None, "ci90": None}
    if n == 0:
        line = "No scored call since activation yet"
    else:
        line = f"{n} scored since activation: Brier {brier:.3f}"
        if prev is not None and theirs["brier"] is not None:
            line += f" vs {theirs['brier']:.3f} for v{prev.version} over its last {theirs['n']}"
            line += " (same calls paired)" if cmp.get("paired") else " (different periods)"
        ci = cmp.get("ci90")
        if ci:
            line += f"; difference {cmp['diff']:+.3f}, 90% interval {ci[0]:+.3f} to {ci[1]:+.3f}"
            # A verdict word only once the trial can be judged (JUDGE_AFTER scored calls
            # under this version, MIN_SIDE under the previous one) and the interval
            # excludes zero (lower Brier is better).
            if ready and theirs["n"] >= MIN_SIDE:
                if ci[1] < 0:
                    line += ": lower than the previous version's"
                elif ci[0] > 0:
                    line += ": higher than the previous version's"
        if mine["steered"]:
            line += f"; {mine['steered']} of the {n} made with owner notes"
    if not ready:
        line += f" (judge after {reviewer.JUDGE_AFTER})"
    if not agent:
        line = "No agent's calls record this skill's version, so there is nothing to compare"
    return TrialFigures(
        agent=agent,
        started_at=v.promoted_at,
        scored=n,
        open=mine["open"],
        brier=brier,
        hit_rate=mine["hit_rate"],
        steered=mine["steered"],
        diff=cmp.get("diff"),
        ci90=cmp.get("ci90"),
        paired=bool(cmp.get("paired")),
        previous_version=prev.version if prev else None,
        previous_scored=theirs["n"],
        previous_brier=theirs["brier"],
        previous_hit_rate=theirs["hit_rate"],
        judge_after=reviewer.JUDGE_AFTER,
        previous_last=reviewer.PREVIOUS_LAST,
        ready=ready,
        line=line + ".",
    )


def _why_not(skill_key: str) -> str:
    if skill_key in policy.SKILL_AGENTS:
        return "its seed file has no reviewer region (review_policy.REGION_BEGIN / END)"
    if skill_key.startswith("seed."):
        return policy.NOT_REVIEWABLE["seed.*"]
    if skill_key in policy.NOT_REVIEWABLE:
        return policy.NOT_REVIEWABLE[skill_key]
    if skill_key == reviewer.ROLE_SKILL:
        return "the reviewer does not draft versions of its own skill"
    if skill_key.startswith("agent.research."):
        return policy.NOT_REVIEWABLE["agent.research.*"]
    return "not on the review's list (review_policy.SKILL_AGENTS)"


# ---------------------------------------------------------------------------- reads
def list_skills(session: Session, p: Principal) -> SkillsOut:
    _admin(p)
    skills = list(session.execute(select(Skill).order_by(Skill.key)).scalars())
    versions: dict[uuid.UUID, list[SkillVersion]] = {}
    for v in session.execute(select(SkillVersion)).scalars():
        versions.setdefault(v.skill_id, []).append(v)
    items, staged_total = [], 0
    for sk in skills:
        mine = versions.get(sk.id, [])
        active = next((v for v in mine if v.status == "active"), None)
        staged = sum(1 for v in mine if v.status == "staged")
        staged_total += staged
        ok = policy.reviewable(sk.key)
        items.append(
            SkillRow(
                key=sk.key,
                name=sk.name,
                agent=policy.SKILL_AGENTS.get(sk.key),
                reviewable=ok,
                why_not="" if ok else _why_not(sk.key),
                active=ref(active, sk.key) if active else None,
                staged=staged,
                versions=len(mine),
                trial=trial(session, active, sk.key) if active else None,
            )
        )
    # What waits first, then the skills the review may draft for, then the rest.
    items.sort(key=lambda r: (-r.staged, not r.reviewable, r.key))
    return SkillsOut(items=items, staged=staged_total)


def _skill(session: Session, key: str) -> Skill:
    sk = session.execute(select(Skill).where(Skill.key == key[:100])).scalar_one_or_none()
    if sk is None:
        raise HTTPException(status_code=404, detail="no such skill")
    return sk


def versions(session: Session, p: Principal, key: str) -> SkillVersionsOut:
    _admin(p)
    sk = _skill(session, key)
    rows = list(
        session.execute(
            select(SkillVersion)
            .where(SkillVersion.skill_id == sk.id)
            .order_by(SkillVersion.version.desc())
        ).scalars()
    )
    stats = call_stats(session, [v.id for v in rows])
    return SkillVersionsOut(
        key=sk.key,
        agent=policy.SKILL_AGENTS.get(sk.key),
        reviewable=policy.reviewable(sk.key),
        items=[
            SkillVersionRow(
                **ref(v, sk.key).model_dump(),
                chars=len(v.content),
                model_written=model_written(v),
                evaluated=(v.evaluation or {}).get("evaluated"),
                **{k: stats[v.id][k] for k in ("scored", "brier", "hit_rate", "open")},
            )
            for v in rows
        ],
    )


def _version(session: Session, raw_id: str, lock: bool = False) -> SkillVersion:
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="skill version id must be a UUID") from exc
    stmt = select(SkillVersion).where(SkillVersion.id == ident)
    if lock:
        stmt = stmt.with_for_update()
    v = session.execute(stmt).scalar_one_or_none()
    if v is None:
        raise HTTPException(status_code=404, detail="no such skill version")
    return v


def visible(text: str, start: int, line_len: int, trailing_from: int) -> str:
    """`text` (the part of a changed line that starts at `start`) with what would not show
    made visible: every character outside printable ASCII as ⟨U+XXXX⟩, and whitespace at the
    end of the line as ·."""
    out = []
    for offset, ch in enumerate(text):
        pos = start + offset
        if pos >= trailing_from and ch in " \t":
            out.append("·")
        elif " " <= ch <= "~":
            out.append(ch)
        else:
            out.append(f"⟨U+{ord(ch):04X}⟩")
    return "".join(out)


def _segments(line: str, spans: list[tuple[int, int, bool]]) -> list[DiffSegment]:
    trailing_from = len(line.rstrip(" \t"))
    segs: list[DiffSegment] = []
    for a, b, changed in spans:
        if a >= b:
            continue
        segs.append(
            DiffSegment(text=visible(line[a:b], a, len(line), trailing_from), changed=changed)
        )
    if not segs:  # an empty changed line still shows as a change
        segs.append(DiffSegment(text="", changed=True))
    return segs


def _pair(dels: list[str], adds: list[str]) -> tuple[list[list], list[list]]:
    """Segments of a block of removed lines followed by added ones: the i-th removed line is
    compared character by character with the i-th added one (difflib.SequenceMatcher), so a
    one-character change inside a long line is marked; unpaired lines are changed whole."""
    del_segs, add_segs = [], []
    for i in range(max(len(dels), len(adds))):
        d = dels[i] if i < len(dels) else None
        a = adds[i] if i < len(adds) else None
        if d is not None and a is not None:
            ops = difflib.SequenceMatcher(None, d, a, autojunk=False).get_opcodes()
            del_segs.append(_segments(d, [(i1, i2, tag != "equal") for tag, i1, i2, _, _ in ops]))
            add_segs.append(_segments(a, [(j1, j2, tag != "equal") for tag, _, _, j1, j2 in ops]))
        elif d is not None:
            del_segs.append(_segments(d, [(0, len(d), True)]))
        elif a is not None:
            add_segs.append(_segments(a, [(0, len(a), True)]))
    return del_segs, add_segs


def unified(old: str, new: str) -> tuple[list[DiffLine], int, int]:
    """(lines, added, removed) of a unified diff of `old` -> `new`, three lines of context,
    without the file header; capped at MAX_DIFF_LINES with a closing note. Changed lines
    carry `segments`: the parts that changed against their paired line, with trailing
    whitespace and any character outside printable ASCII made visible."""
    raw = [
        line
        for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=3)
        if not line.startswith(("---", "+++"))
    ]
    out: list[DiffLine] = []
    added = removed = 0
    i = 0
    while i < len(raw):
        line = raw[i]
        if line.startswith("-") or line.startswith("+"):
            dels, adds = [], []
            while i < len(raw) and raw[i].startswith("-"):
                dels.append(raw[i][1:])
                i += 1
            while i < len(raw) and raw[i].startswith("+"):
                adds.append(raw[i][1:])
                i += 1
            del_segs, add_segs = _pair(dels, adds)
            for text, segs in zip(dels, del_segs, strict=True):
                out.append(DiffLine(kind="del", text=text, segments=segs))
            for text, segs in zip(adds, add_segs, strict=True):
                out.append(DiffLine(kind="add", text=text, segments=segs))
            removed += len(dels)
            added += len(adds)
            continue
        if line.startswith("@@"):
            out.append(DiffLine(kind="hunk", text=line))
        else:
            out.append(DiffLine(kind="context", text=line[1:]))
        i += 1
    if len(out) > MAX_DIFF_LINES:
        out = out[:MAX_DIFF_LINES]
        out.append(DiffLine(kind="hunk", text=f"@@ diff cut at {MAX_DIFF_LINES} lines @@"))
    return out, added, removed


def _evaluation(v: SkillVersion) -> SkillEvaluation:
    e = dict(v.evaluation or {})
    model = e.get("model") if isinstance(e.get("model"), dict) else {}
    return SkillEvaluation(
        origin=str(e.get("origin") or ""),
        review_run_id=e.get("review_run_id"),
        agent=e.get("agent"),
        parent_version=e.get("parent_version"),
        model=ReviewModelText(
            **{k: str(model.get(k) or "") for k in ("problem", "change", "expected_effect")}
        ),
        facts=[FactBlock(**f) for f in e.get("facts") or [] if isinstance(f, dict) and "key" in f],
        refs=[
            ChatRef(
                kind=str(r["kind"]),
                id=str(r["id"]),
                label=str(r.get("label") or ""),
                untrusted=False,
            )
            for r in e.get("refs") or []
            if isinstance(r, dict) and r.get("kind") and r.get("id")
        ],
        judge=str(e.get("judge") or ""),
        evaluated=e.get("evaluated"),
        evaluation_note=str(e.get("evaluation_note") or ""),
        held_back=str(e.get("held_back") or ""),
    )


def _blockers(
    session: Session, v: SkillVersion, sk: Skill, active: SkillVersion | None
) -> list[str]:
    """Why this version may not go into force now (empty = it may). A reviewer-written
    text is checked whatever its status (a rollback too): outside the reviewer region it
    must be the seed file's text as it is NOW, byte for byte, and the region must pass the
    region rules (review_policy.check_content)."""
    if v.status == "active":
        return ["it is the version in force"]
    if v.status == "rejected":
        return ["it was rejected; a rejected version is kept for the record only"]
    if model_written(v):
        if not policy.reviewable(sk.key):
            return [f"{sk.key} is not a skill the review may change: {_why_not(sk.key)}"]
        return policy.check_content(sk.key, active.content if active else "", v.content)
    return []


def detail(session: Session, p: Principal, raw_id: str) -> SkillVersionDetail:
    _admin(p)
    v = _version(session, raw_id)
    sk = session.get(Skill, v.skill_id)
    active = session.execute(
        select(SkillVersion).where(SkillVersion.skill_id == sk.id, SkillVersion.status == "active")
    ).scalar_one_or_none()
    base = active.content if active is not None and active.id != v.id else ""
    if active is not None and active.id == v.id and v.parent_version_id:
        parent = session.get(SkillVersion, v.parent_version_id)
        base = parent.content if parent else ""
    diff, added, removed = unified(base, v.content)
    parent = session.get(SkillVersion, v.parent_version_id) if v.parent_version_id else None
    blockers = _blockers(session, v, sk, active)
    ack = model_written(v) and (v.evaluation or {}).get("evaluated") is not True
    return SkillVersionDetail(
        id=str(v.id),
        skill=sk.key,
        agent=policy.SKILL_AGENTS.get(sk.key),
        version=v.version,
        status=v.status,  # type: ignore[arg-type]
        origin=origin_of(v),
        model_written=model_written(v),
        content=v.content,
        chars=len(v.content),
        parent_version=parent.version if parent else None,
        active=ref(active, sk.key) if active else None,
        diff=diff,
        diff_added=added,
        diff_removed=removed,
        evaluation=_evaluation(v),
        problems=blockers if v.status == "staged" else [],
        trial=trial(session, v, sk.key),
        created_at=v.created_at,
        promoted_at=v.promoted_at,
        promoted_by=v.promoted_by,
        decided_at=v.decided_at,
        decided_by=v.decided_by,
        decision_reason=v.decision_reason,
        can_activate=not blockers,
        needs_unevaluated_ack=ack and v.status == "staged",
        why_not="; ".join(blockers),
    )


# ------------------------------------------------------------------------- actions
def _lock_skill(session: Session, raw_id: str) -> tuple[SkillVersion, Skill, list[SkillVersion]]:
    """(version, skill, every version of the skill), the skill row locked first: one lock
    order for every decision on a skill, so two at once wait instead of deadlocking."""
    v = _version(session, raw_id)
    sk = session.execute(select(Skill).where(Skill.id == v.skill_id).with_for_update()).scalar_one()
    mine = list(
        session.execute(
            select(SkillVersion)
            .where(SkillVersion.skill_id == sk.id)
            .order_by(SkillVersion.id)
            .with_for_update()
        ).scalars()
    )
    return next(x for x in mine if x.id == v.id), sk, mine


def put_in_force(
    session: Session,
    raw_id: str,
    *,
    actor_id: str,
    reason: str,
    expected_active_id: str | None,
    unevaluated_ack: bool,
    via: str,
    now: datetime | None = None,
) -> MutationResult:
    """The one path that activates a version: the dashboard (`activate`) and
    `sova skills promote` both come here, with the same checks."""
    now = now or datetime.now(UTC)
    v, sk, mine = _lock_skill(session, raw_id)
    active = next((x for x in mine if x.status == "active"), None)
    if (str(active.id) if active else None) != (expected_active_id or None):
        now_text = f"v{active.version}" if active else "no version"
        raise HTTPException(
            status_code=409,
            detail=f"{now_text} of {sk.key} is in force now, not the version this screen showed; "
            "reload and try again",
        )
    blockers = _blockers(session, v, sk, active)
    if blockers:
        raise HTTPException(
            status_code=409 if v.status in ("active", "rejected") else 422,
            detail="; ".join(blockers),
        )
    unevaluated = model_written(v) and (v.evaluation or {}).get("evaluated") is not True
    if unevaluated and v.status == "staged" and not unevaluated_ack:
        raise HTTPException(
            status_code=422,
            detail="this version was never measured: tick that you are activating it without "
            "a measured comparison (`unevaluated_ack`)",
        )
    rollback = v.status == "retired"
    if active is not None:
        active.status = "retired"
    v.status = "active"
    v.promoted_at = now
    v.promoted_by = actor_id
    v.decided_at, v.decided_by, v.decision_reason = now, actor_id, reason
    v.evaluation = {
        **(v.evaluation or {}),
        "trial": {
            "previous_version_id": str(active.id) if active else None,
            "previous_version": active.version if active else None,
            "started_at": now.isoformat(),
        },
    }
    session.flush()
    before = {
        "active": str(active.id) if active else None,
        "version": active.version if active else None,
    }
    after = {"active": str(v.id), "version": v.version, "skill": sk.key}
    entry = audit.record(
        session,
        "user",
        reviewer.ACTIVATED,
        actor_id=actor_id,
        object_type="skill_version",
        object_id=str(v.id),
        before=before,
        after=after,
        context={
            "via": via,
            "reason": reason,
            "skill": sk.key,
            "rollback": rollback,
            "unevaluated_ack": bool(unevaluated_ack) if unevaluated else None,
        },
    )
    session.flush()
    word = "rolled back to" if rollback else "activated"
    return MutationResult(
        audit_id=entry.id,
        detail=f"{sk.key}: {word} v{v.version}"
        + (f"; v{active.version} retired" if active else "")
        + ". Agents read it from their next call.",
        before=before,
        after=after,
    )


def activate(
    session: Session,
    p: Principal,
    raw_id: str,
    body: SkillActivateBody,
    now: datetime | None = None,
) -> MutationResult:
    """Put a staged or retired version into force (module docstring). Call inside
    `controls.idempotent`, behind `AdminWrite`."""
    _admin(p)
    return put_in_force(
        session,
        raw_id,
        actor_id=p.actor.id,
        reason=body.reason,
        expected_active_id=body.expected_active_id,
        unevaluated_ack=body.unevaluated_ack,
        via="api",
        now=now,
    )


def reject(
    session: Session, p: Principal, raw_id: str, body: ReasonBody, now: datetime | None = None
) -> MutationResult:
    _admin(p)
    now = now or datetime.now(UTC)
    v, sk, _ = _lock_skill(session, raw_id)
    if v.status != "staged":
        raise HTTPException(
            status_code=409, detail=f"only a staged version can be rejected; it is {v.status}"
        )
    v.status = "rejected"
    v.decided_at, v.decided_by, v.decision_reason = now, p.actor.id, body.reason
    session.flush()
    entry = audit.record(
        session,
        "user",
        reviewer.REJECTED,
        actor_id=p.actor.id,
        object_type="skill_version",
        object_id=str(v.id),
        before={"status": "staged"},
        after={"status": "rejected", "skill": sk.key, "version": v.version},
        context={"via": "api", "reason": body.reason, "skill": sk.key},
    )
    session.flush()
    return MutationResult(
        audit_id=entry.id,
        detail=f"{sk.key} v{v.version} rejected; nothing was changed",
        after={"skill_version_id": str(v.id)},
    )


# -------------------------------------------------------------------- inbox and runs
def inbox(session: Session, p: Principal, now: datetime | None = None) -> ReviewInbox:
    from sova.api.v1 import memories
    from sova.api.v1.proposals import TTL

    _admin(p)
    now = now or datetime.now(UTC)
    by_kind = dict(
        session.execute(
            select(Proposal.kind, func.count())
            .where(Proposal.status == "proposed", Proposal.created_at >= now - TTL)
            .group_by(Proposal.kind)
        ).all()
    )
    staged = int(
        session.execute(
            select(func.count()).select_from(SkillVersion).where(SkillVersion.status == "staged")
        ).scalar_one()
    )
    notes = memories.counts(session, p).open if p.has_memory else 0
    out = {
        "action_proposals": int(by_kind.get("action", 0)),
        "notes": int(notes),
        "skill_versions": staged,
        "param_proposals": int(by_kind.get("param", 0)),
        "allocation_proposals": int(by_kind.get("allocation", 0)),
    }
    return ReviewInbox(**out, total=sum(out.values()))


def _run_cost(run, settings: Settings) -> float | None:
    from sova.intelligence.cost import estimate_cost_usd, run_parts

    parts = run_parts(run, None, settings)
    if not parts:
        return None
    return round(sum(estimate_cost_usd(u, m, settings=settings) for m, u in parts), 5)


def review_runs(
    session: Session, p: Principal, settings: Settings, limit: int = 20
) -> ReviewRunsOut:
    from sova.api.v1.strategies import scheduled_jobs

    _admin(p)
    items = []
    for run in reviewer.runs(session, limit):
        out = run.output if isinstance(run.output, dict) else {}
        proposed = out.get("proposed") or {}
        would = out.get("would_propose") or {}
        items.append(
            ReviewRunOut(
                run_id=str(run.id),
                trigger=run.trigger,
                status=run.status,
                dry_run=bool(out.get("dry_run")),
                started_at=run.started_at,
                finished_at=run.finished_at,
                model=out.get("_model"),
                tokens_in=run.tokens_in or (out.get("_usage") or {}).get("input"),
                tokens_out=run.tokens_out or (out.get("_usage") or {}).get("output"),
                cost_usd=_run_cost(run, settings),
                estimate_usd=(out.get("estimate") or {}).get("with_retry_usd"),
                summary=str(out.get("summary") or ""),
                skill_versions=[
                    str(x["id"]) for x in proposed.get("skill_versions") or [] if x.get("id")
                ],
                proposals=[
                    str(x["id"])
                    for area in ("params", "allocations")
                    for x in proposed.get(area) or []
                    if x.get("id")
                ],
                would={k: len(v) for k, v in would.items() if isinstance(v, list)},
                refused=[
                    ReviewRefusal(**r) for r in out.get("refused") or [] if isinstance(r, dict)
                ],
                left_out=[str(x) for x in (out.get("inputs") or {}).get("left_out") or []],
                skipped=out.get("skipped"),
                error=run.error or out.get("error"),
            )
        )
    nxt = scheduled_jobs(settings).get("review.weekly")
    if nxt is None:
        from sova.providers.scheduler.local import build_trigger

        nxt = build_trigger(settings.cron_review_weekly).get_next_fire_time(None, datetime.now(UTC))
    return ReviewRunsOut(items=items, schedule=settings.cron_review_weekly, next_run=nxt)
