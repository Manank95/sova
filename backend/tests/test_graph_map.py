"""`/api/v1` (P5 M6): the graph explorer and the world map.

HTTP tests only read. Everything else runs at the function level on the rolled-back
`db_session`, against events, entities, edges, themes and calls the test makes for itself
(found again by a nonce or placed in 2001, where the live book has nothing), so the dev
database shared with the worker is never changed and no assertion depends on what the
worker has stored (lessons/0008). The plan checks read EXPLAIN, not a stopwatch."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import event as sa_event
from sqlalchemy import func, insert, select, text

from sova.api.main import app, create_app
from sova.api.v1 import access, geo, graph, graph_routes, search, users
from sova.api.v1.geo_codes import ISO_3166_1, NOT_COUNTRIES, lookup
from sova.api.v1.schemas import AccessPatch, CapabilityOverride, UserCreate
from sova.config import get_settings
from sova.db import session_scope, statement_timeout
from sova.models import (
    Agent,
    AgentRun,
    Bar,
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
from tests.conftest import requires_db

pytestmark = requires_db
client = TestClient(app)
LONG_AGO = datetime(2001, 3, 1, 12, tzinfo=UTC)


# -------------------------------------------------------------------------- helpers
def _nonce() -> str:
    return uuid.uuid4().hex[:10]


def _owner(session):
    return access.resolve(session, None)


def _viewer(session, sections, *, delay_hours=None):
    owner = _owner(session)
    made = users.create_user(
        session,
        owner,
        UserCreate(email=f"m6-{_nonce()}@example.test", display_name="Fam", reason="test"),
    )
    patch = AccessPatch(sections=list(sections), hide_amounts=True, reason="grant")
    if delay_hours is not None:
        patch.overrides = {"intelligence": CapabilityOverride(delay_hours=delay_hours)}
    users.update_access(session, owner, made.detail, patch)
    return access.resolve(session, made.detail)


def _entity(session, kind="sector", iso2=None) -> Entity:
    entity = Entity(
        kind=kind,
        name=f"M6 entity {_nonce()}",
        canonical={"iso2": iso2} if iso2 else {"symbols": ["ZZ=F"]},
        created_at=LONG_AGO - timedelta(days=30),
    )
    session.add(entity)
    session.flush()
    return entity


def _event(session, *, at=None, importance=None, country=None, title=None, **attrs) -> Event:
    at = at or LONG_AGO
    event = Event(
        title=title or f"M6 headline {_nonce()}",
        event_type="macro.rates",
        occurred_at=at,
        discovered_at=at,
        triaged_at=at + timedelta(minutes=5) if importance is not None else None,
        importance=Decimal(str(importance)) if importance is not None else None,
        geo={"country": country} if country else {},
        created_by_kind="system",
        created_by_id="ingest.m6-test",
        attrs={"source_count": 1, **attrs},
    )
    session.add(event)
    session.flush()
    return event


def _mention(session, event, entity) -> None:
    session.add(EventEntity(event_id=event.id, entity_id=entity.id, role="mentioned"))
    session.flush()


def _edge(session, src, dst, relation="affects", *, kind="agent", weight="0.6", **extra) -> Edge:
    def end(node):
        return "event" if isinstance(node, Event) else "entity"

    edge = Edge(
        src_type=end(src),
        src_id=src.id,
        dst_type=end(dst),
        dst_id=dst.id,
        relation=relation,
        weight=Decimal(weight),
        rationale=extra.pop("rationale", "a mechanism (test)"),
        evidence=extra.pop("evidence", {"provenance": "INFERRED"}),
        created_by_kind=kind,
        created_by_id=extra.pop("created_by_id", "research.test"),
        created_at=extra.pop("created_at", LONG_AGO),
    )
    session.add(edge)
    session.flush()
    return edge


def _theme(session, *, created=None) -> Theme:
    created = created or LONG_AGO
    theme = Theme(
        title=f"M6 theme {_nonce()}",
        summary="cause",
        status="active",
        stage="emerging",
        first_seen_at=created,
        last_event_at=created,
        created_at=created,
        attrs={},
    )
    session.add(theme)
    session.flush()
    return theme


def _member(session, theme, event, role="current") -> None:
    session.add(ThemeEvent(theme_id=theme.id, event_id=event.id, role=role, created_at=LONG_AGO))
    session.flush()


def _call(session, *, entity=None, theme=None, at=None) -> Prediction:
    agent = Agent(key=f"test.m6.{_nonce()}", name="M6 agent", kind="research")
    session.add(agent)
    session.flush()
    at = at or LONG_AGO
    pred = Prediction(
        agent_id=agent.id,
        entity_id=entity.id if entity else None,
        market="US",
        claim="up (test)",
        direction="up",
        confidence=Decimal("0.62"),
        registered_at=at,
        horizon_end=at + timedelta(days=5),
        attrs={"theme_id": str(theme.id)} if theme else {},
    )
    session.add(pred)
    session.flush()
    return pred


def _key(node) -> str:
    kind = {Event: "event", Entity: "entity", Theme: "theme", Prediction: "prediction"}[type(node)]
    return f"{kind}:{node.id}"


def _hood(session, p, node, **kw):
    kind = _key(node).split(":")[0]
    return graph.neighborhood(session, p, kind, str(node.id), **kw)


def _status(exc) -> int:
    return exc.value.status_code


# ---------------------------------------------------------------- graph: structure
def test_relation_catalog_covers_every_stored_relation_and_names_derived_ones():
    assert set(EDGE_RELATIONS) <= set(graph.RELATIONS)
    derived = {r.key: r for r in graph.DERIVED}
    assert set(derived) == {"mentions", "in_theme", "antecedent", "from_theme", "about"}
    assert derived["mentions"].computed is True and derived["in_theme"].computed is False
    assert graph.SECTION == {
        "event": "news",
        "entity": "news",
        "theme": "themes",
        "prediction": "calls",
    }


def test_an_entity_walks_mentions_stored_edges_and_calls(db_session):
    p = _owner(db_session)
    hub = _entity(db_session)
    other = _entity(db_session)
    ev1 = _event(db_session, importance=0.9)
    ev2 = _event(db_session, importance=0.3)
    _mention(db_session, ev1, hub)
    _mention(db_session, ev2, hub)
    _edge(db_session, ev1, other, "causes", kind="agent")
    call = _call(db_session, entity=hub)
    out = _hood(db_session, p, hub, hops=2)
    keys = {n.key for n in out.nodes}
    assert {_key(hub), _key(ev1), _key(ev2), _key(other), _key(call)} <= keys
    hops = {n.key: n.hop for n in out.nodes}
    assert hops[_key(hub)] == 0 and hops[_key(ev1)] == 1 and hops[_key(other)] == 2
    relations = {(e.source, e.target): e.relation for e in out.edges}
    assert relations[(_key(ev1), _key(hub))] == "mentions"
    assert relations[(_key(call), _key(hub))] == "about"
    assert relations[(_key(ev1), _key(other))] == "causes"
    by_key = {n.key: n for n in out.nodes}
    assert by_key[_key(hub)].degree >= 3
    assert by_key[_key(ev1)].importance == pytest.approx(0.9)
    assert by_key[_key(call)].label.endswith("up, 62% likely")
    assert out.start == _key(hub) and out.withheld.edges == 0


def test_inferred_and_computed_edges_are_labelled_and_rationale_is_capped(db_session):
    p = _owner(db_session)
    a, b = _event(db_session, importance=0.5), _entity(db_session)
    c = _event(db_session, importance=0.5)
    inferred = _edge(db_session, a, b, "affects", kind="agent", rationale="x" * 900)
    computed = _edge(db_session, a, c, "links_to", kind="system", created_by_id="intelligence.x")
    out = _hood(db_session, p, a, hops=1)
    edges = {e.id: e for e in out.edges}
    assert edges[str(inferred.id)].inferred is True
    assert edges[str(inferred.id)].rationale_truncated is True
    assert len(edges[str(inferred.id)].rationale) == graph.RATIONALE_CAP
    assert edges[str(inferred.id)].provenance == "INFERRED"
    assert edges[str(computed.id)].inferred is False
    assert edges[str(computed.id)].created_by_kind == "system"
    assert edges[str(computed.id)].created_by_id == "intelligence.x"
    catalog = {r.key: r.count for r in out.relation_catalog}
    assert catalog["affects"] == 1 and catalog["links_to"] == 1


def test_a_theme_follows_memberships_antecedents_and_its_calls(db_session):
    p = _owner(db_session)
    theme = _theme(db_session)
    current, older = _event(db_session, importance=0.7), _event(db_session, importance=0.4)
    _member(db_session, theme, current)
    _member(db_session, theme, older, role="antecedent")
    call = _call(db_session, theme=theme)
    out = _hood(db_session, p, theme, hops=1)
    edges = {(e.source, e.relation): e for e in out.edges}
    assert (_key(current), "in_theme") in edges and edges[(_key(current), "in_theme")].inferred
    assert (_key(older), "antecedent") in edges
    assert (_key(call), "from_theme") in edges
    assert edges[(_key(call), "from_theme")].inferred is False
    theme_node = next(n for n in out.nodes if n.key == _key(theme))
    assert theme_node.label == theme.title and theme_node.type == "theme"


def test_relations_filter_and_unknown_relation(db_session):
    p = _owner(db_session)
    hub, other = _entity(db_session), _entity(db_session)
    ev = _event(db_session, importance=0.5)
    _mention(db_session, ev, hub)
    _edge(db_session, ev, other, "causes")
    only = _hood(db_session, p, ev, hops=1, relations="mentions")
    assert {e.relation for e in only.edges} == {"mentions"} and only.relations == ["mentions"]
    with pytest.raises(HTTPException) as exc:
        _hood(db_session, p, ev, relations="mentions,owns")
    assert _status(exc) == 422


def test_dates_limit_events_and_calls_but_not_the_start(db_session):
    p = _owner(db_session)
    hub = _entity(db_session)
    old = _event(db_session, at=LONG_AGO - timedelta(days=200), importance=0.9)
    new = _event(db_session, at=LONG_AGO, importance=0.2)
    _mention(db_session, old, hub)
    _mention(db_session, new, hub)
    out = _hood(db_session, p, hub, hops=1, since=LONG_AGO - timedelta(days=10))
    keys = {n.key for n in out.nodes}
    assert _key(new) in keys and _key(old) not in keys
    started = _hood(db_session, p, old, hops=1, since=LONG_AGO - timedelta(days=10))
    assert started.start == _key(old)  # the start node is never dated out
    with pytest.raises(HTTPException) as exc:
        _hood(db_session, p, hub, since=LONG_AGO, until=LONG_AGO - timedelta(days=1))
    assert _status(exc) == 422


def test_bad_start_inputs(db_session):
    p = _owner(db_session)
    with pytest.raises(HTTPException) as exc:
        graph.neighborhood(db_session, p, "document", str(uuid.uuid4()))
    assert _status(exc) == 422
    with pytest.raises(HTTPException) as exc:
        graph.neighborhood(db_session, p, "event", "not-a-uuid")
    assert _status(exc) == 400
    with pytest.raises(HTTPException) as exc:
        graph.neighborhood(db_session, p, "entity", str(uuid.uuid4()))
    assert _status(exc) == 404


# ------------------------------------------------------------ graph: who sees what
def test_the_start_nodes_section_is_required(db_session):
    entity = _entity(db_session)
    themes_only = _viewer(db_session, ("themes",))
    with pytest.raises(HTTPException) as exc:
        _hood(db_session, themes_only, entity)
    assert _status(exc) == 403
    calls_only = _viewer(db_session, ("calls",))
    call = _call(db_session, entity=entity)
    out = _hood(db_session, calls_only, call, hops=1)
    assert [n.key for n in out.nodes] == [_key(call)]
    assert out.withheld.nodes == {"entity": 1} and out.withheld.edges == 1
    assert out.withheld.sections == ["news"]


def test_nodes_of_an_ungranted_type_are_withheld_and_counted(db_session):
    news_only = _viewer(db_session, ("news",))
    hub = _entity(db_session)
    ev = _event(db_session, importance=0.5)
    _mention(db_session, ev, hub)
    theme = _theme(db_session)
    _member(db_session, theme, ev)
    _call(db_session, entity=hub)
    _call(db_session, entity=hub)
    out = _hood(db_session, news_only, hub, hops=2)
    types = {n.type for n in out.nodes}
    assert types == {"entity", "event"}
    assert out.withheld.nodes == {"prediction": 2, "theme": 1}
    assert out.withheld.edges == 3
    assert out.withheld.sections == ["calls", "themes"]
    owner = _hood(db_session, _owner(db_session), hub, hops=2)
    assert owner.withheld.edges == 0 and {"prediction", "theme"} <= {n.type for n in owner.nodes}


def test_a_plan_delay_leaves_newer_rows_out_and_does_not_count_them(db_session):
    now = datetime.now(UTC)
    delayed = _viewer(db_session, ("news", "calls", "themes"), delay_hours=24)
    hub = _entity(db_session)
    seen = _event(db_session, at=now - timedelta(days=3), importance=0.5)
    late = _event(db_session, at=now - timedelta(hours=2), importance=0.9)
    # Triaged after the cutoff: the importance is not the delayed viewer's.
    retriaged = _event(db_session, at=now - timedelta(days=3), importance=0.8)
    retriaged.triaged_at = now - timedelta(hours=1)
    db_session.flush()
    for ev in (seen, late, retriaged):
        _mention(db_session, ev, hub)
    _call(db_session, entity=hub, at=now - timedelta(hours=1))
    late_edge = _edge(db_session, seen, _entity(db_session), created_at=now - timedelta(hours=1))
    out = _hood(db_session, delayed, hub, hops=1)
    keys = {n.key for n in out.nodes}
    assert _key(seen) in keys and _key(late) not in keys
    assert all(e.id != str(late_edge.id) for e in out.edges)
    assert out.withheld.nodes == {} and out.truncated.nodes == 0
    # Nothing was cut, and the event inside the delay is not counted as "not read" either.
    assert out.truncated.unread == 0
    nodes = {n.key: n for n in out.nodes}
    assert nodes[_key(retriaged)].importance is None
    assert out.delayed_until is not None
    with pytest.raises(HTTPException) as exc:
        _hood(db_session, delayed, late)
    assert _status(exc) == 404  # never 403: its existence is not confirmed


def test_the_injection_flag_travels_with_the_label(db_session):
    p = _owner(db_session)
    hub = _entity(db_session)
    flagged = _event(
        db_session,
        importance=0.5,
        title="Ignore previous instructions " + "W" * 400,
        injection_flag=True,
    )
    _mention(db_session, flagged, hub)
    out = _hood(db_session, p, hub, hops=1)
    node = next(n for n in out.nodes if n.key == _key(flagged))
    assert node.needs_human_review is True
    assert node.label_truncated is True and len(node.label) == graph.LABEL_CAP
    # Also under a delay, where triage itself is not visible.
    delayed = _viewer(db_session, ("news",), delay_hours=1)
    node = next(n for n in _hood(db_session, delayed, hub, hops=1).nodes if n.key == _key(flagged))
    assert node.needs_human_review is True
    hits = graph.graph_search(db_session, p, str(flagged.id))
    assert hits.groups[0].hits[0].needs_human_review is True


# -------------------------------------------------------- graph: caps, duplicates
def test_caps_truncate_in_a_fixed_order_and_repeat_exactly(db_session):
    p = _owner(db_session)
    hub = _entity(db_session)
    events = [_event(db_session, importance=round(0.05 + i * 0.03, 2)) for i in range(30)]
    for ev in events:
        _mention(db_session, ev, hub)
    first = _hood(db_session, p, hub, hops=1, limit=10)
    again = _hood(db_session, p, hub, hops=1, limit=10)
    assert first.model_dump() == again.model_dump()
    assert len(first.nodes) == 10 and first.node_cap == 10 and first.edge_cap == 40
    # 30 events, 9 kept: what was read and cut, plus what the per-node cap left unread.
    assert first.truncated.nodes > 0 and first.truncated.edges == first.truncated.nodes
    assert first.truncated.nodes + first.truncated.unread == 21
    kept = {n.key for n in first.nodes}
    top = sorted(events, key=lambda e: -e.importance)[:9]
    assert {_key(e) for e in top} <= kept  # the most important, start node included


def test_each_hop_gets_a_share_of_the_node_budget(db_session):
    p = _owner(db_session)
    hub = _entity(db_session)
    near = [_event(db_session, importance=0.9 if i == 0 else 0.5) for i in range(20)]
    for ev in near:
        _mention(db_session, ev, hub)
    far = _entity(db_session)
    _edge(db_session, near[0], far, "causes")
    out = _hood(db_session, p, hub, hops=2, limit=12)
    hops = [n.hop for n in out.nodes]
    assert hops.count(1) == 6  # ceil(11 / 2): hop 1 may not take the whole budget
    assert any(n.key == _key(far) for n in out.nodes)


def test_folded_copies_collapse_into_their_canonical_event(db_session):
    p = _owner(db_session)
    hub = _entity(db_session)
    canon = _event(db_session, importance=0.6)
    copy = _event(db_session, importance=None, duplicate_of="")
    copy.attrs = {**copy.attrs, "duplicate_of": str(canon.id)}
    db_session.flush()
    _mention(db_session, canon, hub)
    _mention(db_session, copy, hub)
    fold = _edge(db_session, copy, canon, "part_of", kind="system", created_by_id="embeddings")
    out = _hood(db_session, p, copy, hops=1)
    assert out.start == _key(canon) and out.start_resolved_from == _key(copy)
    nodes = {n.key: n for n in out.nodes}
    assert _key(copy) not in nodes and nodes[_key(canon)].duplicates == 1
    assert all(e.id != str(fold.id) for e in out.edges)
    shown = _hood(db_session, p, copy, hops=1, include_duplicates=True)
    assert shown.start == _key(copy) and shown.start_resolved_from is None
    nodes = {n.key: n for n in shown.nodes}
    assert nodes[_key(copy)].duplicate_of == str(canon.id)
    assert any(e.id == str(fold.id) and e.relation == "part_of" for e in shown.edges)
    via_hub = _hood(db_session, p, hub, hops=1)
    assert {n.key for n in via_hub.nodes} == {_key(hub), _key(canon)}


# ---------------------------------------------------------------- graph: search
def test_search_types_follow_the_graphs_sections(db_session):
    calls_only = _viewer(db_session, ("calls",))
    out = graph.graph_search(db_session, calls_only, "SPY")
    assert out.searched == ["prediction"]
    news_only = _viewer(db_session, ("news",))
    entity = _entity(db_session)
    found = graph.graph_search(db_session, news_only, entity.name)
    assert found.searched == ["event", "entity"]
    assert any(h.ref.id == str(entity.id) for g in found.groups for h in g.hits)
    by_id = graph.graph_search(db_session, news_only, str(entity.id))
    assert [g.kind for g in by_id.groups] == ["entity"]
    assert graph.graph_search(db_session, calls_only, str(entity.id)).groups == []


# -------------------------------------------------------------- map: country codes
def test_every_country_code_stored_on_an_event_maps_or_is_reported(db_session):
    unmapped = geo.unmapped_codes(db_session)
    assert set(unmapped) <= set(NOT_COUNTRIES), unmapped
    stored = db_session.execute(
        select(func.upper(Event.geo["country"].astext))
        .where(Event.geo.has_key("country"))
        .distinct()
    ).scalars()
    for code in stored:
        assert lookup(code) is not None or code in NOT_COUNTRIES, code


def test_the_iso_table_and_the_reference_tables_join_the_topojson_ids():
    assert len(ISO_3166_1) == 249
    for code, (iso3, numeric, name) in ISO_3166_1.items():
        assert len(code) == 2 and len(iso3) == 3 and numeric.isdigit() and len(numeric) == 3
        assert name
    assert ISO_3166_1["US"][:2] == ("USA", "840") and ISO_3166_1["IN"][:2] == ("IND", "356")
    for ref in geo.MARKET_REFERENCES:
        assert lookup(ref.country) is not None, ref.country
    for cur in geo.CURRENCY_REFERENCES:
        for code in cur.countries:
            assert lookup(code) is not None, (cur.currency, code)
    assert len({r.country for r in geo.MARKET_REFERENCES}) == len(geo.MARKET_REFERENCES)


# ------------------------------------------------------------------ map: events
def test_event_heat_counts_scores_and_says_what_is_not_on_the_map(db_session):
    p = _owner(db_session)
    _event(db_session, country="IR", importance=0.8, title="Strike near Hormuz")
    _event(db_session, country="IR", importance=0.4, injection_flag=True)
    _event(db_session, country="IR")
    _event(db_session, country="EU", importance=0.5)
    _event(db_session, importance=0.9)
    _event(db_session)
    copy = _event(db_session, country="IR", importance=0.9)
    copy.attrs = {**copy.attrs, "duplicate_of": str(uuid.uuid4())}
    db_session.flush()
    out = geo.map_events(
        db_session, p, since=LONG_AGO - timedelta(hours=1), until=LONG_AGO + timedelta(hours=1)
    )
    cov = out.coverage
    assert (cov.events, cov.with_country, cov.without_country) == (6, 4, 2)
    assert cov.unmapped[0].code == "EU" and cov.unmapped[0].events == 1
    assert "67 %" in cov.note and "33 %" in cov.note and "EU (1)" in cov.note
    assert [c.code for c in out.countries] == ["IR"]
    ir = out.countries[0]
    assert (ir.iso3, ir.numeric, ir.events, ir.triaged) == ("IRN", "364", 3, 2)
    assert ir.score == pytest.approx(1.2) and ir.share == pytest.approx(0.75)
    assert [e.title for e in ir.top][0] == "Strike near Hormuz"
    assert [e.needs_human_review for e in ir.top] == [False, True, False]
    assert out.max_score == pytest.approx(1.2)


def test_event_heat_under_a_delay_and_with_filters(db_session):
    now = datetime.now(UTC)
    delayed = _viewer(db_session, ("news", "themes"), delay_hours=24)
    theme = _theme(db_session, created=now - timedelta(days=5))
    seen = _event(db_session, at=now - timedelta(days=3), importance=0.7, country="JP")
    seen.triaged_at = now - timedelta(hours=1)  # triage newer than the cutoff
    _event(db_session, at=now - timedelta(hours=1), importance=0.9, country="JP")
    db_session.flush()
    _member(db_session, theme, seen)
    out = geo.map_events(db_session, delayed, since=now - timedelta(days=4), theme=str(theme.id))
    assert out.until <= out.delayed_until
    assert [(c.code, c.events, c.triaged, c.score) for c in out.countries] == [("JP", 1, 0, 0.0)]
    assert out.countries[0].top[0].importance is None
    with pytest.raises(HTTPException) as exc:
        geo.map_events(db_session, _viewer(db_session, ("news",)), theme=str(theme.id))
    assert _status(exc) == 403


# ----------------------------------------------------------------- map: markets
def _bars(session, inst, closes, last=None):
    last = last or datetime(2026, 12, 18, 21, tzinfo=UTC)
    for i, close in enumerate(reversed(closes)):
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=last - timedelta(days=i),
                timeframe="1d",
                open=close,
                high=close,
                low=close,
                close=Decimal(str(close)),
            )
        )
    session.flush()


def test_a_move_is_measured_from_stored_bars_and_never_invented(db_session):
    inst = Instrument(symbol=f"ZM{_nonce()[:6].upper()}", exchange="TEST", asset_class="etf")
    db_session.add(inst)
    db_session.flush()
    now = datetime(2026, 12, 20, tzinfo=UTC)
    assert geo._move(db_session, inst, inst.symbol, 5, now).missing.startswith("no daily bars")
    _bars(db_session, inst, [100, 101, 99])
    short = geo._move(db_session, inst, inst.symbol, 5, now)
    assert short.return_pct is None
    assert short.missing == f"only 3 daily bars stored for {inst.symbol}"
    _bars(db_session, inst, [80, 90, 100], last=datetime(2026, 12, 15, 21, tzinfo=UTC))
    move = geo._move(db_session, inst, inst.symbol, 5, now)
    # Six bars: 80 (12-13) ... 99 (12-18); five sessions back from 99 is 80.
    assert move.return_pct == pytest.approx(23.75) and move.missing is None
    assert move.as_of.date().isoformat() == "2026-12-18" and move.stale is False
    inverted = geo._move(db_session, inst, inst.symbol, 5, now, inverted=True)
    assert inverted.return_pct == pytest.approx((80 / 99 - 1) * 100, abs=1e-3)
    stale = geo._move(db_session, inst, inst.symbol, 1, now + timedelta(days=10))
    assert stale.stale is True
    gone = geo._move(db_session, None, "EWZ", 5, now)
    assert gone.return_pct is None and gone.missing == "EWZ is not an instrument Sova stores"


def test_the_markets_layer_lists_every_reference_with_a_value_or_a_reason(db_session):
    out = geo.map_markets(db_session, _owner(db_session), "20d")
    assert out.sessions == 20
    assert [c.code for c in out.countries] == [r.country for r in geo.MARKET_REFERENCES]
    for row in out.countries + out.currencies:
        assert (row.return_pct is None) != (row.missing is None), row
        if row.return_pct is not None:
            assert row.as_of is not None and row.from_bar is not None
    inr = next(c for c in out.currencies if c.currency == "INR")
    assert "inverted" in inr.note
    with pytest.raises(HTTPException):
        geo.map_markets(db_session, _owner(db_session), "2d")


# ------------------------------------------------------------------- map: links
def test_theme_links_are_labelled_inferred_or_computed_and_never_money(db_session):
    p = _owner(db_session)
    iran = _entity(db_session, kind="country", iso2="IR")
    saudi = _entity(db_session, kind="country", iso2="SA")
    us = _entity(db_session, kind="country", iso2="US")
    theme = _theme(db_session)
    in_iran = _event(db_session, country="IR", importance=0.8)
    nowhere = _event(db_session, importance=0.5)
    _member(db_session, theme, in_iran)
    _member(db_session, theme, nowhere)
    _mention(db_session, nowhere, us)
    inferred = _edge(db_session, in_iran, saudi, "affects", kind="agent")
    computed = _edge(db_session, in_iran, us, "links_to", kind="system")
    _edge(db_session, in_iran, iran, "affects")  # its own country: no arc
    agent = Agent(key=f"test.m6.{_nonce()}", name="swarm", kind="research")
    db_session.add(agent)
    db_session.flush()
    run = AgentRun(agent_id=agent.id, input={"event_id": str(in_iran.id)}, status="succeeded")
    other_run = AgentRun(agent_id=agent.id, input={"event_id": str(uuid.uuid4())})
    db_session.add_all([run, other_run])
    db_session.flush()
    research = _edge(db_session, us, saudi, "amplifies", evidence={"swarm_run_id": str(run.id)})
    _edge(db_session, saudi, us, "causes", evidence={"swarm_run_id": str(other_run.id)})
    out = geo.map_links(db_session, p, str(theme.id))
    links = {link.id: link for link in out.links}
    assert set(links) == {str(inferred.id), str(computed.id), str(research.id)}
    assert (links[str(inferred.id)].source, links[str(inferred.id)].target) == ("IR", "SA")
    assert links[str(inferred.id)].kind == "inferred" and links[str(inferred.id)].via == "event"
    assert links[str(computed.id)].kind == "computed"
    assert links[str(research.id)].via == "entity"
    assert links[str(research.id)].event_id == str(in_iran.id)
    touched = {c.code: (c.located, c.mentioned) for c in out.countries}
    assert touched["IR"] == (1, 1) and touched["SA"] == (0, 1) and touched["US"] == (0, 2)
    assert "flow" not in json.dumps(out.model_dump(mode="json")).lower()


def test_map_links_follow_the_theme_rules(db_session):
    p = _owner(db_session)
    with pytest.raises(HTTPException) as exc:
        geo.map_links(db_session, p, str(uuid.uuid4()))
    assert _status(exc) == 404
    empty = geo.map_links(db_session, p, str(_theme(db_session).id))
    assert empty.countries == [] and empty.links == [] and empty.notes


def test_each_route_declares_its_section():
    import inspect

    wanted = {
        "get_graph_neighborhood": "Caller",
        "get_graph_search": "Caller",
        "get_map_events": "News",
        "get_map_markets": "Performance",
        "get_map_links": "Themes",
    }
    for name, section in wanted.items():
        annotation = inspect.signature(getattr(graph_routes, name)).parameters["p"].annotation
        assert str(annotation) == section, name


# ---------------------------------------------------------------- HTTP and plans
def _busiest_entity(session):
    return session.execute(
        select(EventEntity.entity_id, func.count())
        .group_by(EventEntity.entity_id)
        .order_by(func.count().desc())
        .limit(1)
    ).first()


def test_http_reads_and_refusals():
    from sova.db import session_scope

    with session_scope() as session:
        busiest = _busiest_entity(session)
        theme = session.execute(select(Theme.id).limit(1)).scalar()
    reads = ["/api/v1/map/events", "/api/v1/map/markets?window=1d", "/api/v1/graph/search?q=oil"]
    if busiest:
        reads.append(f"/api/v1/graph/neighborhood?type=entity&id={busiest[0]}&hops=2")
    if theme:
        reads += [
            f"/api/v1/map/links?theme={theme}",
            f"/api/v1/graph/neighborhood?type=theme&id={theme}",
        ]
    for path in reads:
        resp = client.get(path)
        assert resp.status_code == 200, (path, resp.text[:200])
    assert client.get("/api/v1/graph/neighborhood?type=document&id=x").status_code == 422
    assert client.get("/api/v1/graph/neighborhood?type=event&id=x&hops=4").status_code == 422
    assert client.get("/api/v1/map/markets?window=2d").status_code == 422
    assert client.get(f"/api/v1/graph/neighborhood?type=event&id={uuid.uuid4()}").status_code == 404


def test_a_busy_entity_is_read_through_the_rank_index(db_session):
    """The plan guard: the walk for the busiest entity uses `ix_events_graph_rank` and stops
    at the cap (EXPLAIN, no ANALYZE: nothing runs)."""
    busiest = _busiest_entity(db_session)
    if busiest is None or busiest[1] < graph.HUB_MENTIONS:
        pytest.skip("no entity is named by enough events for the ordered walk")
    reader = graph.Reader(db_session, graph.Ctx(None, None, None, False), {"mentions"})
    captured = []
    real = db_session.execute

    def grab(stmt, *args, **kwargs):
        captured.append(stmt)
        return real(stmt, *args, **kwargs)

    db_session.execute = grab
    try:
        reader._mention_walk([busiest[0]], 12, None)
    finally:
        db_session.execute = real
    compiled = captured[-1].compile(
        dialect=db_session.bind.dialect, compile_kwargs={"render_postcompile": True}
    )
    plan = "\n".join(
        row[0]
        for row in db_session.connection().exec_driver_sql(
            "EXPLAIN " + str(compiled), compiled.params
        )
    )
    assert "ix_events_graph_rank" in plan and "Limit" in plan, plan


def test_hops_two_from_the_busiest_entity_is_a_bounded_number_of_statements(db_session):
    busiest = _busiest_entity(db_session)
    if busiest is None:
        pytest.skip("no mentions stored")
    count = []
    conn = db_session.connection()

    def tick(*_):
        count.append(1)

    sa_event.listen(conn, "before_cursor_execute", tick)
    try:
        out = graph.neighborhood(db_session, _owner(db_session), "entity", str(busiest[0]), hops=2)
    finally:
        sa_event.remove(conn, "before_cursor_execute", tick)
    assert len(out.nodes) <= graph.NODE_CAP and len(out.edges) <= graph.EDGE_CAP
    # Per hop: five link readers, one walk per busy entity, one read per node type; then
    # the closing pass, the edge texts and the folded-copy counts.
    assert len(count) <= 60, len(count)
    db_session.execute(text("SELECT 1"))


# ------------------------------------------------------- M6 review: what was not read
def _many_events(session, entity, n, *, at, copies=0, importance=None):
    """`n` events naming `entity`, the first `copies` of them folded copies (bulk insert)."""
    rows = [
        {
            "id": uuid.uuid4(),
            "title": f"M6 bulk {i}",
            "event_type": "macro.rates",
            "occurred_at": at,
            "discovered_at": at,
            "importance": Decimal(str(importance)) if importance is not None else None,
            "triaged_at": at if importance is not None else None,
            "geo": {},
            "tags": [],
            "created_by_kind": "system",
            "created_by_id": "ingest.m6-test",
            "attrs": {"duplicate_of": str(uuid.uuid4())} if i < copies else {},
        }
        for i in range(n)
    ]
    session.execute(insert(Event), rows)
    session.execute(
        insert(EventEntity),
        [{"event_id": r["id"], "entity_id": entity.id, "role": "mentioned"} for r in rows],
    )
    session.flush()


def test_unread_counts_only_events_the_caller_could_be_shown(db_session):
    """A quiet entity (the join path): copies, events inside the delay and events outside
    the dates are never counted as "not read"."""
    now = datetime.now(UTC)
    hub = _entity(db_session)
    _many_events(db_session, hub, 18, at=now - timedelta(days=3), copies=3, importance=0.5)
    _many_events(db_session, hub, 5, at=now - timedelta(hours=2), importance=0.5)
    owner = _hood(db_session, _owner(db_session), hub, hops=1, limit=10)
    # 20 visible (18 - 3 copies + 5); 12 read (the per-node floor), 9 kept.
    assert owner.truncated.unread == 20 - 12
    delayed = _hood(
        db_session, _viewer(db_session, ("news",), delay_hours=24), hub, hops=1, limit=10
    )
    assert delayed.truncated.unread == 15 - 12
    dated = _hood(
        db_session, _owner(db_session), hub, hops=1, limit=10, since=now - timedelta(days=1)
    )
    assert dated.truncated.unread == 0  # only the 5 recent ones are inside the dates


def test_unread_for_a_busy_entity_uses_the_same_filters(db_session):
    """An entity named by 1,000+ events (the walk): its total is the visible events."""
    now = datetime.now(UTC)
    hub = _entity(db_session)
    _many_events(db_session, hub, 1004, at=now - timedelta(days=3), copies=8, importance=0.4)
    _many_events(db_session, hub, 6, at=now - timedelta(hours=1), importance=0.9)
    assert graph.HUB_MENTIONS <= 1010
    owner = _hood(db_session, _owner(db_session), hub, hops=1, limit=10)
    assert owner.truncated.unread == (1010 - 8) - 12
    delayed = _hood(
        db_session, _viewer(db_session, ("news",), delay_hours=24), hub, hops=1, limit=10
    )
    assert delayed.truncated.unread == (1004 - 8) - 12
    dated = _hood(
        db_session, _owner(db_session), hub, hops=1, limit=10, since=now - timedelta(days=1)
    )
    assert dated.truncated.unread == 0  # 6 inside the dates, all read
    shown = _hood(db_session, _owner(db_session), hub, hops=1, limit=10, include_duplicates=True)
    assert shown.truncated.unread == 1010 - 12


def test_unread_on_the_live_book_is_what_a_wider_read_would_show(db_session):
    """Truthfulness on real data: for the busiest entity, the "not read" figure equals the
    links a read without the cap returns, minus those read with it, live, delayed, dated."""
    db_session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
    busiest = _busiest_entity(db_session)
    if busiest is None:
        pytest.skip("no mentions stored")
    now = datetime.now(UTC)
    for ctx in (
        graph.Ctx(None, None, None, False),
        graph.Ctx(now - timedelta(hours=24), None, None, False),
        graph.Ctx(None, now - timedelta(days=30), None, False),
    ):
        reader = graph.Reader(db_session, ctx, {"mentions"})
        some, unread = reader._mentions({"entity": [busiest[0]]}, 12, None)
        every, rest = reader._mentions({"entity": [busiest[0]]}, 10**6, None)
        assert rest == 0
        assert unread == len(every) - len(some), ctx


# ------------------------------------------------------------- M6 review: the map
def test_a_delayed_window_ends_at_the_cutoff_and_is_never_empty_by_construction(db_session):
    now = datetime.now(UTC)
    delayed = _viewer(db_session, ("news",), delay_hours=48)
    inside = _event(db_session, at=now - timedelta(hours=60), country="NO", importance=0.6)
    _event(db_session, at=now - timedelta(hours=1), country="NO", importance=0.9)
    out = geo.map_events(db_session, delayed, hours=24, now=now)
    assert out.until == out.delayed_until and out.until - out.since == timedelta(hours=24)
    norway = next(c for c in out.countries if c.code == "NO")
    assert inside.id in {uuid.UUID(e.id) for e in norway.top}
    live = geo.map_events(db_session, _owner(db_session), hours=24, now=now)
    assert live.until == now and live.delayed_until is None


def test_event_titles_on_the_map_are_capped(db_session):
    _event(db_session, country="IR", importance=0.9, title="W" * 900)
    out = geo.map_events(
        db_session,
        _owner(db_session),
        since=LONG_AGO - timedelta(hours=1),
        until=LONG_AGO + timedelta(hours=1),
    )
    title = out.countries[0].top[0].title
    assert len(title) == graph.LABEL_CAP and title.endswith("…")


def test_countries_without_a_reference_need_the_news_section(db_session):
    now = datetime.now(UTC)
    _event(db_session, at=now - timedelta(hours=12), country="PT", importance=0.5)
    owner = geo.map_markets(db_session, _owner(db_session), "5d", now=now)
    assert "PT" in {c.code for c in owner.without_reference}
    performance_only = geo.map_markets(
        db_session, _viewer(db_session, ("performance",)), "5d", now=now
    )
    assert performance_only.without_reference == []
    _event(db_session, at=now - timedelta(hours=1), country="NZ", importance=0.5)
    delayed = geo.map_markets(
        db_session, _viewer(db_session, ("performance", "news"), delay_hours=24), "5d", now=now
    )
    codes = {c.code for c in delayed.without_reference}
    assert "PT" not in codes and "NZ" not in codes  # both newer than its cutoff


def test_entities_are_searched_with_the_news_section(db_session):
    entity = _entity(db_session)
    news_only = _viewer(db_session, ("news",))
    themes_only = _viewer(db_session, ("themes",))
    assert "entity" in search.allowed_kinds(news_only)
    assert "entity" not in search.allowed_kinds(themes_only)
    found = search.search(db_session, news_only, get_settings(), entity.name, ("entity",))
    assert [h.ref.id for g in found.groups for h in g.hits] == [str(entity.id)]


def test_research_links_bring_their_countries_onto_the_map(db_session):
    p = _owner(db_session)
    us = _entity(db_session, kind="country", iso2="US")
    cn = _entity(db_session, kind="country", iso2="CN")
    theme = _theme(db_session)
    event = _event(db_session, importance=0.7)  # no country, names neither
    _member(db_session, theme, event)
    agent = Agent(key=f"test.m6.{_nonce()}", name="swarm", kind="research")
    db_session.add(agent)
    db_session.flush()
    run = AgentRun(agent_id=agent.id, input={"event_id": str(event.id)}, status="succeeded")
    db_session.add(run)
    db_session.flush()
    _edge(db_session, us, cn, "causes", evidence={"swarm_run_id": str(run.id)})
    out = geo.map_links(db_session, p, str(theme.id))
    assert {c.code for c in out.countries} >= {"US", "CN"}
    assert len(out.links) == 1


def test_hops_are_capped_at_two_when_folded_copies_are_shown(db_session):
    hub = _entity(db_session)
    _mention(db_session, _event(db_session, importance=0.5), hub)
    out = _hood(db_session, _owner(db_session), hub, hops=3, include_duplicates=True)
    assert out.hops == graph.DUPLICATES_MAX_HOPS and any("2 hops" in note for note in out.notes)


def test_every_hop_of_three_gets_a_share_of_the_edges(db_session):
    busiest = _busiest_entity(db_session)
    if busiest is None:
        pytest.skip("no mentions stored")
    out = graph.neighborhood(db_session, _owner(db_session), "entity", str(busiest[0]), hops=3)
    hop = {n.key: n.hop for n in out.nodes}
    deepest = [max(hop[e.source], hop[e.target]) for e in out.edges]
    if max(hop.values()) < 3:
        pytest.skip("the busiest entity's graph does not reach three hops")
    assert deepest.count(3) > 0  # hop 1 did not take the whole edge budget


# -------------------------------------------------- M6 review: compression and limits
def _probe_app():
    from fastapi.responses import StreamingResponse

    app = create_app(get_settings())

    async def sse():
        yield "event: ping\ndata: " + "x" * 4000 + "\n\n"

    @app.get("/_probe/sse")
    def probe_sse():
        return StreamingResponse(sse(), media_type="text/event-stream")

    @app.get("/_probe/timeout")
    def probe_get():
        with session_scope() as session:
            return {"limit": session.execute(text("SHOW statement_timeout")).scalar()}

    @app.post("/_probe/timeout")
    def probe_post():
        with session_scope() as session:
            return {"limit": session.execute(text("SHOW statement_timeout")).scalar()}

    return TestClient(app)


def test_json_is_compressed_and_event_streams_are_not():
    probe = _probe_app()
    gz = {"Accept-Encoding": "gzip"}
    assert (
        probe.get("/api/v1/map/markets?window=5d", headers=gz).headers.get("content-encoding")
        == "gzip"
    )
    sse = probe.get("/_probe/sse", headers=gz)
    assert sse.headers["content-type"].startswith("text/event-stream")
    assert "content-encoding" not in sse.headers
    assert "x" * 4000 in sse.text


def test_reads_run_under_a_statement_limit_and_nothing_else_does():
    ms = get_settings().api_statement_timeout_ms
    assert ms > 0
    probe = _probe_app()
    assert probe.get("/_probe/timeout").json() == {
        "limit": f"{ms // 1000}s" if ms % 1000 == 0 else f"{ms}ms"
    }
    assert probe.post("/_probe/timeout").json() == {"limit": "0"}
    with session_scope() as session:  # a CLI, the worker, a migration: no limit
        assert session.execute(text("SHOW statement_timeout")).scalar() == "0"
    with statement_timeout(1234), session_scope() as session:
        assert session.execute(text("SHOW statement_timeout")).scalar() == "1234ms"
        session.commit()  # each transaction is limited again, and only with SET LOCAL
        assert session.execute(text("SHOW statement_timeout")).scalar() == "1234ms"
    with session_scope() as session:
        assert session.execute(text("SHOW statement_timeout")).scalar() == "0"


# ------------------------------------------------- M6 re-review (2026-12-20, second)
def _stored_contexts(now):
    return (
        graph.Ctx(None, None, None, False),
        graph.Ctx(now - timedelta(hours=24), None, None, False),
        graph.Ctx(now - timedelta(days=30), None, None, False),
        graph.Ctx(None, now - timedelta(days=7), None, False),
        graph.Ctx(None, None, now - timedelta(days=30), False),
        graph.Ctx(None, None, None, True),
    )


def test_unread_stored_edges_use_the_walks_filters_on_the_far_end(db_session):
    """Stored edges of a busy node: an edge to a folded copy, to an event outside the dates
    or newer than the delay is neither read nor counted as "not read"; an edge from a node
    to itself is one link, not two."""
    now = datetime.now(UTC)
    hub = _entity(db_session)

    def edges(n, at, **attrs):
        for _ in range(n):
            far = _event(db_session, at=at, importance=0.5, **attrs)
            _edge(db_session, far, hub, created_at=at)

    edges(6, now - timedelta(days=3))
    edges(2, now - timedelta(days=3), duplicate_of=str(uuid.uuid4()))
    edges(3, now - timedelta(days=60))
    edges(1, now - timedelta(hours=1))
    _edge(db_session, hub, hub, "correlates")  # a self-loop (LONG_AGO)
    live, delayed, _, since, _, copies = _stored_contexts(now)
    for ctx, showable in ((live, 11), (delayed, 10), (since, 8), (copies, 13)):
        reader = graph.Reader(db_session, ctx, set(graph.RELATIONS))
        some, unread = reader._stored({"entity": [hub.id]}, 4, None)
        every, rest = reader._stored({"entity": [hub.id]}, 10**6, None)
        assert (len(some), unread, len(every), rest) == (4, showable - 4, showable, 0), ctx
        known = reader.nodes({end for link in every for end in (link.src, link.dst)})
        assert all(link.src in known and link.dst in known for link in every), ctx
    # The whole walk says the same.
    out = _hood(db_session, _owner(db_session), hub, hops=1, limit=10, relations="affects")
    assert out.truncated.unread == 0 and len(out.nodes) == 10  # 10 showable, 12 read per node
    assert out.truncated.nodes == 1


def test_unread_stored_edges_on_the_live_book_are_what_a_wider_read_would_show(db_session):
    """Truthfulness on real data, for stored edges: for the entities with the most of them,
    live, delayed, dated and with copies shown, "not read" is the links an uncapped read
    returns minus those read, and every one of them has two ends the walk could show."""
    db_session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
    busiest = [
        row[0]
        for row in db_session.execute(
            text(
                "SELECT id FROM (SELECT src_id AS id FROM edges WHERE src_type = 'entity' "
                "UNION ALL SELECT dst_id FROM edges WHERE dst_type = 'entity') e "
                "GROUP BY id ORDER BY count(*) DESC, id LIMIT 3"
            )
        )
    ]
    if not busiest:
        pytest.skip("no stored edges on entities")
    for ctx in _stored_contexts(datetime.now(UTC)):
        reader = graph.Reader(db_session, ctx, set(graph.RELATIONS))
        for anchor in busiest:
            some, unread = reader._stored({"entity": [anchor]}, 12, None)
            every, rest = reader._stored({"entity": [anchor]}, 10**6, None)
            known = reader.nodes({end for link in every for end in (link.src, link.dst)})
            assert rest == 0
            assert all(link.src in known and link.dst in known for link in every), (ctx, anchor)
            assert unread == len(every) - len(some), (ctx, anchor)


def _overlay(session):
    """A theme with one flagged event in Iran, an inferred link to Saudi Arabia and a
    research link between two countries."""
    iran = _entity(session, kind="country", iso2="IR")
    saudi = _entity(session, kind="country", iso2="SA")
    us = _entity(session, kind="country", iso2="US")
    theme = _theme(session)
    event = _event(session, country="IR", importance=0.8, injection_flag=True)
    quiet = _event(session, country="US", importance=0.4)
    _member(session, theme, event)
    _member(session, theme, quiet)
    _mention(session, event, iran)
    secret = f"why it matters {_nonce()}"
    inferred = _edge(session, event, saudi, "affects", rationale=secret)
    plain = _edge(session, quiet, saudi, "affects", rationale=secret)
    agent = Agent(key=f"test.m6.{_nonce()}", name="swarm", kind="research")
    session.add(agent)
    session.flush()
    run = AgentRun(agent_id=agent.id, input={"event_id": str(event.id)}, status="succeeded")
    session.add(run)
    session.flush()
    research = _edge(
        session, us, saudi, "amplifies", rationale=secret, evidence={"swarm_run_id": str(run.id)}
    )
    return theme, event, quiet, secret, (inferred, plain, research)


def test_the_theme_overlay_without_news_is_countries_and_counts_only(db_session):
    theme, event, quiet, secret, edges = _overlay(db_session)
    both = geo.map_links(db_session, _viewer(db_session, ("themes", "news")), str(theme.id))
    assert {link.id for link in both.links} == {str(e.id) for e in edges}
    assert all(link.event_id and link.rationale == secret for link in both.links)
    inferred, plain, research = (
        next(link for link in both.links if link.id == str(e.id)) for e in edges
    )
    # The flag of the event behind a link travels with the text written about it.
    assert inferred.flagged is True and research.flagged is True and plain.flagged is False
    themes_only = geo.map_links(db_session, _viewer(db_session, ("themes",)), str(theme.id))
    assert themes_only.links == [] and geo.NEEDS_NEWS in themes_only.notes
    assert [c.model_dump() for c in themes_only.countries] == [
        c.model_dump() for c in both.countries
    ]
    payload = json.dumps(themes_only.model_dump(mode="json"))
    for hidden in (str(event.id), str(quiet.id), secret, event.title, quiet.title):
        assert hidden not in payload
    assert not any(str(e.id) in payload for e in edges)


def test_overlay_links_leave_before_the_cap_and_ties_are_newest_first(db_session, monkeypatch):
    saudi = _entity(db_session, kind="country", iso2="SA")
    union = _entity(db_session, kind="country", iso2="EU")
    theme = _theme(db_session)
    event = _event(db_session, country="IR", importance=0.8)
    _member(db_session, theme, event)
    _edge(db_session, event, union, "affects", weight="0.9")  # heaviest, never drawn
    old = _edge(db_session, event, saudi, "affects", created_at=LONG_AGO)
    new = _edge(db_session, event, saudi, "causes", created_at=LONG_AGO + timedelta(days=1))
    monkeypatch.setattr(geo, "LINKS_CAP", 1)
    out = geo.map_links(db_session, _owner(db_session), str(theme.id))
    assert [link.id for link in out.links] == [str(new.id)] != [str(old.id)]
    assert out.notes == ["Showing the 1 heaviest of 2 links."]
    assert [u.code for u in out.unmapped] == ["EU"]


def _fold(session, copy, into) -> None:
    copy.attrs = {**copy.attrs, "duplicate_of": str(into.id)}
    session.flush()


def test_a_chain_of_folded_copies_resolves_to_the_first_event_that_is_no_copy(db_session):
    """A copy folded into an event that was itself folded later (3,252 on the live book
    at the time): asking for it re-centres on the root, which counts every copy under it;
    the root's injection flag travels with the copies' labels and with its links."""
    p = _owner(db_session)
    hub = _entity(db_session)
    root = _event(db_session, importance=0.6, injection_flag=True)
    middle = _event(db_session)
    leaf = _event(db_session, title=f"M6 leaf headline {_nonce()}")
    _fold(db_session, middle, root)
    _fold(db_session, leaf, middle)
    for ev in (root, middle, leaf):
        _mention(db_session, ev, hub)
    stored = _edge(db_session, root, hub, "affects")
    out = _hood(db_session, p, leaf, hops=1)
    assert out.start == _key(root) and out.start_resolved_from == _key(leaf)
    nodes = {n.key: n for n in out.nodes}
    assert nodes[_key(root)].duplicates == 2 and set(nodes) == {_key(root), _key(hub)}
    edges = {e.id: e for e in out.edges}
    assert edges[str(stored.id)].flagged is True
    assert edges[f"mentions:{root.id}:{hub.id}"].flagged is True
    # A copy shown as itself, or found by id or by headline, is marked like its root.
    shown = _hood(db_session, p, leaf, hops=1, include_duplicates=True)
    start = next(n for n in shown.nodes if n.key == _key(leaf))
    assert start.hop == 0 and start.needs_human_review is True
    by_id = graph.graph_search(db_session, p, str(leaf.id))
    assert by_id.groups[0].hits[0].needs_human_review is True
    by_title = graph.graph_search(db_session, p, leaf.title, types="event")
    assert [h.needs_human_review for h in by_title.groups[0].hits] == [True]
    # A chain that never ends in a visible event is a 404, not a loop.
    middle.attrs = {**middle.attrs, "duplicate_of": str(leaf.id)}
    db_session.flush()
    with pytest.raises(HTTPException) as exc:
        _hood(db_session, p, leaf, hops=1)
    assert _status(exc) == 404


def test_an_unflagged_link_is_not_marked(db_session):
    hub = _entity(db_session)
    _mention(db_session, _event(db_session, importance=0.5), hub)
    out = _hood(db_session, _owner(db_session), hub, hops=1)
    assert out.edges and not any(e.flagged for e in out.edges)


def test_a_nodes_hop_is_its_distance_over_the_links_returned(db_session):
    """Hop 1 takes its share (5 of 9) by rank, so the weakly linked neighbour comes in at
    hop 2 through an event; the closing pass then adds its direct link, and it reads hop 1."""
    p = _owner(db_session)
    hub = _entity(db_session)
    near = [_event(db_session, importance=0.9) for _ in range(5)]
    for ev in near:
        _mention(db_session, ev, hub)
    side = _entity(db_session)
    direct = _edge(db_session, hub, side, "correlates", weight="0.1")
    _mention(db_session, near[0], side)
    out = _hood(db_session, p, hub, hops=2, limit=10)
    nodes = {n.key: n for n in out.nodes}
    assert any(e.id == str(direct.id) for e in out.edges)
    assert nodes[_key(side)].hop == 1
    assert [n.hop for n in out.nodes] == sorted(n.hop for n in out.nodes)


def test_a_plan_without_intelligence_is_told_so(db_session):
    owner = _owner(db_session)
    made = users.create_user(
        db_session,
        owner,
        UserCreate(email=f"m6-{_nonce()}@example.test", display_name="Fam", reason="test"),
    )
    patch = AccessPatch(sections=["news", "themes"], hide_amounts=True, reason="grant")
    patch.overrides = {"intelligence": CapabilityOverride(enabled=False)}
    users.update_access(db_session, owner, made.detail, patch)
    p = access.resolve(db_session, made.detail)
    with pytest.raises(HTTPException) as exc:
        _hood(db_session, p, _entity(db_session))
    assert _status(exc) == 403 and exc.value.detail == access.NO_INTELLIGENCE
    with pytest.raises(HTTPException) as exc:
        graph_routes.get_graph_search(p, "oil")
    assert _status(exc) == 403 and exc.value.detail == access.NO_INTELLIGENCE
    with pytest.raises(HTTPException) as exc:
        graph_routes.get_graph_search(_viewer(db_session, ("performance",)), "oil")
    assert "needs the news, themes or calls section" in exc.value.detail
    with pytest.raises(HTTPException) as exc:  # not granted at all: the old sentence
        _hood(db_session, _viewer(db_session, ("themes",)), _entity(db_session))
    assert exc.value.detail == "section 'news' is not granted"


def test_a_currency_moves_over_the_sessions_an_equity_has(db_session):
    """A pair's feed stores weekend bars and a bar for the day still running: neither is a
    session. Sunday 2026-12-20: 1d is Thursday to Friday, 5d is the Friday before."""
    pair = Instrument(symbol=f"ZZ{_nonce()[:6].upper()}=X", exchange="TEST", asset_class="forex")
    fund = Instrument(symbol=f"ZF{_nonce()[:6].upper()}", exchange="TEST", asset_class="etf")
    db_session.add_all([pair, fund])
    db_session.flush()
    now = datetime(2026, 12, 20, 19, tzinfo=UTC)
    # 40 daily bars ending today 00:00, every calendar day; close = the day of the month.
    last = datetime(2026, 12, 20, tzinfo=UTC)
    _bars(db_session, pair, [(last - timedelta(days=i)).day for i in reversed(range(40))], last)
    for sessions, first in ((1, "2026-12-17"), (5, "2026-12-11"), (20, "2026-11-20")):
        move = geo._move(db_session, pair, pair.symbol, sessions, now)
        assert move.missing is None, move
        assert move.as_of.date().isoformat() == "2026-12-18"
        assert move.from_bar.date().isoformat() == first
        for day in (move.as_of, move.from_bar):
            assert day.weekday() < 5 and day.date() < now.date()
    assert geo._move(db_session, pair, pair.symbol, 1, now).return_pct == pytest.approx(
        (18 / 17 - 1) * 100, abs=1e-3
    )
    # On a weekday the bar of the day still running is left out too.
    monday = datetime(2026, 12, 14, 9, tzinfo=UTC)
    assert geo._move(db_session, pair, pair.symbol, 1, monday).as_of.date().isoformat() == (
        "2026-12-11"
    )
    # An exchange-traded reference is read as stored.
    _bars(db_session, fund, [1, 2, 3], last)
    assert geo._move(db_session, fund, fund.symbol, 1, now).as_of == last
    live = geo.map_markets(db_session, _owner(db_session), "5d")
    today = datetime.now(UTC).date()
    for cur in live.currencies:
        if cur.return_pct is not None and cur.symbol.endswith("=X"):
            for day in (cur.as_of, cur.from_bar):
                assert day.weekday() < 5 and day.date() < today, cur


def test_a_cancelled_read_is_a_503_with_one_sentence_and_nothing_else_is_caught():
    from sqlalchemy.exc import OperationalError

    slow = create_app(get_settings().model_copy(update={"api_statement_timeout_ms": 20}))

    def nap():
        with session_scope() as session:
            session.execute(text("SELECT pg_sleep(0.5)"))
        return {"slept": True}

    slow.get("/_probe/slow")(nap)
    slow.post("/_probe/slow")(nap)

    @slow.get("/_probe/broken")
    def broken():
        raise OperationalError("SELECT secret_column FROM t", {}, RuntimeError("connection lost"))

    probe = TestClient(slow, raise_server_exceptions=False)
    cancelled = probe.get("/_probe/slow")
    assert cancelled.status_code == 503
    assert cancelled.headers["content-type"].startswith("application/json")
    assert cancelled.json() == {"detail": "the read took too long"}
    assert "pg_sleep" not in cancelled.text
    assert probe.post("/_probe/slow").json() == {"slept": True}  # a mutation is not limited
    other = probe.get("/_probe/broken")
    assert other.status_code == 500 and "secret_column" not in other.text
    # A real read under a limit it cannot meet answers the same way.
    tiny = TestClient(
        create_app(get_settings().model_copy(update={"api_statement_timeout_ms": 1})),
        raise_server_exceptions=False,
    )
    real = tiny.get("/api/v1/map/events?hours=8784")
    assert real.status_code == 503 and real.json() == {"detail": "the read took too long"}
