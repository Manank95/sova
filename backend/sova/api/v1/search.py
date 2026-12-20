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
| entity      | name, or a canonical identifier (ticker)  | themes             |
| prediction  | instrument symbol prefix or agent key     | calls              |
| event       | title substring (trigram index, 0011)     | news               |
| report      | report kind or file name                  | reports (+ kinds)  |

Event titles, theme titles and prediction claims are fetched or model-written text; they
are returned as labels for a text renderer (lessons/0002). The user's `%` and `_` are
escaped, so the query is a literal string, never a pattern.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal
from sova.api.v1.schemas import ChainRef, SearchGroup, SearchHit, SearchOut
from sova.config import Settings
from sova.models import Agent, Entity, Event, Instrument, Prediction, Strategy, Theme

KINDS = (
    "instrument",
    "strategy",
    "agent",
    "job",
    "theme",
    "entity",
    "prediction",
    "event",
    "report",
)
SECTION = {
    "instrument": "positions",
    "strategy": "performance",
    "theme": "themes",
    "entity": "themes",
    "prediction": "calls",
    "event": "news",
    "report": "reports",
}
ADMIN_KINDS = ("agent", "job")
DEFAULT_LIMIT = 5
MAX_LIMIT = 20
MAX_QUERY = 80
TRIGRAM_MIN = 3  # a trigram index cannot serve a shorter substring


def allowed_kinds(p: Principal) -> list[str]:
    return [k for k in KINDS if (p.is_admin if k in ADMIN_KINDS else p.can_see(SECTION[k]))]


def _like(q: str) -> str:
    """`q` as a literal inside a LIKE pattern (escape character backslash)."""
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _hit(kind: str, ident, label: str, sublabel: str = "") -> SearchHit:
    return SearchHit(
        label=(label or "")[:200],
        sublabel=(sublabel or "")[:200],
        ref=ChainRef(kind=kind, id=str(ident)),
    )


def _instruments(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = _like(q)
    exact = func.upper(Instrument.symbol) == q.upper()
    prefix = Instrument.symbol.ilike(f"{pat}%", escape="\\")
    rows = session.execute(
        select(Instrument)
        .where(or_(prefix, Instrument.name.ilike(f"%{pat}%", escape="\\")))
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


def _themes(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = f"%{_like(q)}%"
    in_title = Theme.title.ilike(pat, escape="\\")
    rows = session.execute(
        select(Theme)
        .where(or_(in_title, Theme.summary.ilike(pat, escape="\\")))
        .order_by(case((in_title, 0), else_=1), Theme.last_event_at.desc())
        .limit(n)
    ).scalars()
    return [
        _hit("theme", t.id, t.title, " · ".join(x for x in (t.status, t.stage) if x)) for t in rows
    ]


def _entities(session: Session, q: str, n: int) -> list[SearchHit]:
    """By name, or by a canonical identifier's VALUE (a ticker, an ISIN, an alias).
    The JSON is unpacked first so its key names ("ticker", "isin") never match."""
    pat = f"%{_like(q)}%"
    in_name = Entity.name.ilike(pat, escape="\\")
    values = func.jsonb_each_text(Entity.canonical).table_valued("key", "value")
    in_canonical = select(1).select_from(values).where(values.c.value.ilike(pat, escape="\\"))
    rows = session.execute(
        select(Entity)
        .where(or_(in_name, in_canonical.exists()))
        .order_by(case((in_name, 0), else_=1), Entity.name)
        .limit(n)
    ).scalars()
    return [_hit("entity", e.id, e.name, e.kind) for e in rows]


def _predictions(session: Session, q: str, n: int) -> list[SearchHit]:
    pat = _like(q)
    rows = session.execute(
        select(Prediction, Instrument.symbol, Agent.key)
        .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
        .outerjoin(Agent, Agent.id == Prediction.agent_id)
        .where(
            Prediction.mode == "live",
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
            f"{agent or '?'} · {pred.status} · {pred.registered_at:%Y-%m-%d}",
        )
        for pred, symbol, agent in rows
    ]


def _events(session: Session, q: str, n: int) -> list[SearchHit]:
    """The newest matching titles. Every match is found through the trigram index first
    (the materialised step: otherwise the planner walks `occurred_at` backwards past 128k
    rows for a rare word), carrying only id and time, then the newest `n` are picked and
    only those rows are read in full. No cap on the candidates, so a word with thousands
    of matches still returns its newest ones."""
    matched = (
        select(Event.id, Event.occurred_at)
        .where(Event.title.ilike(f"%{_like(q)}%", escape="\\"))
        .cte("matched")
        .prefix_with("MATERIALIZED")
    )
    newest = (
        select(matched.c.id)
        .order_by(matched.c.occurred_at.desc().nulls_last(), matched.c.id)
        .limit(n)
        .subquery()
    )
    rows = session.execute(
        select(Event.id, Event.title, Event.occurred_at, Event.event_type, Event.importance)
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
                    r.event_type,
                    f"importance {float(r.importance):.2f}" if r.importance is not None else "",
                )
                if x
            ),
        )
        for r in rows
    ]


def _reports(p: Principal, settings: Settings, q: str, n: int) -> list[SearchHit]:
    """File names under the report directories (kind = directory name). No file is opened."""
    from sova.worker import heartbeat as hb

    root = Path(hb.data_dir(settings)) / "reports"
    needle = q.lower()
    hits: list[tuple[str, str]] = []
    try:
        kinds = sorted(d for d in root.iterdir() if d.is_dir() and not d.is_symlink())
    except OSError:
        return []
    for directory in kinds:
        kind = directory.name
        if "*" not in p.report_kinds and kind not in p.report_kinds:
            continue
        try:
            names = sorted((f.stem for f in directory.glob("*.md") if f.is_file()), reverse=True)
        except OSError:
            continue
        hits += [(kind, name) for name in names if needle in f"{kind} {name}".lower()]
    return [_hit("report", f"{kind}/{name}", name, kind) for kind, name in hits[:n]]


def search(
    session: Session,
    p: Principal,
    settings: Settings,
    q: str,
    kinds: tuple[str, ...] | None = None,
    limit: int = DEFAULT_LIMIT,
) -> SearchOut:
    q = " ".join((q or "").split())[:MAX_QUERY]
    n = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    allowed = allowed_kinds(p)
    wanted = [k for k in allowed if kinds is None or k in kinds]
    out = SearchOut(q=q, groups=[], searched=wanted)
    if not q:
        return out
    for kind in wanted:
        if kind == "event" and len(q) < TRIGRAM_MIN:
            out.notes.append(f"events are searched from {TRIGRAM_MIN} characters")
            continue
        hits = {
            "instrument": lambda: _instruments(session, q, n),
            "strategy": lambda: _strategies(session, q, n),
            "agent": lambda: _agents(session, q, n),
            "job": lambda: _jobs(settings, q, n),
            "theme": lambda: _themes(session, q, n),
            "entity": lambda: _entities(session, q, n),
            "prediction": lambda: _predictions(session, q, n),
            "event": lambda: _events(session, q, n),
            "report": lambda: _reports(p, settings, q, n),
        }[kind]()
        if hits:
            out.groups.append(SearchGroup(kind=kind, hits=hits))
    return out
