"""`/api/v1` routes of P5 M6: the graph explorer and the world map (sova/api/v1/graph.py,
sova/api/v1/geo.py). Reads only. Sections, decided per endpoint:

| route                 | needs                                                           |
|-----------------------|-----------------------------------------------------------------|
| `/graph/neighborhood` | the start node's section; other node types withheld one by one  |
| `/graph/search`       | any of news, themes, calls; each type by the same rule          |
| `/map/events`         | news                                                            |
| `/map/markets`        | performance (market data, like the Desk's benchmark; no delay)  |
| `/map/links`          | themes                                                          |

Node types: events and entities need news, themes need themes, calls need calls.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query

from sova.api.v1 import geo, graph
from sova.api.v1.access import NO_INTELLIGENCE, Caller, News, Performance, Themes
from sova.api.v1.schemas import (
    GraphNeighborhood,
    GraphSearchOut,
    MapEventsOut,
    MapLinksOut,
    MapMarketsOut,
)
from sova.db import session_scope

router = APIRouter()


@router.get("/graph/neighborhood", response_model=GraphNeighborhood)
def get_graph_neighborhood(
    p: Caller,
    node_type: Annotated[str, Query(alias="type", max_length=20)],
    node_id: Annotated[str, Query(alias="id", max_length=64)],
    hops: Annotated[int, Query(ge=1, le=graph.MAX_HOPS)] = graph.DEFAULT_HOPS,
    relations: Annotated[str | None, Query(max_length=400)] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    include_duplicates: bool = False,
    limit: Annotated[int, Query(ge=graph.MIN_NODE_CAP, le=graph.NODE_CAP)] = graph.NODE_CAP,
) -> GraphNeighborhood:
    """A bounded ego network: up to `hops` (1-3) from one node, at most `limit` nodes and
    four edges per node (1,200 at most), in a fixed order, with what was left out counted.
    `relations`: a comma list of relation keys (default: all). `since` / `until` bound
    events and calls. Folded near-duplicate events are hidden unless `include_duplicates`."""
    with session_scope() as session:
        return graph.neighborhood(
            session,
            p,
            node_type,
            node_id,
            hops=hops,
            relations=relations,
            since=since,
            until=until,
            include_duplicates=include_duplicates,
            limit=limit,
        )


@router.get("/graph/search", response_model=GraphSearchOut)
def get_graph_search(
    p: Caller,
    q: Annotated[str, Query(max_length=200)] = "",
    types: Annotated[str | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = graph.SEARCH_LIMIT,
) -> GraphSearchOut:
    """A start node for the graph: entities by name or alias, events by headline, themes by
    title, calls by symbol or agent, any of them by a pasted id."""
    if not graph.allowed_types(p):
        granted = any(section in p.sections for section in set(graph.SECTION.values()))
        raise HTTPException(
            status_code=403,
            detail=NO_INTELLIGENCE
            if granted
            else "the graph needs the news, themes or calls section",
        )
    with session_scope() as session:
        return graph.graph_search(session, p, q, types, limit)


@router.get("/map/events", response_model=MapEventsOut)
def get_map_events(
    p: News,
    since: datetime | None = None,
    until: datetime | None = None,
    min_importance: Annotated[float | None, Query(ge=0, le=1)] = None,
    theme: Annotated[str | None, Query(max_length=64)] = None,
    event_type: Annotated[str | None, Query(alias="type", max_length=100)] = None,
    hours: Annotated[int | None, Query(ge=1, le=24 * 366)] = None,
) -> MapEventsOut:
    """Events by the country they happened in, with the share of events that carry no
    country. `hours`: the window's length, ending at the newest instant the caller may read
    (a plan delay moves the window back, it never empties it); else `since` / `until`
    (default: the last 7 days)."""
    with session_scope() as session:
        return geo.map_events(
            session,
            p,
            since=since,
            until=until,
            min_importance=min_importance,
            theme=theme,
            event_type=event_type,
            hours=hours,
        )


@router.get("/map/markets", response_model=MapMarketsOut)
def get_map_markets(p: Performance, window: Literal["1d", "5d", "20d"] = "5d") -> MapMarketsOut:
    """The measured return of each country's reference instrument and of each currency
    against the dollar, from stored daily bars, each dated by its bars."""
    with session_scope() as session:
        return geo.map_markets(session, p, window)


@router.get("/map/links", response_model=MapLinksOut)
def get_map_links(p: Themes, theme: Annotated[str, Query(max_length=64)]) -> MapLinksOut:
    """One theme on the map: the countries its events happened in or name, and the stored
    links between two of them, each labelled inferred (a model) or computed (code)."""
    with session_scope() as session:
        return geo.map_links(session, p, theme)
