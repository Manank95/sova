"""Text search for the command palette (P5 plan §6.8), v1: plain substring and prefix
matching in Postgres, grouped by kind. Semantic search (one embedding call per query, an
`intelligence` entitlement) is not part of this.

What a caller may find follows their sections: a kind whose section is missing is not
searched at all, so the result never confirms that something exists there.

| Kind        | Matches                                   | Needs              |
|-------------|-------------------------------------------|--------------------|
| instrument  | symbol prefix, then name substring        | positions          |
| strategy    | key or name                               | performance        |
| agent, job  | agent key / name; scheduled job key       | admin              |
| theme       | title, then summary                       | themes             |
| entity      | name, or a canonical identifier (ticker)  | news               |
| prediction  | instrument symbol prefix or agent key     | calls              |
| event       | title substring (trigram index, 0011)     | news               |
| source      | feed name or kind                         | news               |
| report      | kind, date, market or title               | reports (+ kinds)  |
| memory      | the caller's own notes, by text           | admin, HTTP only   |
| skill       | key, name, or the active version's text   | admin, HTTP only   |
| proposal    | summary or the agent's reason             | admin, HTTP only   |
| audit       | action prefix, object id, a pasted row id | admin, HTTP only,  |
|             |                                           | when named in      |
|             |                                           | `kinds` or the     |
|             |                                           | query is a number  |

The last four (P5 M7, plan §6.8) are searched only for an admin acting as themselves -
never for an invited user, never while previewing one - and only when the caller asks for
them (`admin_kinds=True`: the `/search` route does, the chat and MCP `search` tool does
not, so a model's search does not start reading the audit log or the owner's notes).

Each hit carries the ref its page opens: a theme, prediction or event by id, a source by
name, a report as `<kind>/<date>` (the path after `/reports/`, with `?market=` when the
kind has one report per market).

Under a plan delay (`access.visible_before`) themes, predictions and events newer than
the caller's cutoff are not found.

Event titles, theme titles and prediction claims are fetched or model-written text; they
are returned as labels for a text renderer (lessons/0002). The user's `%` and `_` are
escaped, so the query is a literal string, never a pattern.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, defer

from sova.api.v1.access import Principal, visible_before
from sova.api.v1.schemas import ChainRef, SearchGroup, SearchHit, SearchOut
from sova.config import Settings
from sova.models import Agent, Entity, Event, Instrument, Prediction, Source, Strategy, Theme
from sova.models.markets import fund_known

KINDS = (
    "instrument",
    "strategy",
    "agent",
    "job",
    "theme",
    "entity",
    "prediction",
    "event",
    "source",
    "report",
)
SECTION = {
    "instrument": "positions",
    "strategy": "performance",
    "theme": "themes",
    # Entities are what headlines name (the event detail lists them under `news`), and the
    # graph starts from one with `news` (P5 M6): one rule everywhere.
    "entity": "news",
    "prediction": "calls",
    "event": "news",
    "source": "news",
    "report": "reports",
}
ADMIN_KINDS = ("agent", "job")
# Review and audit rows: an admin as themselves, and only on request (module docstring).
OWNER_KINDS = ("memory", "skill", "proposal", "audit")
DEFAULT_LIMIT = 5
MAX_LIMIT = 20
MAX_QUERY = 80
TRIGRAM_MIN = 3  # a trigram index cannot serve a shorter substring


def allowed_kinds(p: Principal, admin_kinds: bool = False) -> list[str]:
    out = [k for k in KINDS if (p.is_admin if k in ADMIN_KINDS else p.can_see(SECTION[k]))]
    if admin_kinds and p.is_admin and not p.viewing_as:
        out.extend(OWNER_KINDS)
    return out


def _like(q: str) -> str:
    """`q` as a literal inside a LIKE pattern (escape character backslash)."""
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _hit(
    kind: str,
    ident,
    label: str,
    sublabel: str = "",
    flagged: bool = False,
    model_written: bool = False,
    subkind: str | None = None,
    status: str | None = None,
    at: datetime | None = None,
) -> SearchHit:
    return SearchHit(
        label=(label or "")[:200],
        sublabel=(sublabel or "")[:200],
        ref=ChainRef(kind=kind, id=str(ident)),
        needs_human_review=flagged,
        model_written=model_written,
        subkind=subkind,
        status=status,
        at=at,
    )


def _instruments(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = _like(q)
    exact = func.upper(Instrument.symbol) == q.upper()
    prefix = Instrument.symbol.ilike(f"{pat}%", escape="\\")
    rows = session.execute(
        select(Instrument)
        .where(or_(prefix, Instrument.name.ilike(f"%{pat}%", escape="\\")), fund_known())
        .order_by(
            case((exact, 0), (prefix, 1), else_=2),
            Instrument.is_active.desc(),
            Instrument.symbol,
            Instrument.exchange,
        )
        .limit(n)
    ).scalars()
    return [
        _hit(
            "instrument",
            i.id,
            i.symbol,
            " · ".join(x for x in (i.name, i.exchange, i.asset_class, i.currency) if x),
        )
        for i in rows
    ]


def _strategies(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = f"%{_like(q)}%"
    rows = session.execute(
        select(Strategy)
        .where(or_(Strategy.key.ilike(pat, escape="\\"), Strategy.name.ilike(pat, escape="\\")))
        .order_by(Strategy.key)
        .limit(n)
    ).scalars()
    return [_hit("strategy", s.key, s.key, f"{s.name} · {s.status}") for s in rows]


def _agents(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = f"%{_like(q)}%"
    rows = session.execute(
        select(Agent)
        .where(or_(Agent.key.ilike(pat, escape="\\"), Agent.name.ilike(pat, escape="\\")))
        .order_by(Agent.key)
        .limit(n)
    ).scalars()
    return [_hit("agent", a.key, a.key, f"{a.name} · {a.kind}") for a in rows]


def _jobs(settings: Settings, q: str, n: int) -> list[SearchHit]:
    from sova.api.v1.strategies import scheduled_jobs

    needle = q.lower()
    jobs = sorted(scheduled_jobs(settings).items())
    return [
        _hit("job", job, job, f"next run {at:%Y-%m-%d %H:%M} UTC")
        for job, at in jobs
        if needle in job.lower()
    ][:n]


def _themes(session: Session, q: str, n: int, cutoff: datetime | None) -> list[SearchHit]:
    """By title, then by summary. Under a plan delay the match runs on the text the
    caller may read (`theme_views.matching`): a theme analysed after their cutoff is
    found by the title of its last visible analysis and never by its summary, and it is
    labelled with that title."""
    from sova.api.v1 import theme_views
    from sova.api.v1.calls import theme_titles

    pat = f"%{_like(q)}%"
    in_title = Theme.title.ilike(pat, escape="\\")
    stmt = select(Theme).options(defer(Theme.embedding))
    order = (Theme.last_event_at.desc(), Theme.id)
    if cutoff is None:
        rows = list(
            session.execute(
                stmt.where(or_(in_title, Theme.summary.ilike(pat, escape="\\")))
                .order_by(case((in_title, 0), else_=1), *order)
                .limit(n)
            ).scalars()
        )
    else:
        visible = list(
            session.execute(stmt.where(Theme.created_at <= cutoff).order_by(*order)).scalars()
        )
        rows = theme_views.matching(session, visible, q, cutoff)
    titles = theme_titles(session, [(t.id, t.title, t.last_analysed_at) for t in rows], cutoff)
    if cutoff is not None:  # title matches first, as without a delay
        rows.sort(key=lambda t: q.lower() not in titles[t.id].lower())
        rows = rows[:n]
    return [
        _hit(
            "theme",
            t.id,
            titles[t.id],
            " · ".join(
                x
                for x in (
                    t.status,
                    t.stage
                    if cutoff is None or not t.last_analysed_at or t.last_analysed_at <= cutoff
                    else None,
                )
                if x
            ),
        )
        for t in rows
    ]


def _entities(session: Session, q: str, n: int, cutoff: datetime | None = None) -> list[SearchHit]:
    """By name, or by a canonical identifier's VALUE (a ticker, an ISIN, an alias).
    The JSON is unpacked first so its key names ("ticker", "isin") never match. An
    entity is something the engine extracted: under a plan delay one first seen after
    the caller's cutoff is not found."""
    pat = f"%{_like(q)}%"
    in_name = Entity.name.ilike(pat, escape="\\")
    values = func.jsonb_each_text(Entity.canonical).table_valued("key", "value")
    in_canonical = select(1).select_from(values).where(values.c.value.ilike(pat, escape="\\"))
    stmt = select(Entity)
    if cutoff is not None:
        stmt = stmt.where(Entity.created_at <= cutoff)
    rows = session.execute(
        stmt.where(or_(in_name, in_canonical.exists()))
        .order_by(case((in_name, 0), else_=1), Entity.name)
        .limit(n)
    ).scalars()
    return [_hit("entity", e.id, e.name, e.kind) for e in rows]


def _predictions(session: Session, q: str, n: int, cutoff: datetime | None) -> list[SearchHit]:
    from sova.api.v1.calls import seen_status, visible

    pat = _like(q)
    rows = session.execute(
        select(Prediction, Instrument.symbol, Agent.key)
        .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
        .outerjoin(Agent, Agent.id == Prediction.agent_id)
        .where(
            *visible(cutoff),
            or_(
                Instrument.symbol.ilike(f"{pat}%", escape="\\"),
                Agent.key.ilike(f"%{pat}%", escape="\\"),
            ),
        )
        .order_by(Prediction.registered_at.desc())
        .limit(n)
    ).all()
    return [
        _hit(
            "prediction",
            pred.id,
            f"{symbol or pred.market or '?'} {pred.direction} · {float(pred.confidence):.2f}",
            f"{agent or '?'} · {seen_status(pred, cutoff)} · {pred.registered_at:%Y-%m-%d}",
        )
        for pred, symbol, agent in rows
    ]


def _events(session: Session, q: str, n: int, cutoff: datetime | None) -> list[SearchHit]:
    """The newest matching titles. Every match is found through the trigram index first
    (the materialised step: otherwise the planner walks `occurred_at` backwards past 128k
    rows for a rare word), carrying only id and time, then the newest `n` are picked and
    only those rows are read in full. No cap on the candidates, so a word with thousands
    of matches still returns its newest ones."""
    from sova.api.v1.news import flagged, seen_type

    found = select(Event.id, Event.occurred_at).where(
        Event.title.ilike(f"%{_like(q)}%", escape="\\")
    )
    if cutoff is not None:
        found = found.where(Event.discovered_at <= cutoff)
    matched = found.cte("matched").prefix_with("MATERIALIZED")
    newest = (
        select(matched.c.id)
        .order_by(matched.c.occurred_at.desc().nulls_last(), matched.c.id)
        .limit(n)
        .subquery()
    )
    rows = session.execute(
        select(
            Event.id,
            Event.title,
            Event.occurred_at,
            Event.event_type,
            Event.importance,
            Event.triaged_at,
            Event.attrs,
        )
        .join(newest, newest.c.id == Event.id)
        .order_by(Event.occurred_at.desc().nulls_last(), Event.id)
    ).all()
    return [
        _hit(
            "event",
            r.id,
            r.title,
            " · ".join(
                x
                for x in (
                    f"{r.occurred_at:%Y-%m-%d}" if r.occurred_at else "",
                    seen_type(r, cutoff),
                    f"importance {float(r.importance):.2f}"
                    if r.importance is not None
                    and (cutoff is None or (r.triaged_at and r.triaged_at <= cutoff))
                    else "",
                )
                if x
            ),
            # The label IS the flagged headline: the flag travels with it, whatever the
            # caller's delay and whether or not this copy was triaged itself.
            flagged=flagged(r.attrs),
        )
        for r in rows
    ]


def _sources(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = f"%{_like(q)}%"
    rows = session.execute(
        select(Source.name, Source.kind, Source.is_active)
        .where(or_(Source.name.ilike(pat, escape="\\"), Source.kind.ilike(pat, escape="\\")))
        .order_by(Source.is_active.desc(), Source.name)
        .limit(n)
    ).all()
    return [
        _hit("source", r.name, r.name, f"{r.kind} · {'active' if r.is_active else 'off'}")
        for r in rows
    ]


def _reports(p: Principal, settings: Settings, q: str, n: int) -> list[SearchHit]:
    """The report index (kind, date, market, title), newest first. No body is opened. The
    ref is `<kind>/<date>` with the query that picks one of several same-day reports."""
    from sova.api.v1 import reports

    needle = q.lower()
    hits = []
    for r in reports.visible_reports(p, reports.local_store(settings)):
        e = r.entry
        text = " ".join(x for x in (e.kind, e.date, e.market, e.variant, e.title) if x).lower()
        if needle in text or needle in e.kind.replace("_", " "):
            hits.append(
                _hit(
                    "report",
                    e.id,
                    e.title,
                    " · ".join(x for x in (e.kind, e.date, e.market, e.variant) if x),
                )
            )
        if len(hits) >= n:
            break
    return hits


def _memories(session: Session, p: Principal, q: str, n: int) -> list[SearchHit]:
    """The caller's own notes that are live or waiting (proposed, active), by text. A
    note's text is the owner's or an agent's proposal: a label, never an instruction."""
    import uuid

    from sova.models import Memory

    rows = session.execute(
        select(Memory)
        .where(
            Memory.user_id == uuid.UUID(p.user.id),
            Memory.status.in_(("proposed", "active")),
            Memory.text.ilike(f"%{_like(q)}%", escape="\\"),
        )
        .order_by(Memory.created_at.desc(), Memory.id)
        .limit(n)
    ).scalars()
    return [
        _hit(
            "memory",
            m.id,
            m.text,
            f"{m.kind} · {m.scope} · {m.status}",
            model_written=m.created_by_kind == "agent",
            subkind=m.kind,
            status=m.status,
        )
        for m in rows
    ]


def _skills(session: Session, q: str, n: int) -> list[SearchHit]:
    """By key or name, then by the text of the ACTIVE version."""
    from sova.models import Skill, SkillVersion

    pat = f"%{_like(q)}%"
    named = or_(Skill.key.ilike(pat, escape="\\"), Skill.name.ilike(pat, escape="\\"))
    in_text = (
        select(1)
        .where(
            SkillVersion.skill_id == Skill.id,
            SkillVersion.status == "active",
            SkillVersion.content.ilike(pat, escape="\\"),
        )
        .exists()
    )
    rows = session.execute(
        select(Skill.key, Skill.name, named.label("named"))
        .where(or_(named, in_text))
        .order_by(case((named, 0), else_=1), Skill.key)
        .limit(n)
    ).all()
    return [
        _hit("skill", r.key, r.key, r.name if r.named else f"{r.name} · in the active text")
        for r in rows
    ]


def _proposals(session: Session, q: str, n: int) -> list[SearchHit]:
    from sova.models import Proposal

    pat = f"%{_like(q)}%"
    rows = session.execute(
        select(Proposal.id, Proposal.summary, Proposal.kind, Proposal.status, Proposal.created_at)
        .where(
            or_(Proposal.summary.ilike(pat, escape="\\"), Proposal.reason.ilike(pat, escape="\\"))
        )
        .order_by(Proposal.created_at.desc(), Proposal.id)
        .limit(n)
    ).all()
    return [
        _hit(
            "proposal",
            r.id,
            r.summary,  # drafted by an agent, always
            f"{r.kind} · {r.status}",  # when: `at`, formatted by the screen
            model_written=True,
            subkind=r.kind,
            status=r.status,
            at=r.created_at,
        )
        for r in rows
    ]


AUDIT_ACTIONS_MAX = 40  # actions one prefix may expand to


def _distinct(session: Session, column: str) -> list[str]:
    """The distinct values of an indexed leading column of `audit_log`, read by hopping
    along its index (one probe per value: a few dozen), not by reading the table."""
    from sqlalchemy import text

    assert column in ("action", "object_type")
    return [
        row[0]
        for row in session.execute(
            text(
                f"WITH RECURSIVE seen(v) AS ("
                f" (SELECT {column} FROM audit_log WHERE {column} IS NOT NULL"
                f"  ORDER BY {column} LIMIT 1)"
                f" UNION ALL"
                f" SELECT (SELECT {column} FROM audit_log WHERE {column} > seen.v"
                f"  ORDER BY {column} LIMIT 1) FROM seen WHERE seen.v IS NOT NULL"
                f") SELECT v FROM seen WHERE v IS NOT NULL"
            )
        )
    ]


def audit_wanted(q: str, kinds: tuple[str, ...] | None) -> bool:
    """The audit log is searched when the caller names the kind, or when the query looks
    like a pasted row id; not on every keystroke of an ordinary search."""
    return (kinds is not None and "audit" in kinds) or (q.isdigit() and len(q) <= 18)


def _audit(session: Session, q: str, n: int) -> list[SearchHit]:
    """The newest audit rows whose action STARTS WITH `q`, whose object id IS `q`, or -
    when `q` is a number - the row with that id (a pasted row id). Every branch is served
    by an index: the actions that start with `q` are picked from the distinct actions
    (`_distinct`), then read through `ix_audit_log_action_ts`; an object id through
    `ix_audit_log_object` with the distinct object types; a row id through the primary
    key. No pattern is matched against the table (it was a sequential scan of every row
    on every query)."""
    from sova.api.v1.ops import flagged_objects
    from sova.models import AuditLog

    columns = (
        AuditLog.id,
        AuditLog.ts,
        AuditLog.actor_kind,
        AuditLog.actor_id,
        AuditLog.action,
        AuditLog.object_type,
        AuditLog.object_id,
    )
    newest = (AuditLog.ts.desc(), AuditLog.id.desc())
    found: dict[int, object] = {}
    needle = q.lower()
    actions = [a for a in _distinct(session, "action") if a.lower().startswith(needle)]
    if actions:
        for r in session.execute(
            select(*columns)
            .where(AuditLog.action.in_(actions[:AUDIT_ACTIONS_MAX]))
            .order_by(*newest)
            .limit(n)
        ):
            found[r.id] = r
    types = _distinct(session, "object_type")
    if types:
        for r in session.execute(
            select(*columns)
            .where(AuditLog.object_type.in_(types), AuditLog.object_id == q)
            .order_by(*newest)
            .limit(n)
        ):
            found[r.id] = r
    if q.isdigit() and len(q) <= 18:
        for r in session.execute(select(*columns).where(AuditLog.id == int(q))):
            found[r.id] = r
    rows = sorted(found.values(), key=lambda r: (r.ts, r.id), reverse=True)[:n]
    marked = flagged_objects(session, [(r.object_type, r.object_id) for r in rows])
    return [
        _hit(
            "audit",
            r.id,
            " · ".join(
                x
                for x in (r.action, f"{r.object_type}:{r.object_id}" if r.object_type else "")
                if x
            ),
            f"#{r.id} · {r.actor_id or r.actor_kind}",  # when: `at`
            flagged=(r.object_type, r.object_id) in marked,
            at=r.ts,
        )
        for r in rows
    ]


def search(
    session: Session,
    p: Principal,
    settings: Settings,
    q: str,
    kinds: tuple[str, ...] | None = None,
    limit: int = DEFAULT_LIMIT,
    *,
    admin_kinds: bool = False,
) -> SearchOut:
    q = " ".join((q or "").split())[:MAX_QUERY]
    n = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    allowed = allowed_kinds(p, admin_kinds)
    wanted = [k for k in allowed if kinds is None or k in kinds]
    if "audit" in wanted and not audit_wanted(q, kinds):
        wanted.remove("audit")  # not searched, so not listed as searched
    out = SearchOut(q=q, groups=[], searched=wanted)
    if not q:
        return out
    cutoff = visible_before(p)
    for kind in wanted:
        if kind == "event" and len(q) < TRIGRAM_MIN:
            out.notes.append(f"events are searched from {TRIGRAM_MIN} characters")
            continue
        hits = {
            "instrument": lambda: _instruments(session, q, n),
            "strategy": lambda: _strategies(session, q, n),
            "agent": lambda: _agents(session, q, n),
            "job": lambda: _jobs(settings, q, n),
            "theme": lambda: _themes(session, q, n, cutoff),
            "entity": lambda: _entities(session, q, n, cutoff),
            "prediction": lambda: _predictions(session, q, n, cutoff),
            "event": lambda: _events(session, q, n, cutoff),
            "source": lambda: _sources(session, q, n),
            "report": lambda: _reports(p, settings, q, n),
            "memory": lambda: _memories(session, p, q, n),
            "skill": lambda: _skills(session, q, n),
            "proposal": lambda: _proposals(session, q, n),
            "audit": lambda: _audit(session, q, n),
        }[kind]()
        if hits:
            out.groups.append(SearchGroup(kind=kind, hits=hits))
    return out
