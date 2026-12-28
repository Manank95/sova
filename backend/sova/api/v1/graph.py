"""The graph explorer: a bounded ego network around one event, entity, theme or call
(P5 plan §6.4). There is no "whole graph" view: from one start node the walk follows up to
three hops and stops at a node cap and an edge cap, with what it left out counted.

**What a link is.** Stored `edges` rows (event, entity and prediction endpoints; the nine
relations in `models.knowledge.EDGE_RELATIONS`) plus five links derived from other tables,
so themes and the plain "this headline names that entity" fact take part too:

| relation     | from -> to      | table                          | made by                     |
|--------------|-----------------|--------------------------------|-----------------------------|
| `mentions`   | event -> entity | `event_entities`               | code (the canonicalizer)    |
| `in_theme`   | event -> theme  | `theme_events` role current    | model (the theme map call)  |
| `antecedent` | event -> theme  | `theme_events` role antecedent | model (the theme analysis)  |
| `from_theme` | call -> theme   | `predictions.attrs.theme_id`   | code (at registration)      |
| `about`      | call -> entity  | `predictions.entity_id`        | code (at registration)      |

`created_by_kind = 'system'` means computed by code; anything else was inferred by a model,
and the dashboard draws the two differently. `prediction_evidence` is not read: every row
of it is also a stored `derived_from` edge (checked 2026-12-20: 1,392 of 1,392).

**Who sees what.** Events and entities need `news` (entities are what headlines name),
themes need `themes`, calls need `calls`; the start node's section is required (403), and
nodes of a type the caller cannot see are dropped with their links and counted in
`withheld`. Under a plan delay (`access.visible_before`) everything newer than the cutoff
is left out and NOT counted (a count would confirm that something newer exists): events
discovered later, themes created later (titled as of the cutoff, `calls.theme_titles`),
calls registered later, stored edges and theme memberships written later; an event's
triage importance follows the delay too (`news.seen_importance`). The injection flag
travels with an event's headline whatever the delay (`news.flagged`, lessons/0029).

**Duplicates.** `intelligence.embeddings.collapse_near_duplicates` folds a near-identical
event into an older one and writes a system `part_of` edge from the copy. By default the
copies and those edges are left out and the canonical event carries `duplicates`; asking
for a copy re-centres on its canonical event. `include_duplicates=true` shows them.

**Bounds and order.** At most `node_cap` (300) nodes and `edge_cap` (1,200) edges. Each hop
may add an equal share of the node budget still left, so a hub at hop 1 cannot use it all
before hop 2. Inside a hop, links are taken in a fixed order: edge weight (0.5 for a
derived link, which has none) times the far node's rank (an event's triage importance, 0.25
when it has none; 0.5 for entities, themes and calls, which carry no importance), then the
far node's time, newest first, then the link id. Before that, each busy node is read
only up to a per-node cap in SQL, by weight and recency (stored edges) or importance and
recency (events of an entity or theme), and `truncated.unread` counts what was not read.
A hop takes only the link that brings each new node in; a last pass adds the links among
the chosen nodes, strongest first, up to the edge cap (so the hops spend at most one edge per
node and hop 3 is not starved). The same request on the same
data gives the same graph.

Every label and rationale is fetched or model-written text, returned as a plain string and
capped (lessons/0002, 0029).
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import (
    Float,
    and_,
    any_,
    bindparam,
    case,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from sova.api.v1 import calls as call_views
from sova.api.v1 import news as news_views
from sova.api.v1 import search as search_views
from sova.api.v1 import wording
from sova.api.v1.access import NO_INTELLIGENCE, Principal, visible_before
from sova.api.v1.schemas import (
    ChainRef,
    GraphEdge,
    GraphNeighborhood,
    GraphNode,
    GraphRelationOut,
    GraphSearchGroup,
    GraphSearchOut,
    GraphTruncation,
    GraphWithheld,
    SearchHit,
)
from sova.models import (
    Agent,
    Edge,
    Entity,
    Event,
    EventEntity,
    Instrument,
    Prediction,
    Theme,
    ThemeEvent,
)
from sova.models.knowledge import EDGE_RELATIONS

NODE_TYPES = ("event", "entity", "theme", "prediction")
SECTION = {"event": "news", "entity": "news", "theme": "themes", "prediction": "calls"}
NODE_CAP = 300
EDGE_CAP = 1200
MIN_NODE_CAP = 10
MAX_HOPS = 3
DEFAULT_HOPS = 2
DUPLICATES_MAX_HOPS = 2
PER_ANCHOR_MIN = 12  # links read per busy node at least, whatever the frontier
LABEL_CAP = 240
RATIONALE_CAP = 400
DERIVED_WEIGHT = 0.5
RANK_DEFAULT = {"event": 0.25, "entity": 0.5, "theme": 0.5, "prediction": 0.5}
SEARCH_LIMIT = 8
HUB_MENTIONS = 1000  # an entity named by this many events is read by the ordered walk
CHAIN_MAX = 8  # steps followed up (or down) a chain of folded copies

Key = tuple[str, uuid.UUID]


@dataclass(frozen=True)
class Relation:
    key: str
    label: str
    origin: str
    computed: bool | None  # None: a stored relation, written by code or by a model


_STORED_LABELS = {
    "causes": "causes",
    "precedes": "precedes",
    "correlates": "moves with",
    "amplifies": "amplifies",
    "contradicts": "contradicts",
    "part_of": "is part of",
    "affects": "affects",
    "derived_from": "rests on",
    "links_to": "recalls",
}
STORED = tuple(Relation(key, _STORED_LABELS[key], "edges", None) for key in EDGE_RELATIONS)
DERIVED = (
    Relation("mentions", "names", "event_entities", True),
    Relation("in_theme", "is an event of", "theme_events", False),
    Relation("antecedent", "is a precedent of", "theme_events", False),
    Relation("from_theme", "was called in", "predictions.attrs.theme_id", True),
    Relation("about", "is about", "predictions.entity_id", True),
)
RELATIONS: dict[str, Relation] = {r.key: r for r in (*STORED, *DERIVED)}
_STORED_KEYS = {r.key for r in STORED}
_THEME_ROLES = {"current": "in_theme", "antecedent": "antecedent"}


def node_key(key: Key) -> str:
    return f"{key[0]}:{key[1]}"


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _clip(text: str | None, cap: int) -> tuple[str, bool]:
    text = text or ""
    return (text, False) if len(text) <= cap else (text[: cap - 1] + "…", True)


# ------------------------------------------------------------------------- the walk
@dataclass(frozen=True)
class Ctx:
    cutoff: datetime | None
    since: datetime | None
    until: datetime | None
    include_duplicates: bool


@dataclass
class Info:
    """A node the caller may see (section aside), with what the response says of it."""

    key: Key
    label: str
    label_truncated: bool
    rank: float
    importance: float | None = None
    time: datetime | None = None
    country: str | None = None
    kind: str | None = None
    status: str | None = None
    symbols: list[str] = field(default_factory=list)
    detail: str = ""
    duplicate_of: str | None = None
    flagged: bool = False
    in_range: bool = True  # inside since / until (always true for entities and themes)


@dataclass
class Link:
    id: str
    src: Key
    dst: Key
    relation: str
    origin: str
    created_by_kind: str
    weight: float | None = None
    created_by_id: str | None = None
    rationale: str | None = None
    provenance: str | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    created_at: datetime | None = None

    def other(self, key: Key) -> Key:
        return self.dst if self.src == key else self.src


def _by_type(keys: Iterable[Key]) -> dict[str, list[uuid.UUID]]:
    out: dict[str, list[uuid.UUID]] = defaultdict(list)
    for kind, ident in keys:
        out[kind].append(ident)
    return {kind: sorted(set(ids)) for kind, ids in out.items()}


# Written as SQL text, not bound parameters, so the expressions match the partial index
# `ix_events_graph_rank` (migration 0017) whatever plan a prepared statement gets.
NOT_COPY = text("NOT (events.attrs ? 'duplicate_of')")
IS_COPY = text("events.attrs ? 'duplicate_of'")  # the predicate of ix_events_duplicate_of
EVENT_TIME = literal_column("coalesce(events.occurred_at, events.discovered_at)")
EVENT_RANK = literal_column(f"coalesce(events.importance, {RANK_DEFAULT['event']})")


def _event_time():
    return EVENT_TIME


def _seen_importance_sql(cutoff: datetime | None):
    """`news.seen_importance` in SQL: a triage newer than the cutoff is not the caller's."""
    if cutoff is None:
        return Event.importance
    return case((Event.triaged_at > cutoff, None), else_=Event.importance)


def _event_rank(cutoff: datetime | None):
    """An event's rank in SQL, the same as `Info.rank`: its importance as the caller may
    see it, else RANK_DEFAULT. Live, it is the index's own expression."""
    if cutoff is None:
        return EVENT_RANK
    return func.coalesce(_seen_importance_sql(cutoff), literal_column(str(RANK_DEFAULT["event"])))


def _event_order(cutoff: datetime | None) -> tuple:
    return (_event_rank(cutoff).desc(), EVENT_TIME.desc(), Event.id)


def _event_filters(ctx: Ctx, *, dated: bool = True) -> list:
    clauses = []
    if ctx.cutoff is not None:
        clauses.append(Event.discovered_at <= ctx.cutoff)
    if not ctx.include_duplicates:
        clauses.append(NOT_COPY)
    if dated and ctx.since is not None:
        clauses.append(EVENT_TIME >= ctx.since)
    if dated and ctx.until is not None:
        clauses.append(EVENT_TIME <= ctx.until)
    return clauses


def _call_filters(ctx: Ctx) -> list:
    clauses = list(call_views.visible(ctx.cutoff))
    if ctx.since is not None:
        clauses.append(Prediction.registered_at >= ctx.since)
    if ctx.until is not None:
        clauses.append(Prediction.registered_at <= ctx.until)
    return clauses


def _capped(stmt, partition, order, cap: int):
    """Rows of `stmt` with at most `cap` per partition, in `order`, plus each partition's
    total: (row..., rn, total)."""
    ranked = stmt.add_columns(
        func.row_number().over(partition_by=partition, order_by=order).label("rn"),
        func.count().over(partition_by=partition).label("total"),
    ).subquery()
    return select(ranked).where(ranked.c.rn <= cap)


class Reader:
    """The SQL side of the walk: links touching a set of anchors, and node facts."""

    def __init__(self, session: Session, ctx: Ctx, wanted: set[str]):
        self.session = session
        self.ctx = ctx
        self.wanted = wanted

    # -------------------------------------------------------------------- links
    def links(
        self, anchors: set[Key], per_anchor: int, within: set[Key] | None = None
    ) -> tuple[list[Link], int]:
        """Links with one end in `anchors` (and, when `within` is given, the other end in
        it too). The second value counts links not read because of `per_anchor`."""
        out: dict[str, Link] = {}
        unread = 0
        by_type = _by_type(anchors)
        inside = _by_type(within) if within is not None else None
        for reader in (
            self._stored,
            self._mentions,
            self._themes,
            self._from_theme,
            self._about,
        ):
            found, missed = reader(by_type, per_anchor, inside)
            unread += missed
            for link in found:
                out.setdefault(link.id, link)
        return list(out.values()), unread

    def _stored_filters(self) -> list:
        base = [Edge.relation.in_(sorted(self.wanted & _STORED_KEYS))]
        if self.ctx.cutoff is not None:
            base.append(Edge.created_at <= self.ctx.cutoff)
        if self.ctx.since is not None:
            base.append(or_(Edge.valid_to.is_(None), Edge.valid_to >= self.ctx.since))
        if self.ctx.until is not None:
            base.append(or_(Edge.valid_from.is_(None), Edge.valid_from <= self.ctx.until))
        if not self.ctx.include_duplicates:
            # The duplicate collapse's own edges (copy -> canonical): the copies are hidden.
            base.append(
                ~and_(
                    Edge.relation == "part_of",
                    Edge.src_type == "event",
                    Edge.dst_type == "event",
                    Edge.created_by_kind == "system",
                )
            )
        return base

    def _far_visible(self, f_type, f_id):
        """The far end of a stored edge is a node the walk could show (`Reader.nodes`, in
        SQL): an event inside the delay and the dates and not a folded copy (unless asked),
        an entity inside the delay, a live call inside the delay and the dates. So a busy
        node's cap is spent on links that can be drawn, and "not read" counts only those."""
        entity = [Entity.id == f_id]
        if self.ctx.cutoff is not None:
            entity.append(Entity.created_at <= self.ctx.cutoff)
        return or_(
            and_(f_type == "event", exists().where(Event.id == f_id, *_event_filters(self.ctx))),
            and_(f_type == "entity", exists().where(*entity)),
            and_(
                f_type == "prediction",
                exists().where(Prediction.id == f_id, *_call_filters(self.ctx)),
            ),
        )

    def _edge_links(self, *where) -> list[Link]:
        """Stored edges as links, read as columns, structure only: the text and the dates
        are read for the edges that are kept (`fill_edges`). Converting a hub's thousands
        of rows costs more than the query."""
        stmt = select(
            Edge.id,
            Edge.src_type,
            Edge.src_id,
            Edge.dst_type,
            Edge.dst_id,
            Edge.relation,
            Edge.weight.cast(Float).label("weight"),
            Edge.created_by_kind,
        ).where(*where)
        return [
            Link(
                id=str(e.id),
                src=(e.src_type, e.src_id),
                dst=(e.dst_type, e.dst_id),
                relation=e.relation,
                origin="edges",
                created_by_kind=e.created_by_kind,
                weight=e.weight,
            )
            for e in self.session.execute(stmt)
        ]

    def fill_edges(self, links: list[Link]) -> None:
        """Rationale, provenance, maker, validity and time of the stored edges kept."""
        ids = [uuid.UUID(link.id) for link in links if link.origin == "edges"]
        if not ids:
            return
        stmt = select(
            Edge.id,
            Edge.created_by_id,
            Edge.rationale,
            Edge.evidence["provenance"].astext.label("provenance"),
            Edge.valid_from,
            Edge.valid_to,
            Edge.created_at,
        ).where(_any(Edge.id, ids))
        found = {str(e.id): e for e in self.session.execute(stmt)}
        for link in links:
            e = found.get(link.id)
            if e is not None:
                link.created_by_id = e.created_by_id
                link.rationale = e.rationale
                link.provenance = e.provenance
                link.valid_from, link.valid_to, link.created_at = (
                    e.valid_from,
                    e.valid_to,
                    e.created_at,
                )

    def _stored(self, by_type, cap, inside) -> tuple[list[Link], int]:
        types = [t for t in ("event", "entity", "prediction") if t in by_type]
        if not self.wanted & _STORED_KEYS or not types:
            return [], 0
        base = self._stored_filters()

        def side(a_type, a_id, f_type, f_id, *more):
            cond = or_(*[and_(a_type == t, _any(a_id, by_type[t])) for t in types])
            where = [cond, *base, self._far_visible(f_type, f_id), *more]
            if inside is not None:
                where.append(
                    or_(*[and_(f_type == t, _any(f_id, ids)) for t, ids in inside.items()])
                    if inside
                    else literal(False)
                )
            return select(
                Edge.id,
                a_type.label("a_type"),
                a_id.label("a_id"),
                Edge.weight,
                Edge.created_at,
            ).where(*where)

        both = union_all(
            side(Edge.src_type, Edge.src_id, Edge.dst_type, Edge.dst_id),
            # An edge from a node to itself is one link: the first side has it already.
            side(
                Edge.dst_type,
                Edge.dst_id,
                Edge.src_type,
                Edge.src_id,
                or_(Edge.src_type != Edge.dst_type, Edge.src_id != Edge.dst_id),
            ),
        ).subquery()
        ranked = _capped(
            select(both.c.id, both.c.a_type, both.c.a_id),
            (both.c.a_type, both.c.a_id),
            (both.c.weight.desc(), both.c.created_at.desc(), both.c.id),
            cap,
        )
        rows = self.session.execute(ranked).all()
        unread = _unread(rows)
        ids = sorted({r.id for r in rows})
        return (self._edge_links(_any(Edge.id, ids)) if ids else []), unread

    def closure(self, keys: set[Key]) -> list[Link]:
        """Every link with both ends in `keys`, read from the cheap side of each table (the
        event of a mention, the event of a membership, the call of a call's link)."""
        by_type = _by_type(keys)
        events = by_type.get("event", [])
        entities = by_type.get("entity", [])
        themes = by_type.get("theme", [])
        calls = by_type.get("prediction", [])
        out: list[Link] = []
        types = [t for t in ("event", "entity", "prediction") if t in by_type]
        if self.wanted & _STORED_KEYS and types:
            src = or_(*[and_(Edge.src_type == t, _any(Edge.src_id, by_type[t])) for t in types])
            dst = or_(*[and_(Edge.dst_type == t, _any(Edge.dst_id, by_type[t])) for t in types])
            out += self._edge_links(src, dst, *self._stored_filters())
        if "mentions" in self.wanted and events and entities:
            out += self._mentions({"event": events}, len(keys), {"entity": entities})[0]
        if any(r in self.wanted for r in _THEME_ROLES.values()) and events and themes:
            out += self._themes({"event": events}, len(keys), {"theme": themes})[0]
        if "from_theme" in self.wanted and calls and themes:
            out += self._from_theme({"prediction": calls}, len(keys), {"theme": themes})[0]
        if "about" in self.wanted and calls and entities:
            out += self._about({"prediction": calls}, len(keys), {"entity": entities})[0]
        return out

    def _mentions(self, by_type, cap, inside) -> tuple[list[Link], int]:
        if "mentions" not in self.wanted:
            return [], 0
        found: set[tuple[uuid.UUID, uuid.UUID]] = set()
        unread = 0
        if "event" in by_type and (inside is None or "entity" in inside):
            stmt = select(EventEntity.event_id, EventEntity.entity_id).where(
                _any(EventEntity.event_id, by_type["event"])
            )
            if inside is not None:
                stmt = stmt.where(_any(EventEntity.entity_id, inside["entity"]))
            found |= {(r.event_id, r.entity_id) for r in self.session.execute(stmt)}
        if "entity" in by_type and (inside is None or "event" in inside):
            anchors = by_type["entity"]
            # Distinct events naming each entity, from the index alone: it picks the access
            # path (a hub is walked, the rest joined) and is the start of a hub's total.
            raw = {
                key: int(n)
                for key, n in self.session.execute(
                    select(EventEntity.entity_id, func.count(func.distinct(EventEntity.event_id)))
                    .where(_any(EventEntity.entity_id, anchors))
                    .group_by(EventEntity.entity_id)
                )
            }
            hubs = [a for a in anchors if raw.get(a, 0) >= HUB_MENTIONS]
            rest = [a for a in anchors if 0 < raw.get(a, 0) < HUB_MENTIONS]
            read: dict[uuid.UUID, int] = defaultdict(int)
            walked = self._mention_walk(hubs, cap, inside)
            joined, totals = self._mention_join(rest, cap, inside)
            for event_id, entity_id in walked + joined:
                found.add((event_id, entity_id))
                read[entity_id] += 1
            # What was not read counts only events the caller could be shown: inside the
            # delay, not a folded copy, inside the dates (lessons/0027: a count is data too).
            # An entity that gave fewer than `cap` was read whole.
            full = [a for a in hubs if read[a] >= cap] if inside is None else []
            totals.update(self._mention_totals(full, raw))
            unread += sum(max(0, totals.get(a, read[a]) - read[a]) for a in hubs + rest)
        return [
            Link(
                id=f"mentions:{event_id}:{entity_id}",
                src=("event", event_id),
                dst=("entity", entity_id),
                relation="mentions",
                origin="event_entities",
                created_by_kind="system",
                created_by_id="ingestion.canonicalizer",
            )
            for event_id, entity_id in sorted(found)
        ], unread

    def _mention_walk(self, anchors, cap, inside) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """The top events of each busy entity: walk events in rank order (the index
        `ix_events_graph_rank`) and keep those that name it, until `cap`. For an entity
        named by thousands of events this reads a few hundred index rows instead of joining
        all of them. One query per entity, its id written into the SQL: with a parameter
        (or `unnest`) the planner only knows the average entity and joins everything."""
        out = []
        for anchor in anchors:
            entity = bindparam(None, anchor, type_=EventEntity.entity_id.type, literal_execute=True)
            names = exists().where(
                EventEntity.event_id == Event.id, EventEntity.entity_id == entity
            )
            stmt = select(Event.id).where(names, *_event_filters(self.ctx))
            if inside is not None:
                stmt = stmt.where(_any(Event.id, inside["event"]))
            stmt = stmt.order_by(*_event_order(self.ctx.cutoff)).limit(cap)
            out += [(event_id, anchor) for event_id in self.session.execute(stmt).scalars()]
        return out

    def _mention_join(
        self, anchors, cap, inside
    ) -> tuple[list[tuple[uuid.UUID, uuid.UUID]], dict[uuid.UUID, int]]:
        """The same for entities named by few events: join them all, rank, cut per entity.
        Also each entity's total over the same filtered join."""
        if not anchors:
            return [], {}
        pairs = (
            select(EventEntity.event_id, EventEntity.entity_id)
            .where(_any(EventEntity.entity_id, anchors))
            .distinct()
            .subquery()
        )
        stmt = (
            select(pairs.c.event_id, pairs.c.entity_id)
            .join(Event, Event.id == pairs.c.event_id)
            .where(*_event_filters(self.ctx))
        )
        if inside is not None:
            stmt = stmt.where(_any(pairs.c.event_id, inside["event"]))
        rows = self.session.execute(
            _capped(stmt, pairs.c.entity_id, _event_order(self.ctx.cutoff), cap)
        ).all()
        # The window's total is over the same filtered join: exactly what could be shown.
        totals = {r.entity_id: int(r.total) for r in rows}
        return [(r.event_id, r.entity_id) for r in rows], totals

    def _mention_totals(self, anchors, raw: dict[uuid.UUID, int]) -> dict[uuid.UUID, int]:
        """Events naming each entity that pass the walk's filters (`_event_filters`). With
        dates, the filtered join. Without, every distinct event naming it less those the
        caller cannot be shown (folded copies, events found after the delay's cutoff): the
        excluded few are found from their side, not by joining all of a hub's mentions."""
        if not anchors:
            return {}
        per_entity = (EventEntity.entity_id, func.count(func.distinct(EventEntity.event_id)))
        if self.ctx.since is not None or self.ctx.until is not None:
            return dict(
                self.session.execute(
                    select(*per_entity)
                    .join(Event, Event.id == EventEntity.event_id)
                    .where(_any(EventEntity.entity_id, anchors), *_event_filters(self.ctx))
                    .group_by(EventEntity.entity_id)
                ).all()
            )
        hidden = []
        if not self.ctx.include_duplicates:
            hidden.append(IS_COPY)
        if self.ctx.cutoff is not None:
            hidden.append(Event.discovered_at > self.ctx.cutoff)
        excluded: dict[uuid.UUID, int] = {}
        if hidden:
            excluded = dict(
                self.session.execute(
                    select(*per_entity)
                    .join(Event, Event.id == EventEntity.event_id)
                    .where(_any(EventEntity.entity_id, anchors), or_(*hidden))
                    .group_by(EventEntity.entity_id)
                ).all()
            )
        return {a: int(raw.get(a, 0)) - int(excluded.get(a, 0)) for a in anchors}

    def _themes(self, by_type, cap, inside) -> tuple[list[Link], int]:
        roles = [role for role, rel in _THEME_ROLES.items() if rel in self.wanted]
        if not roles:
            return [], 0
        from sova.intelligence.themes import THEME_AGENT_KEY

        base = [ThemeEvent.role.in_(roles)]
        if self.ctx.cutoff is not None:
            base.append(ThemeEvent.created_at <= self.ctx.cutoff)
        rows: list = []
        unread = 0
        if "event" in by_type and (inside is None or "theme" in inside):
            stmt = select(ThemeEvent).where(_any(ThemeEvent.event_id, by_type["event"]), *base)
            if inside is not None:
                stmt = stmt.where(_any(ThemeEvent.theme_id, inside["theme"]))
            rows += list(self.session.execute(stmt).scalars())
        if "theme" in by_type and (inside is None or "event" in inside):
            stmt = (
                select(ThemeEvent.id)
                .join(Event, Event.id == ThemeEvent.event_id)
                .where(
                    _any(ThemeEvent.theme_id, by_type["theme"]), *base, *_event_filters(self.ctx)
                )
            )
            if inside is not None:
                stmt = stmt.where(_any(ThemeEvent.event_id, inside["event"]))
            stmt = stmt.add_columns(ThemeEvent.theme_id)
            capped = self.session.execute(
                _capped(
                    stmt,
                    ThemeEvent.theme_id,
                    (ThemeEvent.role.desc(), *_event_order(self.ctx.cutoff)),
                    cap,
                )
            ).all()
            unread += _unread(capped, key=lambda r: r.theme_id)
            ids = [r.id for r in capped]
            if ids:
                rows += list(
                    self.session.execute(
                        select(ThemeEvent).where(_any(ThemeEvent.id, ids))
                    ).scalars()
                )
        seen: dict[str, Link] = {}
        for te in rows:
            link = Link(
                id=f"theme:{te.id}",
                src=("event", te.event_id),
                dst=("theme", te.theme_id),
                relation=_THEME_ROLES[te.role],
                origin="theme_events",
                created_by_kind="agent",
                created_by_id=THEME_AGENT_KEY,
                rationale=te.note,
                created_at=te.created_at,
            )
            seen.setdefault(link.id, link)
        return list(seen.values()), unread

    def _from_theme(self, by_type, cap, inside) -> tuple[list[Link], int]:
        if "from_theme" not in self.wanted:
            return [], 0
        theme_id = Prediction.attrs["theme_id"].astext
        found: set[tuple[uuid.UUID, uuid.UUID]] = set()
        unread = 0
        if "prediction" in by_type and (inside is None or "theme" in inside):
            stmt = select(Prediction.id, theme_id.label("theme_id")).where(
                _any(Prediction.id, by_type["prediction"]), Prediction.attrs.has_key("theme_id")
            )
            for r in self.session.execute(stmt):
                tid = _uuid(r.theme_id)
                if tid and (inside is None or tid in inside["theme"]):
                    found.add((r.id, tid))
        if "theme" in by_type and (inside is None or "prediction" in inside):
            stmt = select(Prediction.id, theme_id.label("theme_id")).where(
                _any(theme_id, [str(t) for t in by_type["theme"]]), *_call_filters(self.ctx)
            )
            if inside is not None:
                stmt = stmt.where(_any(Prediction.id, inside["prediction"]))
            rows = self.session.execute(
                _capped(stmt, theme_id, (Prediction.registered_at.desc(), Prediction.id), cap)
            ).all()
            unread += _unread(rows, key=lambda r: r.theme_id)
            found |= {(r.id, tid) for r in rows if (tid := _uuid(r.theme_id))}
        return [
            Link(
                id=f"from_theme:{pid}",
                src=("prediction", pid),
                dst=("theme", tid),
                relation="from_theme",
                origin="predictions.attrs.theme_id",
                created_by_kind="system",
                created_by_id="registration",
            )
            for pid, tid in sorted(found)
        ], unread

    def _about(self, by_type, cap, inside) -> tuple[list[Link], int]:
        if "about" not in self.wanted:
            return [], 0
        found: set[tuple[uuid.UUID, uuid.UUID]] = set()
        unread = 0
        if "prediction" in by_type and (inside is None or "entity" in inside):
            stmt = select(Prediction.id, Prediction.entity_id).where(
                _any(Prediction.id, by_type["prediction"]), Prediction.entity_id.is_not(None)
            )
            if inside is not None:
                stmt = stmt.where(_any(Prediction.entity_id, inside["entity"]))
            found |= {(r.id, r.entity_id) for r in self.session.execute(stmt)}
        if "entity" in by_type and (inside is None or "prediction" in inside):
            stmt = select(Prediction.id, Prediction.entity_id).where(
                _any(Prediction.entity_id, by_type["entity"]), *_call_filters(self.ctx)
            )
            if inside is not None:
                stmt = stmt.where(_any(Prediction.id, inside["prediction"]))
            rows = self.session.execute(
                _capped(
                    stmt,
                    Prediction.entity_id,
                    (Prediction.registered_at.desc(), Prediction.id),
                    cap,
                )
            ).all()
            unread += _unread(rows, key=lambda r: r.entity_id)
            found |= {(r.id, r.entity_id) for r in rows}
        return [
            Link(
                id=f"about:{pid}",
                src=("prediction", pid),
                dst=("entity", eid),
                relation="about",
                origin="predictions.entity_id",
                created_by_kind="system",
                created_by_id="registration",
            )
            for pid, eid in sorted(found)
        ], unread

    # -------------------------------------------------------------------- nodes
    def nodes(self, keys: Iterable[Key], *, dated: bool = True) -> dict[Key, Info]:
        """Facts of the nodes in `keys` that exist and are inside the caller's delay (and,
        for events, are not folded copies unless asked). `dated`: also apply since/until
        to events and calls (not to the start node)."""
        by_type = _by_type(keys)
        out: dict[Key, Info] = {}
        if "event" in by_type:
            out.update(self._events(by_type["event"], dated))
        if "entity" in by_type:
            out.update(self._entities(by_type["entity"]))
        if "theme" in by_type:
            out.update(self._theme_nodes(by_type["theme"]))
        if "prediction" in by_type:
            out.update(self._calls(by_type["prediction"], dated))
        return out

    def _events(self, ids, dated: bool, *, copies: bool | None = None) -> dict[Key, Info]:
        cutoff = self.ctx.cutoff
        stmt = select(
            Event.id,
            Event.title,
            Event.occurred_at,
            Event.discovered_at,
            Event.importance,
            Event.triaged_at,
            Event.event_type,
            Event.attrs["duplicate_of"].astext.label("duplicate_of"),
            Event.attrs["injection_flag"].label("injection_flag"),
            Event.attrs["rule_event_type"].astext.label("rule_event_type"),
            Event.geo["country"].astext.label("country"),
        ).where(_any(Event.id, ids))
        if cutoff is not None:
            stmt = stmt.where(Event.discovered_at <= cutoff)
        keep_copies = self.ctx.include_duplicates if copies is None else copies
        if not keep_copies:
            stmt = stmt.where(~Event.attrs.has_key("duplicate_of"))
        out = {}
        for r in self.session.execute(stmt):
            when = r.occurred_at or r.discovered_at
            in_range = not (
                (self.ctx.since is not None and when < self.ctx.since)
                or (self.ctx.until is not None and when > self.ctx.until)
            )
            if dated and not in_range:
                continue
            importance = news_views.seen_importance(r, cutoff)
            hidden_triage = cutoff is not None and r.triaged_at and r.triaged_at > cutoff
            kind = (r.rule_event_type or r.event_type) if hidden_triage else r.event_type
            label, cut = _clip(r.title, LABEL_CAP)
            out[("event", r.id)] = Info(
                key=("event", r.id),
                label=label,
                label_truncated=cut,
                rank=importance if importance is not None else RANK_DEFAULT["event"],
                importance=importance,
                time=when,
                country=(r.country or None),
                kind=kind,
                detail=" · ".join(
                    x
                    for x in (
                        kind,
                        f"{when:%Y-%m-%d}" if when else "",
                        f"importance {importance:.2f}" if importance is not None else "untriaged",
                        f"in {r.country}" if r.country else "",
                    )
                    if x
                ),
                duplicate_of=r.duplicate_of,
                flagged=bool(r.injection_flag),
                in_range=in_range,
            )
        # A folded copy was never triaged itself: its headline is its canonical event's,
        # nearly word for word, so it carries that event's flag.
        copies = [k[1] for k, info in out.items() if info.duplicate_of and not info.flagged]
        for ident in self.inherited_flags(copies):
            out[("event", ident)].flagged = True
        return out

    def inherited_flags(self, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        """The events in `ids` that are folded copies of a flagged event, following
        `duplicate_of` up at most CHAIN_MAX steps. Unconditional, like `news.flagged`: the
        warning does not wait for a plan's delay."""
        lead: dict[uuid.UUID, set[uuid.UUID]] = {i: {i} for i in ids}
        flagged: set[uuid.UUID] = set()
        for _ in range(CHAIN_MAX + 1):
            if not lead:
                break
            stmt = select(
                Event.id,
                Event.attrs["duplicate_of"].astext.label("duplicate_of"),
                Event.attrs["injection_flag"].label("injection_flag"),
            ).where(_any(Event.id, sorted(lead)))
            above: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
            for r in self.session.execute(stmt):
                if r.injection_flag:
                    flagged |= lead[r.id]
                elif (parent := _uuid(r.duplicate_of)) is not None:
                    above[parent] |= lead[r.id]
            lead = above
        return flagged

    def _entities(self, ids) -> dict[Key, Info]:
        stmt = select(Entity.id, Entity.name, Entity.kind, Entity.canonical).where(
            _any(Entity.id, ids)
        )
        if self.ctx.cutoff is not None:
            stmt = stmt.where(Entity.created_at <= self.ctx.cutoff)
        out = {}
        for r in self.session.execute(stmt):
            canonical = r.canonical or {}
            symbols = [str(s) for s in canonical.get("symbols") or [] if s][:8]
            if canonical.get("ticker"):
                symbols = [str(canonical["ticker"]), *symbols]
            country = str(canonical.get("iso2") or "") or None if r.kind == "country" else None
            label, cut = _clip(r.name, LABEL_CAP)
            out[("entity", r.id)] = Info(
                key=("entity", r.id),
                label=label,
                label_truncated=cut,
                rank=RANK_DEFAULT["entity"],
                country=country,
                kind=r.kind,
                symbols=symbols,
                detail=" · ".join(x for x in (r.kind, country or "", ", ".join(symbols)) if x),
            )
        return out

    def _theme_nodes(self, ids) -> dict[Key, Info]:
        cutoff = self.ctx.cutoff
        stmt = select(
            Theme.id,
            Theme.title,
            Theme.status,
            Theme.stage,
            Theme.first_seen_at,
            Theme.last_analysed_at,
        ).where(_any(Theme.id, ids))
        if cutoff is not None:
            stmt = stmt.where(Theme.created_at <= cutoff)
        rows = self.session.execute(stmt).all()
        titles = call_views.theme_titles(
            self.session, [(r.id, r.title, r.last_analysed_at) for r in rows], cutoff
        )
        out = {}
        for r in rows:
            withheld = cutoff is not None and r.last_analysed_at and r.last_analysed_at > cutoff
            stage = None if withheld else r.stage
            label, cut = _clip(titles[r.id], LABEL_CAP)
            out[("theme", r.id)] = Info(
                key=("theme", r.id),
                label=label,
                label_truncated=cut,
                rank=RANK_DEFAULT["theme"],
                time=r.first_seen_at,
                kind=r.status,
                status=stage,
                detail=" · ".join(
                    x
                    for x in (
                        f"T-{str(r.id)[:8]}",
                        r.status,
                        stage or "",
                        f"since {r.first_seen_at:%Y-%m-%d}",
                    )
                    if x
                ),
            )
        return out

    def _calls(self, ids, dated: bool) -> dict[Key, Info]:
        cutoff = self.ctx.cutoff
        stmt = (
            select(Prediction, Instrument.symbol, Agent.key)
            .outerjoin(Instrument, Instrument.id == Prediction.instrument_id)
            .outerjoin(Agent, Agent.id == Prediction.agent_id)
            .where(_any(Prediction.id, ids), *call_views.visible(cutoff))
        )
        out = {}
        for pred, symbol, agent in self.session.execute(stmt):
            when = pred.registered_at
            in_range = not (
                (self.ctx.since is not None and when < self.ctx.since)
                or (self.ctx.until is not None and when > self.ctx.until)
            )
            if dated and not in_range:
                continue
            status = call_views.seen_status(pred, cutoff)
            stated = wording.chance(str(pred.confidence))
            label = f"{symbol or pred.market or '?'} {pred.direction}, {stated}"
            out[("prediction", pred.id)] = Info(
                key=("prediction", pred.id),
                label=label,
                label_truncated=False,
                rank=RANK_DEFAULT["prediction"],
                time=when,
                kind=pred.direction,
                status=status,
                symbols=[symbol] if symbol else [],
                detail=" · ".join(
                    x
                    for x in (
                        agent or "",
                        status,
                        f"registered {when:%Y-%m-%d}",
                        f"horizon {pred.horizon_end:%Y-%m-%d}",
                    )
                    if x
                ),
                in_range=in_range,
            )
        return out

    def duplicates(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        """canonical event id -> the folded copies under it the caller may see: its own
        copies and the copies of those (a copy can be folded into an event that was folded
        later), at most CHAIN_MAX levels down."""
        of = Event.attrs["duplicate_of"].astext
        root_of: dict[str, uuid.UUID] = {str(i): i for i in ids}
        counts: dict[uuid.UUID, int] = defaultdict(int)
        level = sorted(root_of)
        for _ in range(CHAIN_MAX):
            if not level:
                break
            stmt = select(Event.id, of).where(Event.attrs.has_key("duplicate_of"), _any(of, level))
            if self.ctx.cutoff is not None:
                stmt = stmt.where(Event.discovered_at <= self.ctx.cutoff)
            level = []
            for copy_id, parent in self.session.execute(stmt):
                key = str(copy_id)
                if key in root_of or parent not in root_of:
                    continue
                root_of[key] = root_of[parent]
                counts[root_of[parent]] += 1
                level.append(key)
            level.sort()
        return dict(counts)


def _any(column, values):
    """`column = ANY(:values)` with ONE array parameter of the column's type. `in_()`
    expands a list into a parameter per value, and psycopg spends longer splitting a query
    with thousands of them than Postgres spends running it."""
    return column == any_(bindparam(None, list(values), type_=ARRAY(column.type)))


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _unread(rows, key=lambda r: (r.a_type, r.a_id)) -> int:
    """Links each partition had beyond what was read (`total - read`)."""
    read: dict[Any, int] = defaultdict(int)
    total: dict[Any, int] = {}
    for r in rows:
        k = key(r)
        read[k] += 1
        total[k] = int(r.total)
    return sum(total[k] - read[k] for k in total)


# ------------------------------------------------------------------------ the API
def _parse_relations(raw: str | None) -> list[str]:
    if not raw:
        return list(RELATIONS)
    wanted = [r.strip() for r in raw.split(",") if r.strip()]
    unknown = [r for r in wanted if r not in RELATIONS]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown relation {', '.join(unknown[:5])}; known: {', '.join(RELATIONS)}",
        )
    return [r for r in RELATIONS if r in wanted]


def require(p: Principal, section: str) -> None:
    """403 for a section the caller cannot see, in `access.require_section`'s words: not
    granted, or granted on a plan without intelligence."""
    if not p.can_see(section):
        granted = section in p.sections
        raise HTTPException(
            status_code=403,
            detail=NO_INTELLIGENCE if granted else f"section '{section}' is not granted",
        )


def _start(reader: Reader, p: Principal, kind: str, raw_id: str) -> tuple[Info, str | None]:
    if kind not in NODE_TYPES:
        raise HTTPException(status_code=422, detail=f"type must be one of {', '.join(NODE_TYPES)}")
    require(p, SECTION[kind])
    ident = _uuid(raw_id)
    if ident is None:
        raise HTTPException(status_code=400, detail="id must be a UUID")
    if kind == "event":
        # The start event is read whether or not it is a folded copy; a copy re-centres on
        # its canonical event unless copies were asked for. The event a copy was folded
        # into may have been folded itself later: follow the chain to the first event
        # that is not a copy.
        found = reader._events([ident], dated=False, copies=True).get(("event", ident))
        if found is not None and found.duplicate_of and not reader.ctx.include_duplicates:
            again: Info | None = found
            for _ in range(CHAIN_MAX):
                above = _uuid(again.duplicate_of)
                again = (
                    reader._events([above], dated=False, copies=True).get(("event", above))
                    if above
                    else None
                )
                if again is None or not again.duplicate_of:
                    break
            if again is not None and not again.duplicate_of:
                return again, node_key(("event", ident))
            found = None
    else:
        found = reader.nodes([(kind, ident)], dated=False).get((kind, ident))
    if found is None:
        # Never a 403 for a node newer than the delay: its existence is not confirmed.
        raise HTTPException(status_code=404, detail=f"no such {kind} visible to this user")
    return found, None


def neighborhood(
    session: Session,
    p: Principal,
    kind: str,
    raw_id: str,
    *,
    hops: int = DEFAULT_HOPS,
    relations: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    include_duplicates: bool = False,
    limit: int = NODE_CAP,
    now: datetime | None = None,
) -> GraphNeighborhood:
    hops = max(1, min(int(hops), MAX_HOPS))
    notes: list[str] = []
    if include_duplicates and hops > DUPLICATES_MAX_HOPS:
        # Folded copies multiply the events of every busy node: three hops of them is slow
        # (up to half a second) and mostly the same stories again.
        hops = DUPLICATES_MAX_HOPS
        notes.append(f"With folded copies shown the walk stops at {DUPLICATES_MAX_HOPS} hops.")
    node_cap = max(MIN_NODE_CAP, min(int(limit or NODE_CAP), NODE_CAP))
    edge_cap = min(EDGE_CAP, node_cap * 4)
    cutoff = visible_before(p, now)
    since, until = news_views._aware(since), news_views._aware(until)
    if since and until and since > until:
        raise HTTPException(status_code=422, detail="since is after until")
    wanted = _parse_relations(relations)
    ctx = Ctx(cutoff, since, until, include_duplicates)
    reader = Reader(session, ctx, set(wanted))
    start, resolved_from = _start(reader, p, kind, raw_id)

    nodes: dict[Key, Info] = {start.key: start}
    hop_of: dict[Key, int] = {start.key: 0}
    added: dict[str, Link] = {}
    seen_links: set[str] = set()
    seen_far: set[Key] = set()
    hidden: set[Key] = set()
    hidden_links: set[str] = set()
    unread = 0
    known: dict[Key, Info | None] = {start.key: start}

    def facts(keys: set[Key]) -> None:
        missing = {k for k in keys if k not in known}
        if missing:
            found = reader.nodes(missing)
            for k in missing:
                known[k] = found.get(k)

    def consider(links: list[Link], hop: int | None, share: int) -> None:
        """Take links in rank order. A hop takes only the link that brings each new node in
        (at most `share` of them); links among nodes already chosen wait for the closing
        pass (`hop` None), which reads them all. So the hops spend at most one edge per node
        and hop 3 is never starved by the dense links among hop 1's nodes."""
        nonlocal unread
        facts({end for link in links for end in (link.src, link.dst)})
        ranked = []
        for link in links:
            ends = (link.src, link.dst)
            if any(not p.can_see(SECTION[end[0]]) for end in ends):
                if all(known.get(end) is not None for end in ends):
                    hidden.update(end for end in ends if not p.can_see(SECTION[end[0]]))
                    hidden_links.add(link.id)
                continue
            if any(known.get(end) is None for end in ends):
                continue  # newer than the delay, a folded copy, outside the dates, or gone
            far = next((end for end in ends if end not in nodes), None)
            far_info = known[far] if far is not None else None
            weight = link.weight if link.weight is not None else DERIVED_WEIGHT
            score = weight * (far_info.rank if far_info else 1.0)
            when = far_info.time.timestamp() if far_info and far_info.time else float("-inf")
            ranked.append((-score, -when, link.id, link, far))
            seen_links.add(link.id)
            if far is not None:
                seen_far.add(far)
        ranked.sort(key=lambda row: row[:3])
        new = 0
        for *_, link, far in ranked:
            if link.id in added or len(added) >= edge_cap:
                continue
            if hop is not None:
                if far is None or far in nodes or new >= share or len(nodes) >= node_cap:
                    continue  # among chosen nodes (the closing pass), or no room
                nodes[far] = known[far]  # type: ignore[assignment]
                hop_of[far] = hop
                new += 1
            elif far is not None and far not in nodes:
                continue
            added[link.id] = link

    frontier: set[Key] = {start.key}
    for hop in range(1, hops + 1):
        if not frontier or len(nodes) >= node_cap:
            break
        left = node_cap - len(nodes)
        share = math.ceil(left / (hops - hop + 1))
        per_anchor = max(PER_ANCHOR_MIN, min(node_cap, math.ceil(2 * share / len(frontier))))
        before = set(nodes)
        links, missed = reader.links(frontier, per_anchor)
        unread += missed
        consider(links, hop, share)
        frontier = set(nodes) - before
    # The links among the chosen nodes that no hop read (two nodes of the last hop, or a
    # node reached after the hop that could have linked it).
    if len(nodes) > 1 and len(added) < edge_cap:
        consider(reader.closure(set(nodes)), None, 0)

    # A node's hop is its distance from the start over the links returned: the closing
    # pass can add a shorter way to a node than the link that brought it in.
    near: dict[Key, list[Key]] = defaultdict(list)
    for link in added.values():
        near[link.src].append(link.dst)
        near[link.dst].append(link.src)
    distance: dict[Key, int] = {start.key: 0}
    queue = deque([start.key])
    while queue:
        at = queue.popleft()
        for other in near[at]:
            if other not in distance:
                distance[other] = distance[at] + 1
                queue.append(other)
    hop_of.update(distance)

    reader.fill_edges(list(added.values()))
    folded = (
        reader.duplicates([k[1] for k in nodes if k[0] == "event"])
        if not include_duplicates
        else {}
    )
    degree: dict[Key, int] = defaultdict(int)
    for link in added.values():
        degree[link.src] += 1
        degree[link.dst] += 1
    order = sorted(
        nodes.values(),
        key=lambda n: (
            hop_of[n.key],
            -n.rank,
            -(n.time.timestamp() if n.time else float("-inf")),
            node_key(n.key),
        ),
    )
    counts: dict[str, int] = defaultdict(int)
    for link in added.values():
        counts[link.relation] += 1
    withheld_types: dict[str, int] = defaultdict(int)
    for key in hidden:
        withheld_types[key[0]] += 1
    if resolved_from:
        notes.append(
            "The event asked for is a near-identical copy folded into an older event; the graph "
            "starts from that event. Show folded copies to start from the copy itself."
        )
    if since or until:
        notes.append("The dates limit events and calls; entities and themes are not dated.")
    return GraphNeighborhood(
        start=node_key(start.key),
        start_resolved_from=resolved_from,
        hops=hops,
        relations=wanted,
        since=since,
        until=until,
        include_duplicates=include_duplicates,
        nodes=[_node_out(n, hop_of[n.key], degree[n.key], folded.get(n.key[1], 0)) for n in order],
        edges=[
            _edge_out(link, nodes[link.src].flagged or nodes[link.dst].flagged)
            for link in added.values()
        ],
        relation_catalog=[
            GraphRelationOut(
                key=r.key, label=r.label, origin=r.origin, computed=r.computed, count=counts[r.key]
            )
            for r in RELATIONS.values()
        ],
        node_cap=node_cap,
        edge_cap=edge_cap,
        truncated=GraphTruncation(
            nodes=len(seen_far - set(nodes)),
            edges=len(seen_links - set(added)),
            unread=unread,
        ),
        withheld=GraphWithheld(
            nodes=dict(withheld_types),
            edges=len(hidden_links),
            sections=sorted({SECTION[t] for t in withheld_types}),
        ),
        delayed_until=cutoff,
        notes=notes,
    )


def _node_out(info: Info, hop: int, degree: int, duplicates: int) -> GraphNode:
    kind, ident = info.key
    return GraphNode(
        key=node_key(info.key),
        type=kind,  # type: ignore[arg-type]
        id=str(ident),
        label=info.label,
        label_truncated=info.label_truncated,
        hop=hop,
        importance=info.importance,
        time=info.time,
        country=info.country,
        kind=info.kind,
        status=info.status,
        symbols=info.symbols,
        detail=info.detail,
        degree=degree,
        duplicates=duplicates,
        duplicate_of=info.duplicate_of,
        needs_human_review=info.flagged,
    )


def _edge_out(link: Link, flagged: bool = False) -> GraphEdge:
    rationale, cut = _clip(link.rationale, RATIONALE_CAP)
    return GraphEdge(
        id=link.id,
        source=node_key(link.src),
        target=node_key(link.dst),
        relation=link.relation,
        origin=link.origin,
        weight=link.weight,
        created_by_kind=link.created_by_kind,
        created_by_id=link.created_by_id,
        inferred=link.created_by_kind != "system",
        rationale=rationale,
        rationale_truncated=cut,
        flagged=flagged,
        provenance=link.provenance,
        valid_from=link.valid_from,
        valid_to=link.valid_to,
        created_at=link.created_at,
    )


# ------------------------------------------------------------------------- search
def allowed_types(p: Principal) -> list[str]:
    return [t for t in NODE_TYPES if p.can_see(SECTION[t])]


def _by_id(reader: Reader, kinds: list[str], ident: uuid.UUID) -> list[tuple[str, SearchHit]]:
    found = []
    for kind in kinds:
        info = reader.nodes([(kind, ident)], dated=False).get((kind, ident))
        if kind == "event" and info is None:
            info = reader._events([ident], dated=False, copies=True).get(("event", ident))
        if info is not None:
            found.append(
                (
                    kind,
                    SearchHit(
                        label=info.label,
                        sublabel=info.detail[:200],
                        ref=ChainRef(kind=kind, id=str(ident)),
                        needs_human_review=info.flagged,
                    ),
                )
            )
    return found


def graph_search(
    session: Session, p: Principal, q: str, types: str | None = None, limit: int = SEARCH_LIMIT
) -> GraphSearchOut:
    """A start node: entities by name or alias, events by headline (trigram index),
    themes by title, calls by instrument symbol or agent, any of them by a pasted id.
    Each type follows the graph's own section rule (`SECTION`)."""
    q = " ".join((q or "").split())[: search_views.MAX_QUERY]
    n = max(1, min(int(limit or SEARCH_LIMIT), search_views.MAX_LIMIT))
    allowed = allowed_types(p)
    asked = [t.strip() for t in (types or "").split(",") if t.strip()]
    wanted = [t for t in allowed if not asked or t in asked]
    out = GraphSearchOut(q=q, groups=[], searched=wanted)  # type: ignore[arg-type]
    if not q:
        return out
    cutoff = visible_before(p)
    groups: dict[str, list[SearchHit]] = defaultdict(list)
    ident = _uuid(q)
    if ident is not None:
        reader = Reader(session, Ctx(cutoff, None, None, False), set())
        for kind, hit in _by_id(reader, wanted, ident):
            groups[kind].append(hit)
    else:
        for kind in wanted:
            if kind == "event" and len(q) < search_views.TRIGRAM_MIN:
                out.notes.append(f"events are searched from {search_views.TRIGRAM_MIN} characters")
                continue
            groups[kind] = {
                "entity": lambda: search_views._entities(session, q, n, cutoff),
                "event": lambda: search_views._events(session, q, n, cutoff),
                "theme": lambda: search_views._themes(session, q, n, cutoff),
                "prediction": lambda: search_views._predictions(session, q, n, cutoff),
            }[kind]()
    plain = {h.ref.id: h for h in groups.get("event", []) if not h.needs_human_review}
    if plain:
        # A folded copy found by its headline carries its canonical event's flag.
        reader = Reader(session, Ctx(cutoff, None, None, False), set())
        ids = [u for u in map(_uuid, plain) if u is not None]
        late = {str(i) for i in reader.inherited_flags(ids)}
        groups["event"] = [
            h.model_copy(update={"needs_human_review": True}) if h.ref.id in late else h
            for h in groups["event"]
        ]
    out.groups = [
        GraphSearchGroup(kind=kind, hits=groups[kind])  # type: ignore[arg-type]
        for kind in wanted
        if groups.get(kind)
    ]
    return out
