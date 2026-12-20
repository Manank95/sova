"""The world map (P5 plan §9): only what the stored data supports.

Three layers, each from rows Sova already has; nothing here fetches, estimates or fills a
gap, and nothing is described as money moving between countries (no such data is stored;
the candidate sources are evaluated in docs/research/flow-sources-2026-12.md).

- **Event heat** (`map_events`, section `news`): events of the news stream (`news._base`:
  ingested, folded copies left out, inside the caller's delay) counted by `geo.country`, the
  ISO alpha-2 code the canonicalizer and the GDELT adapter write (where it happened). The
  heat is the sum of triage importance; an untriaged event counts in `events` and adds
  nothing to `score`. About 30 % of events carry a country: the response says how many in
  the window do not, and names codes that are no country on the map (`geo_codes`).
- **Market move** (`map_markets`, section `performance`): the measured return over 1, 5 or
  20 sessions of one reference instrument per country (`MARKET_REFERENCES`) and of each
  currency against the dollar (`CURRENCY_REFERENCES`), from stored daily bars, each with
  the date of the bars used. A country whose instrument has no bars stored says so. It is
  market data, the same kind of figure as the Desk's benchmark return, so it is gated by
  `performance` like the Desk and carries no intelligence delay: a plan delay is about the
  engine's conclusions, and prices are not the engine's.
- **Theme overlay** (`map_links`, section `themes`): for one theme, the countries its
  events happened in or name, and the stored edges that join two different countries
  through one of its events, or between two country entities in research done on one of
  its events. Each is labelled `inferred` (written by a model) or `computed` (by code),
  with its rationale, which is model-written text and returned as a plain string.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from sova.api.v1 import calls as call_views
from sova.api.v1 import graph as graph_views
from sova.api.v1 import news as news_views
from sova.api.v1 import theme_views
from sova.api.v1.access import Principal, visible_before
from sova.api.v1.geo_codes import ISO_3166_1, NOT_COUNTRIES, lookup
from sova.api.v1.graph import LABEL_CAP as TITLE_CAP
from sova.api.v1.graph import RATIONALE_CAP, _capped, _clip, _seen_importance_sql
from sova.api.v1.schemas import (
    CountryRef,
    EventRef,
    MapCountryEvents,
    MapCountryMarket,
    MapCountryTouch,
    MapCoverage,
    MapCurrencyMove,
    MapEventsOut,
    MapLink,
    MapLinksOut,
    MapMarketsOut,
    MapUnmapped,
    MarketReference,
    ThemeRef,
)
from sova.models import AgentRun, Bar, Edge, Entity, Event, EventEntity, Instrument, ThemeEvent

DEFAULT_WINDOW = timedelta(days=7)
MAX_WINDOW = timedelta(days=366)
TOP_EVENTS = 3
WINDOWS = {"1d": 1, "5d": 5, "20d": 20}
STALE_AFTER = timedelta(days=5)  # a last bar older than this is flagged (weekends + a holiday)
LINKS_CAP = 200
FOREX = "forex"  # instruments.asset_class of a currency pair
NEEDS_NEWS = (
    "The links between its countries rest on single events and what was written about them: "
    "they are part of the news section."
)
MISSING_COUNTRY_WINDOW = timedelta(days=30)  # "events but no reference" looks this far back


@dataclass(frozen=True)
class MarketRef:
    country: str  # ISO alpha-2
    symbol: str | None  # None: no reference instrument chosen
    basis: str
    source: str


# One instrument per country, the only place this mapping lives. A US-listed iShares MSCI
# country fund where Sova has no local index; its return is in USD, so it includes the
# currency's move. Only rows whose bars are stored produce a figure (2026-12-20: US, IN,
# JP, CN); the others are listed so the map can name what is missing.
_ISHARES = "iShares MSCI {} ETF, US-listed; the return is in USD and includes the currency"
MARKET_REFERENCES: tuple[MarketRef, ...] = (
    MarketRef("US", "SPY", "USD", "SPDR S&P 500 ETF: the book's benchmark on the Desk"),
    MarketRef(
        "IN", "^NSEI", "INR, index points", "NIFTY 50, NSE's benchmark index (local currency)"
    ),
    MarketRef("JP", "EWJ", "USD", _ISHARES.format("Japan")),
    MarketRef("CN", "FXI", "USD", "iShares China Large-Cap ETF, US-listed; in USD"),
    MarketRef("GB", "EWU", "USD", _ISHARES.format("United Kingdom")),
    MarketRef("DE", "EWG", "USD", _ISHARES.format("Germany")),
    MarketRef("FR", "EWQ", "USD", _ISHARES.format("France")),
    MarketRef("CA", "EWC", "USD", _ISHARES.format("Canada")),
    MarketRef("AU", "EWA", "USD", _ISHARES.format("Australia")),
    MarketRef("BR", "EWZ", "USD", _ISHARES.format("Brazil")),
    MarketRef("MX", "EWW", "USD", _ISHARES.format("Mexico")),
    MarketRef("KR", "EWY", "USD", _ISHARES.format("South Korea")),
    MarketRef("TW", "EWT", "USD", _ISHARES.format("Taiwan")),
    MarketRef("IL", "EIS", "USD", _ISHARES.format("Israel")),
    MarketRef("SA", "KSA", "USD", _ISHARES.format("Saudi Arabia")),
    MarketRef("AE", "UAE", "USD", _ISHARES.format("UAE")),
    MarketRef("QA", "QAT", "USD", _ISHARES.format("Qatar")),
    MarketRef("TR", "TUR", "USD", _ISHARES.format("Turkey")),
    MarketRef("RU", None, "", "no reference instrument chosen"),
    MarketRef("IR", None, "", "no reference instrument chosen"),
    MarketRef("IQ", None, "", "no reference instrument chosen"),
    MarketRef("UA", None, "", "no reference instrument chosen"),
    MarketRef("VE", None, "", "no reference instrument chosen"),
)

# The euro area in 2026 (Bulgaria joined on 1 January 2026).
EURO_AREA = (
    "AT", "BE", "BG", "CY", "DE", "EE", "ES", "FI", "FR", "GR", "HR",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PT", "SI", "SK",
)  # fmt: skip


@dataclass(frozen=True)
class CurrencyRef:
    currency: str
    name: str
    symbol: str  # the stored pair
    inverted: bool  # the pair is quoted as currency per USD: its rise is the currency's fall
    countries: tuple[str, ...]
    note: str = ""


CURRENCY_REFERENCES: tuple[CurrencyRef, ...] = (
    CurrencyRef("EUR", "Euro", "EURUSD=X", False, EURO_AREA),
    CurrencyRef("GBP", "British pound", "GBPUSD=X", False, ("GB",)),
    CurrencyRef("JPY", "Japanese yen", "USDJPY=X", True, ("JP",)),
    CurrencyRef("INR", "Indian rupee", "USDINR=X", True, ("IN",)),
    CurrencyRef("CNY", "Chinese yuan", "USDCNY=X", True, ("CN",)),
    CurrencyRef(
        "USD",
        "US dollar",
        "DX-Y.NYB",
        False,
        ("US",),
        "the US dollar index: the dollar against six currencies, mostly the euro",
    ),
)


def country_ref(code: str) -> CountryRef | None:
    found = lookup(code)
    if found is None:
        return None
    iso3, numeric, name = found
    return CountryRef(code=code.upper(), iso3=iso3, numeric=numeric, name=name)


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


def _code(value: Any) -> str:
    return str(value or "").strip().upper()


def _pct(share: float) -> str:
    return f"{round(share * 100)} %"


# --------------------------------------------------------------------- event heat
def _event_where(
    session: Session,
    p: Principal,
    cutoff: datetime | None,
    since: datetime,
    until: datetime,
    min_importance: float | None,
    theme: str | None,
    event_type: str | None,
) -> list:
    """The news stream's own filters (`news.events_page`), for one window."""
    where = news_views._base(cutoff)
    where += [Event.discovered_at >= since, Event.discovered_at <= until]
    if min_importance is not None:
        where.append(Event.importance >= Decimal(str(min_importance)))
        if cutoff is not None:
            where.append(Event.triaged_at <= cutoff)
    if theme:
        try:
            theme_id = uuid.UUID(theme)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="theme must be a theme id") from exc
        graph_views.require(p, "themes")
        member = select(ThemeEvent.event_id).where(ThemeEvent.theme_id == theme_id)
        if cutoff is not None:
            member = member.where(ThemeEvent.created_at <= cutoff)
        where.append(Event.id.in_(member))
    if event_type:
        kind = event_type.strip()[:100]
        column = news_views._type_column(cutoff)
        where.append(or_(column == kind, column.like(news_views._like(kind) + ".%", escape="\\")))
    return where


def map_events(
    session: Session,
    p: Principal,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    min_importance: float | None = None,
    theme: str | None = None,
    event_type: str | None = None,
    hours: int | None = None,
    now: datetime | None = None,
) -> MapEventsOut:
    """`hours`: the window's length, ending at the newest instant the caller may read (now,
    or a plan delay's cutoff), so "the last 24 hours" means the same span under any delay.
    Otherwise `since` / `until` (default: the 7 days before that instant)."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    notes: list[str] = []
    newest = min(now, cutoff) if cutoff is not None else now
    if hours is not None:
        until, since = newest, newest - timedelta(hours=hours)
    else:
        until = min(_aware(until) or newest, newest)
        since = _aware(since) or until - DEFAULT_WINDOW
    if since > until:
        raise HTTPException(status_code=422, detail="since is after until")
    if until - since > MAX_WINDOW:
        since = until - MAX_WINDOW
        notes.append(
            f"The window is limited to {MAX_WINDOW.days} days; it starts {since:%Y-%m-%d}."
        )
    where = _event_where(session, p, cutoff, since, until, min_importance, theme, event_type)
    country = Event.geo["country"].astext
    importance = _seen_importance_sql(cutoff)
    counts: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0.0])
    without = 0
    for code, n, triaged, score in session.execute(
        select(
            country, func.count(), func.count(importance), func.coalesce(func.sum(importance), 0)
        )
        .where(*where)
        .group_by(country)
    ):
        code = _code(code)
        if not code:
            without += int(n)
            continue
        row = counts[code]
        row[0] += int(n)
        row[1] += int(triaged)
        row[2] += float(score)
    with_country = sum(int(row[0]) for row in counts.values())
    total = with_country + without
    mapped = {code: row for code, row in counts.items() if lookup(code)}
    unmapped = [
        MapUnmapped(
            code=code,
            events=int(row[0]),
            why=NOT_COUNTRIES.get(code, "not an ISO 3166-1 country code"),
        )
        for code, row in sorted(counts.items(), key=lambda kv: (-kv[1][0], kv[0]))
        if code not in mapped
    ]
    top = _top_events(session, where, cutoff, list(mapped)) if mapped else {}
    countries = []
    for code, (n, triaged, score) in sorted(
        mapped.items(), key=lambda kv: (-kv[1][2], -kv[1][0], kv[0])
    ):
        ref = country_ref(code)
        assert ref is not None
        countries.append(
            MapCountryEvents(
                **ref.model_dump(),
                events=int(n),
                triaged=int(triaged),
                score=round(float(score), 3),
                share=round(n / with_country, 4) if with_country else 0.0,
                top=top.get(code, []),
            )
        )
    share = with_country / total if total else 0.0
    if total:
        note = (
            f"{_pct(share)} of the {total:,} events in this window carry a country; "
            f"the other {_pct(1 - share)} ({without:,}) are not on the map."
        )
    else:
        note = "No events in this window."
    if unmapped:
        names = ", ".join(f"{u.code} ({u.events:,})" for u in unmapped)
        note += f" Codes that are no country on the map are counted, not drawn: {names}."
    return MapEventsOut(
        since=since,
        until=until,
        countries=countries,
        coverage=MapCoverage(
            events=total,
            with_country=with_country,
            without_country=without,
            share_with_country=round(share, 4),
            unmapped=unmapped,
            note=note,
        ),
        max_score=max((c.score for c in countries), default=0.0),
        delayed_until=cutoff,
        notes=notes,
    )


def _top_events(
    session: Session, where: list, cutoff: datetime | None, codes: list[str]
) -> dict[str, list[EventRef]]:
    country = Event.geo["country"].astext
    importance = _seen_importance_sql(cutoff)
    stmt = select(
        Event.id,
        country.label("code"),
        Event.title,
        Event.occurred_at,
        Event.discovered_at,
        importance.label("importance"),
        Event.attrs["injection_flag"].label("flag"),
    ).where(*where, country.in_(codes))
    rows = session.execute(
        _capped(
            stmt,
            country,
            (func.coalesce(importance, -1).desc(), Event.discovered_at.desc(), Event.id),
            TOP_EVENTS,
        )
    ).all()
    out: dict[str, list[EventRef]] = defaultdict(list)
    for r in sorted(rows, key=lambda r: (r.code, r.rn)):
        out[_code(r.code)].append(
            EventRef(
                id=str(r.id),
                title=_clip(r.title, TITLE_CAP)[0],
                occurred_at=r.occurred_at,
                discovered_at=r.discovered_at,
                importance=float(r.importance) if r.importance is not None else None,
                needs_human_review=bool(r.flag),
            )
        )
    return out


# -------------------------------------------------------------------- market move
def _instruments(session: Session, symbols: list[str]) -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    for inst in session.execute(
        select(Instrument)
        .where(Instrument.symbol.in_(symbols))
        .order_by(Instrument.is_active.desc(), Instrument.exchange)
    ).scalars():
        out.setdefault(inst.symbol, inst)
    return out


@dataclass(frozen=True)
class Move:
    return_pct: float | None
    as_of: datetime | None
    from_bar: datetime | None
    missing: str | None
    stale: bool


def _move(
    session: Session,
    inst: Instrument | None,
    symbol: str,
    sessions: int,
    now: datetime,
    inverted: bool = False,
) -> Move:
    """The change over the last `sessions` stored daily bars: close of the newest bar
    against the close `sessions` bars earlier. Nothing is filled when bars are missing.

    A currency pair's feed also stores Saturday and Sunday bars and a bar for the UTC day
    still running; an exchange-traded reference has neither. Those bars are left out for
    `forex` instruments, so "5 sessions" is five weekday closes for a currency as it is for
    an index or a fund, and the newest close is a finished day's."""
    if inst is None:
        return Move(None, None, None, f"{symbol} is not an instrument Sova stores", False)
    need = sessions + 1
    weekdays_only = inst.asset_class == FOREX
    rows = session.execute(
        select(Bar.ts, Bar.close)
        .where(Bar.instrument_id == inst.id, Bar.timeframe == "1d", Bar.ts <= now)
        .order_by(Bar.ts.desc())
        # Seven stored bars a week hold five weekday ones; a few more for today's bar.
        .limit(need * 7 // 5 + 6 if weekdays_only else need)
    ).all()
    if weekdays_only:
        today = now.astimezone(UTC).date()
        rows = [
            r for r in rows if (day := r.ts.astimezone(UTC).date()) < today and day.weekday() < 5
        ][:need]
    if not rows:
        return Move(None, None, None, f"no daily bars stored for {symbol}", False)
    last_ts, last = rows[0]
    if len(rows) < sessions + 1:
        return Move(None, last_ts, None, f"only {len(rows)} daily bars stored for {symbol}", False)
    first_ts, first = rows[-1]
    if not first or not last:
        return Move(None, last_ts, first_ts, f"a zero close in the bars of {symbol}", False)
    ratio = float(first) / float(last) if inverted else float(last) / float(first)
    return Move(round((ratio - 1) * 100, 3), last_ts, first_ts, None, now - last_ts > STALE_AFTER)


def map_markets(
    session: Session, p: Principal, window: str = "5d", now: datetime | None = None
) -> MapMarketsOut:
    if window not in WINDOWS:
        raise HTTPException(status_code=422, detail="window must be 1d, 5d or 20d")
    now = now or datetime.now(UTC)
    sessions = WINDOWS[window]
    symbols = [r.symbol for r in MARKET_REFERENCES if r.symbol] + [
        c.symbol for c in CURRENCY_REFERENCES
    ]
    found = _instruments(session, symbols)
    countries = []
    stale: list[str] = []
    for ref in MARKET_REFERENCES:
        cref = country_ref(ref.country)
        assert cref is not None, ref.country
        if ref.symbol is None:
            countries.append(
                MapCountryMarket(
                    **cref.model_dump(),
                    reference=MarketReference(symbol="", basis="", source=ref.source),
                    missing=ref.source,
                )
            )
            continue
        inst = found.get(ref.symbol)
        move = _move(session, inst, ref.symbol, sessions, now)
        if move.stale:
            stale.append(ref.symbol)
        countries.append(
            MapCountryMarket(
                **cref.model_dump(),
                reference=MarketReference(
                    symbol=ref.symbol,
                    name=inst.name if inst is not None else None,
                    basis=ref.basis,
                    source=ref.source,
                ),
                return_pct=move.return_pct,
                as_of=move.as_of,
                from_bar=move.from_bar,
                sessions=sessions,
                stale=move.stale,
                missing=move.missing,
            )
        )
    currencies = []
    for cur in CURRENCY_REFERENCES:
        move = _move(session, found.get(cur.symbol), cur.symbol, sessions, now, cur.inverted)
        if move.stale:
            stale.append(cur.symbol)
        currencies.append(
            MapCurrencyMove(
                currency=cur.currency,
                name=cur.name,
                symbol=cur.symbol,
                countries=list(cur.countries),
                return_pct=move.return_pct,
                as_of=move.as_of,
                from_bar=move.from_bar,
                stale=move.stale,
                missing=move.missing,
                note=cur.note
                or (
                    f"{cur.symbol} is quoted as {cur.currency} per dollar: shown inverted, "
                    f"so a rise is the {cur.name} gaining against the dollar"
                    if cur.inverted
                    else f"{cur.symbol} is quoted as dollars per {cur.currency}"
                ),
            )
        )
    notes = [
        "Each value is the change between two stored daily closes, "
        f"{sessions} session{'s' if sessions > 1 else ''} apart, dated by its last bar. "
        "Markets close on different days, so the dates differ by country.",
        "For a currency pair, weekend bars and the bar of the day still running are left out.",
    ]
    if stale:
        notes.append(
            f"The newest bar is more than {STALE_AFTER.days} days old for: {', '.join(stale)}."
        )
    return MapMarketsOut(
        window=window,  # type: ignore[arg-type]
        sessions=sessions,
        countries=countries,
        currencies=currencies,
        # Which countries have events is the news section's to say, as of the caller's delay.
        without_reference=_without_reference(session, visible_before(p, now) or now)
        if p.can_see("news")
        else [],
        notes=notes,
    )


def _without_reference(session: Session, now: datetime) -> list[CountryRef]:
    """Countries with events in the 30 days before `now` (the caller's cutoff under a plan
    delay) that the reference table does not list."""
    listed = {r.country for r in MARKET_REFERENCES}
    country = Event.geo["country"].astext
    codes = session.execute(
        select(country)
        .where(
            Event.discovered_at >= now - MISSING_COUNTRY_WINDOW,
            Event.discovered_at <= now,
            country.is_not(None),
            ~Event.attrs.has_key("duplicate_of"),
        )
        .group_by(country)
    ).scalars()
    out = []
    for code in sorted({_code(c) for c in codes} - listed):
        ref = country_ref(code)
        if ref is not None:
            out.append(ref)
    return out


# ----------------------------------------------------------------- theme overlay
def map_links(
    session: Session, p: Principal, raw_theme: str, now: datetime | None = None
) -> MapLinksOut:
    cutoff = visible_before(p, now)
    theme = theme_views.get_theme(session, raw_theme, cutoff)
    title = call_views.theme_titles(
        session, [(theme.id, theme.title, theme.last_analysed_at)], cutoff
    )
    member = select(ThemeEvent.event_id).where(
        ThemeEvent.theme_id == theme.id, ThemeEvent.role == "current"
    )
    if cutoff is not None:
        member = member.where(ThemeEvent.created_at <= cutoff)
    events_stmt = select(
        Event.id,
        Event.geo["country"].astext.label("code"),
        Event.attrs["injection_flag"].label("flag"),
    ).where(Event.id.in_(member))
    if cutoff is not None:
        events_stmt = events_stmt.where(Event.discovered_at <= cutoff)
    located_at: dict[uuid.UUID, str] = {}
    located: dict[str, set[uuid.UUID]] = defaultdict(set)
    flagged: set[uuid.UUID] = set()
    for event_id, code, flag in session.execute(events_stmt):
        located_at[event_id] = _code(code)
        if _code(code):
            located[_code(code)].add(event_id)
        if flag:
            flagged.add(event_id)
    ids = list(located_at)
    if ids:  # a folded copy carries the flag of the event it was folded into
        reader = graph_views.Reader(session, graph_views.Ctx(cutoff, None, None, True), set())
        flagged |= reader.inherited_flags(i for i in ids if i not in flagged)

    countries_of = _country_entities(session, cutoff)
    mentioned: dict[str, set[uuid.UUID]] = defaultdict(set)
    if ids and countries_of:
        for event_id, entity_id in session.execute(
            select(EventEntity.event_id, EventEntity.entity_id).where(
                EventEntity.event_id.in_(ids), EventEntity.entity_id.in_(list(countries_of))
            )
        ):
            mentioned[countries_of[entity_id]].add(event_id)

    links: list[MapLink] = []
    if ids and countries_of:
        links += _event_links(session, cutoff, located_at, countries_of, mentioned, flagged)
        links += _entity_links(session, cutoff, ids, countries_of, flagged)
        # Research on one of its events named both ends: the theme touches them, so the
        # line is never left without its countries.
        for link in links:
            if link.via == "entity" and link.event_id:
                for code in (link.source, link.target):
                    mentioned[code].add(uuid.UUID(link.event_id))
    # A link with an end that is no country on the map (the EU) is never drawn: it leaves
    # before the cap, so the cap counts links that can be shown. Heaviest first, then newest.
    links = [link for link in links if lookup(link.source) and lookup(link.target)]
    links.sort(
        key=lambda link: (
            -(link.weight or 0),
            -(link.created_at.timestamp() if link.created_at else float("-inf")),
            link.id,
        )
    )
    notes = []
    if not p.can_see("news"):
        # A link names its event and carries text written about it: both are the news
        # section's. Without it the theme keeps its countries and their counts.
        if links:
            notes.append(NEEDS_NEWS)
        links = []
    if len(links) > LINKS_CAP:
        notes.append(f"Showing the {LINKS_CAP} heaviest of {len(links)} links.")
        links = links[:LINKS_CAP]
    touched = sorted(set(located) | set(mentioned))
    out_countries, unmapped = [], []
    for code in touched:
        ref = country_ref(code)
        if ref is None:
            n = len(located.get(code, set()) | mentioned.get(code, set()))
            unmapped.append(
                MapUnmapped(
                    code=code,
                    events=n,
                    why=NOT_COUNTRIES.get(code, "not an ISO 3166-1 country code"),
                )
            )
            continue
        out_countries.append(
            MapCountryTouch(
                **ref.model_dump(),
                located=len(located.get(code, ())),
                mentioned=len(mentioned.get(code, ())),
            )
        )
    out_countries.sort(key=lambda c: (-(c.located + c.mentioned), c.code))
    if not ids:
        notes.append("This theme has no events visible to you.")
    elif not located:
        notes.append("None of this theme's events carries a country.")
    return MapLinksOut(
        theme=ThemeRef(id=str(theme.id), ref=theme_views.ref_of(theme.id), title=title[theme.id]),
        countries=out_countries,
        links=links,
        unmapped=unmapped,
        delayed_until=cutoff,
        notes=notes,
    )


def _country_entities(session: Session, cutoff: datetime | None) -> dict[uuid.UUID, str]:
    """entity id -> ISO alpha-2 of the seed pack's country entities."""
    stmt = select(Entity.id, Entity.canonical["iso2"].astext).where(Entity.kind == "country")
    if cutoff is not None:
        stmt = stmt.where(Entity.created_at <= cutoff)
    return {eid: _code(code) for eid, code in session.execute(stmt) if _code(code)}


def _link(
    edge: Edge, source: str, target: str, via: str, event_id: Any = None, flagged: bool = False
) -> MapLink:
    rationale, cut = _clip(edge.rationale, RATIONALE_CAP)
    return MapLink(
        id=str(edge.id),
        source=source,
        target=target,
        relation=edge.relation,
        kind="computed" if edge.created_by_kind == "system" else "inferred",
        created_by_kind=edge.created_by_kind,
        created_by_id=edge.created_by_id,
        via=via,  # type: ignore[arg-type]
        event_id=str(event_id) if event_id else None,
        weight=float(edge.weight) if edge.weight is not None else None,
        rationale=rationale,
        rationale_truncated=cut,
        flagged=flagged,
        created_at=edge.created_at,
    )


def _event_links(
    session: Session,
    cutoff: datetime | None,
    located_at: dict[uuid.UUID, str],
    countries_of: dict[uuid.UUID, str],
    mentioned: dict[str, set[uuid.UUID]],
    flagged: set[uuid.UUID],
) -> list[MapLink]:
    """Stored edges between one of the theme's events and a country entity. An edge to the
    country the event happened in is no arc; it counts the event as naming that country."""
    ids = list(located_at)
    entities = list(countries_of)
    stmt = select(Edge).where(
        or_(
            and_(
                Edge.src_type == "event",
                Edge.src_id.in_(ids),
                Edge.dst_type == "entity",
                Edge.dst_id.in_(entities),
            ),
            and_(
                Edge.dst_type == "event",
                Edge.dst_id.in_(ids),
                Edge.src_type == "entity",
                Edge.src_id.in_(entities),
            ),
        )
    )
    if cutoff is not None:
        stmt = stmt.where(Edge.created_at <= cutoff)
    out = []
    for edge in session.execute(stmt).scalars():
        from_event = edge.src_type == "event"
        event_id = edge.src_id if from_event else edge.dst_id
        country = countries_of[edge.dst_id if from_event else edge.src_id]
        mentioned[country].add(event_id)
        where = located_at.get(event_id) or ""
        if not where or where == country:
            continue
        source, target = (where, country) if from_event else (country, where)
        out.append(_link(edge, source, target, "event", event_id, event_id in flagged))
    return out


def _entity_links(
    session: Session,
    cutoff: datetime | None,
    ids: list[uuid.UUID],
    countries_of: dict[uuid.UUID, str],
    flagged: set[uuid.UUID],
) -> list[MapLink]:
    """Country-to-country edges written by a research swarm run on one of the theme's
    events (the run is named in the edge's evidence, and the run names its event)."""
    entities = list(countries_of)
    stmt = select(Edge).where(
        Edge.src_type == "entity",
        Edge.dst_type == "entity",
        Edge.src_id.in_(entities),
        Edge.dst_id.in_(entities),
        Edge.src_id != Edge.dst_id,
        Edge.evidence.has_key("swarm_run_id"),
    )
    if cutoff is not None:
        stmt = stmt.where(Edge.created_at <= cutoff)
    edges = list(session.execute(stmt).scalars())
    runs: dict[uuid.UUID, list[Edge]] = defaultdict(list)
    for edge in edges:
        try:
            runs[uuid.UUID(str((edge.evidence or {}).get("swarm_run_id")))].append(edge)
        except ValueError:
            continue
    if not runs:
        return []
    wanted = {str(i) for i in ids}
    marked = {str(i) for i in flagged}
    out = []
    for run, event_id in session.execute(
        select(AgentRun.id, AgentRun.input["event_id"].astext).where(AgentRun.id.in_(list(runs)))
    ):
        if event_id not in wanted:
            continue
        for edge in runs[run]:
            source, target = countries_of[edge.src_id], countries_of[edge.dst_id]
            if source != target:
                out.append(_link(edge, source, target, "entity", event_id, event_id in marked))
    return out


def unmapped_codes(session: Session) -> dict[str, int]:
    """Every `geo.country` value stored on an event that is no ISO 3166-1 code, with its
    count (the mapping check of tests/test_graph_map.py and `sova doctor`-style reads)."""
    country = Event.geo["country"].astext
    out = {}
    for code, n in session.execute(
        select(country, func.count()).where(Event.geo.has_key("country")).group_by(country)
    ):
        if _code(code) and _code(code) not in ISO_3166_1:
            out[_code(code)] = int(n)
    return out
