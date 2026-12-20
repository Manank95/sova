"""Themes: the cross-event layer as the dashboard reads it (P5 plan §6.4,
docs/design/themes.md), and the one mutation on it, the merge.

Nothing about a theme is computed here. Watch hit rates are `themes.watch_hit_rates` and
item statuses `themes.watch_item_status`, the two `sova themes show` prints; the GDELT
reading is the stored `theme_attention` row worded by `theme_attention.format_attention`;
linked exposure is the `news_theme_exposure` risk check's own figure
(`portfolio.news_theme_bars`); duplicates are `themes.similar_theme_pairs` and a merge is
`themes.merge_themes`, the function behind `sova themes merge`.

Themes belong to the shared engine: the `themes` section decides, not a portfolio. Three
fields come from other sections and are None without them: `exposure` (`portfolio`),
`positions` (`positions`), `calls` / `open_calls` (`calls`); history links and watch-hit
headlines are events and need `news`.

Under a plan delay (`access.visible_before`) a theme created later is absent, events,
hits, calls and readings that came later are left out, and when the latest analysis is
later than the cutoff its text is withheld (`analysis_withheld`): each analysis
overwrites the last, so the reading as it stood at the cutoff is not stored on the row.
The title is part of that analysis: a withheld theme is named by its newest analysis the
caller may see (`calls.theme_titles`), and `last_event_at` is its newest VISIBLE event.

Titles, summaries, chains and watch items are model-written and quote headlines; matched
headlines are fetched text. All of it is returned as plain strings (lessons/0002).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.orm import Session, defer

from sova.api.v1 import calls as call_views
from sova.api.v1 import news as news_views
from sova.api.v1.access import Principal, ledger_text, money, visible_before
from sova.api.v1.rows import clamp, decode_cursor, encode_cursor
from sova.api.v1.schemas import (
    AffectedOut,
    AttentionOut,
    DuplicateSide,
    EventRef,
    ExposureBar,
    HistoryLink,
    MergeCheck,
    MutationResult,
    ThemeDetail,
    ThemeDuplicate,
    ThemeDuplicatesOut,
    ThemeEventPage,
    ThemeEventRow,
    ThemeMergeBody,
    ThemePosition,
    ThemeReading,
    ThemeRef,
    ThemeRow,
    ThemesOut,
    ThemeWatchOut,
    WatchHitOut,
    WatchItemOut,
    WatchNextOut,
    WatchRate,
)
from sova.intelligence import themes as engine
from sova.intelligence.theme_attention import FRESH_H, format_attention
from sova.models import (
    Agent,
    AgentRun,
    Decision,
    Event,
    Fill,
    Lot,
    Order,
    Portfolio,
    Prediction,
    Signal,
    Theme,
    ThemeEvent,
)
from sova.models.themes import ThemeAttention, ThemeWatchItem

RECENT = timedelta(hours=72)  # the theme layer's own candidate window
CALLS_CAP = 100
WATCH_CAP = 200
ATTENTION_POINTS = 60
DEFAULT_MIN_SIMILARITY = 0.55  # `sova themes duplicates --min-similarity`


def ref_of(theme_id: Any) -> str:
    return f"T-{str(theme_id)[:8]}"


def theme_ref(theme: Theme, title: str | None = None) -> ThemeRef:
    """`title` is the one the caller may read (`_titles`) when a plan delay applies."""
    return ThemeRef(id=str(theme.id), ref=ref_of(theme.id), title=title or theme.title)


def _titles(session: Session, themes: list[Theme], cutoff: datetime | None) -> dict[Any, str]:
    return call_views.theme_titles(
        session, [(t.id, t.title, t.last_analysed_at) for t in themes], cutoff
    )


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _ts(value: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    return ts if ts is None or ts.tzinfo else ts.replace(tzinfo=UTC)


def _event_ref(e: Event, cutoff: datetime | None = None) -> EventRef:
    return EventRef(
        id=str(e.id),
        title=e.title,
        occurred_at=e.occurred_at,
        discovered_at=e.discovered_at,
        importance=news_views.seen_importance(e, cutoff),  # triage's: follows the delay
        needs_human_review=news_views.flagged(e.attrs),  # a safety flag: never does
    )


def get_theme(session: Session, raw_id: str, cutoff: datetime | None) -> Theme:
    """404 for an id that is not a theme this caller may see (never a 403: under a plan
    delay the existence of a newer theme is not confirmed)."""
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="id must be a UUID") from exc
    stmt = select(Theme).where(Theme.id == ident).options(defer(Theme.embedding))
    if cutoff is not None:
        stmt = stmt.where(Theme.created_at <= cutoff)
    theme = session.execute(stmt).scalar_one_or_none()
    if theme is None:
        raise HTTPException(status_code=404, detail="no such theme")
    return theme


# ------------------------------------------------------------------- shared lookups
def _event_counts(
    session: Session, ids: list, now: datetime, cutoff: datetime | None
) -> dict[Any, tuple[int, int, datetime | None]]:
    """theme id -> (its own events, those discovered in the last 72 hours, when the
    newest of them was discovered), counting only what the caller may see."""
    if not ids:
        return {}
    edge = (cutoff or now) - RECENT
    stmt = (
        select(
            ThemeEvent.theme_id,
            func.count(),
            func.count().filter(Event.discovered_at >= edge),
            func.max(Event.discovered_at),
        )
        .join(Event, Event.id == ThemeEvent.event_id)
        .where(ThemeEvent.theme_id.in_(ids), ThemeEvent.role == "current")
        .group_by(ThemeEvent.theme_id)
    )
    if cutoff is not None:
        stmt = stmt.where(Event.discovered_at <= cutoff, ThemeEvent.created_at <= cutoff)
    return {tid: (int(n), int(recent), newest) for tid, n, recent, newest in session.execute(stmt)}


def attention_out(row: ThemeAttention | None, now: datetime) -> AttentionOut:
    """A stored reading, with the three faults kept apart (lessons/0026): `empty` is not
    `throttled` is not `error`; `none` means the theme has never been read."""
    if row is None:
        return AttentionOut(status="none", text="no GDELT reading yet")
    ok = row.status == "ok" and row.volume_latest is not None
    return AttentionOut(
        status=row.status,
        fetched_at=row.fetched_at,
        fresh=now - timedelta(hours=FRESH_H) <= row.fetched_at <= now,
        timespan=row.timespan,
        coverage_pct=_f(row.volume_latest) if ok else None,
        coverage_ratio=_f(row.volume_ratio) if ok else None,
        tone=_f(row.tone_latest) if ok else None,
        tone_delta=_f(row.tone_delta) if ok else None,
        text=format_attention(row),
        query=row.query,
    )


def _latest_attention(
    session: Session, ids: list, cutoff: datetime | None
) -> dict[Any, ThemeAttention]:
    """The newest reading per theme, in one query (`theme_attention.latest_attention`
    reads one theme at a time and loads the stored series with it)."""
    if not ids:
        return {}
    stmt = (
        select(ThemeAttention)
        .where(ThemeAttention.theme_id.in_(ids))
        .options(defer(ThemeAttention.attrs))
        .distinct(ThemeAttention.theme_id)
        .order_by(ThemeAttention.theme_id, ThemeAttention.fetched_at.desc())
    )
    if cutoff is not None:
        stmt = stmt.where(ThemeAttention.fetched_at <= cutoff)
    return {row.theme_id: row for row in session.execute(stmt).scalars()}


def _open_calls(session: Session, cutoff: datetime | None) -> dict[str, int]:
    """theme id -> the analyst's open calls on it (`themes.open_theme_calls`)."""
    out: dict[str, int] = {}
    for pred in engine.open_theme_calls(session):
        if cutoff is not None and pred.registered_at > cutoff:
            continue
        tid = str((pred.attrs or {}).get("theme_id") or "")
        if tid:
            out[tid] = out.get(tid, 0) + 1
    return out


def _portfolio(session: Session, p: Principal) -> Portfolio | None:
    if not p.portfolio_ids:
        return None
    return (
        session.execute(
            select(Portfolio)
            .where(Portfolio.id.in_(p.portfolio_ids))
            .order_by(Portfolio.created_at)
        )
        .scalars()
        .first()
    )


def _exposures(
    session: Session, p: Principal, now: datetime, notes: list[str]
) -> dict[str, tuple[Any, Any, ExposureBar]] | None:
    """theme id -> (engine row, counted row, bar) for the caller's book, or None when the
    caller has neither the `portfolio` nor the `positions` section, or no portfolio. The
    bar is shown with `portfolio`, the legs with `positions`. A book that cannot be valued
    gives no figure and a note, not a wrong one."""
    from sova.api.v1 import portfolio as views
    from sova.execution import portfolio as ledger
    from sova.execution.fx import FxRateMissing
    from sova.risk.engine import RiskEngine

    if not (p.can_see("portfolio") or p.can_see("positions")):
        return None
    portfolio = _portfolio(session, p)
    if portfolio is None:
        return None
    try:
        book = views.book(session, portfolio, now)
        rows = views.news_theme_bars(session, p, book, RiskEngine(session))
    except (FxRateMissing, ledger.LedgerError) as exc:
        notes.append(f"linked exposure unavailable: {ledger_text(p, exc)}")
        return None
    return {str(row.theme.id): (row, counted, bar) for row, counted, bar, seen in rows if seen}


def _refs_by_ref(
    session: Session, wanted: set[str], cutoff: datetime | None
) -> dict[str, ThemeRef]:
    """lower-cased `T-xxxxxxxx` -> ThemeRef, for the themes the caller may see."""
    if not wanted:
        return {}
    stmt = select(Theme.id, Theme.title, Theme.last_analysed_at)
    if cutoff is not None:
        stmt = stmt.where(Theme.created_at <= cutoff)
    rows = [r for r in session.execute(stmt) if ref_of(r[0]).lower() in wanted]
    titles = call_views.theme_titles(session, rows, cutoff)
    return {
        ref_of(tid).lower(): ThemeRef(id=str(tid), ref=ref_of(tid), title=title)
        for tid, title in titles.items()
    }


def _merged_into(
    session: Session, themes: list[Theme], cutoff: datetime | None = None
) -> dict[Any, ThemeRef]:
    """theme id -> the theme it was merged into (`attrs.merged_into` holds the T-ref)."""
    wanted = {str((t.attrs or {}).get("merged_into") or "").lower() for t in themes} - {""}
    if not wanted:
        return {}
    by_ref = _refs_by_ref(session, wanted, cutoff)
    return {
        t.id: by_ref[str((t.attrs or {}).get("merged_into")).lower()]
        for t in themes
        if str((t.attrs or {}).get("merged_into") or "").lower() in by_ref
    }


def _withheld(theme: Theme, cutoff: datetime | None) -> bool:
    return bool(cutoff is not None and theme.last_analysed_at and theme.last_analysed_at > cutoff)


STEERED_ITEMS = "steered_items"  # beside a theme's rate: items issued under owner notes


def _watch_rates(session: Session, now: datetime, ids: list) -> dict[Any, dict[str, Any]]:
    """`themes.watch_hit_rates`, each theme's figures as the engine computes them, with
    the number of its items written under owner notes beside them (STEERED_ITEMS)."""
    steered = engine.watch_steered_counts(session, ids)
    return {
        theme_id: {**rate, STEERED_ITEMS: steered.get(theme_id, 0)}
        for theme_id, rate in engine.watch_hit_rates(session, now, ids).items()
    }


def _row(
    p: Principal,
    theme: Theme,
    now: datetime,
    cutoff: datetime | None,
    counts: dict,
    rates: dict,
    attention: dict,
    exposures: dict | None,
    open_calls: dict[str, int] | None,
    merged: dict,
    titles: dict[Any, str],
) -> ThemeRow:
    hidden = _withheld(theme, cutoff)
    n, recent, newest = counts.get(theme.id, (0, 0, None))
    rate = rates.get(theme.id)
    bar = None
    if exposures is not None and p.can_see("portfolio") and str(theme.id) in exposures:
        bar = exposures[str(theme.id)][2]
    return ThemeRow(
        id=str(theme.id),
        ref=ref_of(theme.id),
        title=titles.get(theme.id, theme.title),
        summary=None if hidden else theme.summary,
        stage=None if hidden else theme.stage,
        status=theme.status,
        first_seen_at=theme.first_seen_at,
        # Under a delay: when its newest VISIBLE event was discovered. The stored value
        # clamped to the cutoff would say "something newer exists".
        last_event_at=theme.last_event_at if cutoff is None else (newest or theme.first_seen_at),
        last_analysed_at=None if hidden else theme.last_analysed_at,
        events=n,
        events_72h=recent,
        watch=WatchRate(**rate) if rate else None,
        watch_steered=int(rate.get(STEERED_ITEMS, 0)) if rate else 0,
        attention=attention_out(attention.get(theme.id), cutoff or now),
        exposure=bar,
        open_calls=open_calls.get(str(theme.id), 0) if open_calls is not None else None,
        merged_into=merged.get(theme.id),
        analysis_withheld=hidden,
    )


def _rows(
    session: Session, p: Principal, themes: list[Theme], now: datetime, notes: list[str]
) -> list[ThemeRow]:
    cutoff = visible_before(p, now)
    ids = [t.id for t in themes]
    # Under a delay the stored hit counts include later matches, so the rate is withheld
    # rather than shown with numbers the caller's plan does not cover.
    rates = _watch_rates(session, now, ids) if ids and cutoff is None else {}
    if cutoff is not None:
        notes.append("watch hit rates are not shown under this plan's delay")
    counts = _event_counts(session, ids, now, cutoff)
    attention = _latest_attention(session, ids, cutoff)
    exposures = _exposures(session, p, now, notes) if themes and p.can_see("portfolio") else None
    open_calls = _open_calls(session, cutoff) if p.can_see("calls") else None
    merged = _merged_into(session, themes, cutoff)
    titles = _titles(session, themes, cutoff)
    return [
        _row(p, t, now, cutoff, counts, rates, attention, exposures, open_calls, merged, titles)
        for t in themes
    ]


# ------------------------------------------------------------------------- list
def list_themes(
    session: Session,
    p: Principal,
    status: str = "active",
    q: str | None = None,
    now: datetime | None = None,
    limit: int | None = None,
) -> ThemesOut:
    """Tracked themes, active first then most recent event first (the CLI's order).
    `limit` keeps the first that many in that order; `total` is how many matched, so a
    cut list says it is one. The rows of the themes left out are not built."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    stmt = select(Theme).options(defer(Theme.embedding))
    if status != "all":
        stmt = stmt.where(Theme.status == status)
    if cutoff is not None:
        stmt = stmt.where(Theme.created_at <= cutoff)
    needle = " ".join((q or "").split())[:80]
    if needle and cutoff is None:
        pat = "%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(
            or_(Theme.title.ilike(pat, escape="\\"), Theme.summary.ilike(pat, escape="\\"))
        )
    themes = list(
        session.execute(stmt.order_by(Theme.status, Theme.last_event_at.desc(), Theme.id)).scalars()
    )
    if needle and cutoff is not None:
        themes = matching(session, themes, needle, cutoff)
    total = len(themes)
    if limit is not None:
        themes = themes[: max(1, int(limit))]
    notes: list[str] = []
    return ThemesOut(
        status=status,  # type: ignore[arg-type]
        as_of=now,
        items=_rows(session, p, themes, now, notes),
        total=total,
        delayed_until=cutoff,
        notes=notes,
    )


def matching(session: Session, themes: list[Theme], needle: str, cutoff: datetime) -> list[Theme]:
    """Themes whose text THE CALLER MAY READ contains `needle`: the visible title, and
    the summary only when the analysis that wrote it is inside the delay. Matching the
    stored columns would let a search confirm words of a withheld analysis."""
    titles = _titles(session, themes, cutoff)
    wanted = needle.lower()
    return [
        t
        for t in themes
        if wanted in titles.get(t.id, t.title).lower()
        or (not _withheld(t, cutoff) and wanted in (t.summary or "").lower())
    ]


# ----------------------------------------------------------------------- detail
def _previous_reading(
    session: Session, theme: Theme, cutoff: datetime | None, hidden: bool
) -> ThemeReading | None:
    """The analysis before the one on the row, from the analyst's run records (each
    analysis is one `theme.analyst` run whose output is the analysis). Under a delay that
    hides the row's analysis, the newest run the caller may see."""
    stmt = (
        select(AgentRun)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            Agent.key == engine.THEME_AGENT_KEY,
            AgentRun.status == "succeeded",
            AgentRun.input["step"].astext == f"analysis {ref_of(theme.id)}",
            AgentRun.finished_at.is_not(None),
        )
        .order_by(AgentRun.started_at.desc())
        .limit(2)
    )
    if cutoff is not None:
        stmt = stmt.where(AgentRun.finished_at <= cutoff)
    runs = [r for r in session.execute(stmt).scalars() if (r.output or {}).get("title")]
    # Without a delay the newest run is the reading on the row; with the row's analysis
    # hidden the newest VISIBLE run is already an earlier one.
    index = 0 if hidden else 1
    if len(runs) <= index:
        return None
    run = runs[index]
    out = run.output or {}
    return ThemeReading(
        at=run.finished_at,
        title=str(out.get("title") or "")[:200],
        stage=str(out.get("stage") or "") or None,
        summary=str(out.get("main_cause") or "") or None,
    )


def _affected(items: Any) -> list[AffectedOut]:
    return [
        AffectedOut(
            symbol=str(x.get("symbol") or ""),
            direction=str(x.get("direction") or "mixed"),
            why=str(x.get("why") or ""),
        )
        for x in (items if isinstance(items, list) else [])
        if isinstance(x, dict) and x.get("symbol")
    ]


def _history(session: Session, theme: Theme, cutoff: datetime | None) -> list[HistoryLink]:
    stmt = (
        select(ThemeEvent.note, Event)
        .join(Event, Event.id == ThemeEvent.event_id)
        .where(ThemeEvent.theme_id == theme.id, ThemeEvent.role == "antecedent")
        .options(defer(Event.embedding))
        .order_by(Event.discovered_at.desc())
        .limit(50)
    )
    if cutoff is not None:
        stmt = stmt.where(ThemeEvent.created_at <= cutoff)
    return [
        HistoryLink(event=_event_ref(ev, cutoff), lesson=note or "")
        for note, ev in session.execute(stmt)
    ]


def _calls(session: Session, p: Principal, theme: Theme, cutoff, now) -> list:
    rows = list(
        session.execute(
            select(Prediction)
            .where(
                *call_views.visible(cutoff),
                Prediction.attrs["theme_id"].astext == str(theme.id),
            )
            .order_by(Prediction.registered_at.desc(), Prediction.id.desc())
            .limit(CALLS_CAP)
        ).scalars()
    )
    return call_views.ledger_rows(session, p, rows, cutoff, now)


def _attention_series(
    session: Session, theme: Theme, now: datetime, cutoff: datetime | None
) -> list[AttentionOut]:
    stmt = (
        select(ThemeAttention)
        .where(ThemeAttention.theme_id == theme.id)
        .options(defer(ThemeAttention.attrs))
        .order_by(ThemeAttention.fetched_at.desc())
        .limit(ATTENTION_POINTS)
    )
    if cutoff is not None:
        stmt = stmt.where(ThemeAttention.fetched_at <= cutoff)
    rows = list(session.execute(stmt).scalars())
    return [attention_out(r, cutoff or now) for r in reversed(rows)]


def detail(session: Session, p: Principal, raw_id: str, now: datetime | None = None) -> ThemeDetail:
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    theme = get_theme(session, raw_id, cutoff)
    notes: list[str] = []
    withheld: list[str] = []
    cutoff_rates = _watch_rates(session, now, [theme.id]) if cutoff is None else {}
    exposures = _exposures(session, p, now, notes)
    row = _row(
        p,
        theme,
        now,
        cutoff,
        _event_counts(session, [theme.id], now, cutoff),
        cutoff_rates,
        _latest_attention(session, [theme.id], cutoff),
        exposures,
        _open_calls(session, cutoff) if p.can_see("calls") else None,
        _merged_into(session, [theme], cutoff),
        _titles(session, [theme], cutoff),
    )
    attrs = theme.attrs or {}
    hidden = row.analysis_withheld
    if hidden:
        withheld.append("the latest analysis (newer than this plan's delay allows)")
    history: list[HistoryLink] = []
    if p.can_see("news"):
        history = _history(session, theme, cutoff)
    else:
        withheld.append("history links (section 'news')")
    calls = None
    if p.can_see("calls"):
        calls = _calls(session, p, theme, cutoff, now)
    else:
        withheld.append("calls (section 'calls')")
    positions = None
    if not p.can_see("positions"):
        withheld.append("positions tied to the theme (section 'positions')")
    elif exposures is not None:
        base = _portfolio(session, p).base_currency  # type: ignore[union-attr]
        legs = exposures[str(theme.id)][0].legs if str(theme.id) in exposures else []
        positions = [
            ThemePosition(
                symbol=symbol,
                strategy=strategy,
                exposure=money(p, value, base),
                link=how,
                pending=bool(pending),
            )
            for symbol, strategy, value, how, pending in legs
        ]
        if theme.status != "active":
            notes.append("a dormant theme carries no exposure: the risk check counts active ones")
        counted = exposures[str(theme.id)][1].total if str(theme.id) in exposures else 0
        if positions and not counted:
            notes.append(
                "the positions listed are tied to this theme by its affected list; the "
                "exposure bar is 0 because the cap counts call-linked money only"
            )
    merged_from = {str(x).lower() for x in attrs.get("merged_from") or []}
    sources = list(_refs_by_ref(session, merged_from, cutoff).values())
    return ThemeDetail(
        **row.model_dump(),
        causal_chain=[] if hidden else [str(x) for x in attrs.get("causal_chain") or []],
        affected=[] if hidden else _affected(attrs.get("affected")),
        outliers=[] if hidden else _affected(attrs.get("outliers")),
        watch_next=[]
        if hidden
        else [
            WatchNextOut(what=str(w.get("what") or ""), by_when=w.get("by_when") or None)
            for w in attrs.get("watch_next") or []
            if isinstance(w, dict) and w.get("what")
        ],
        search_terms=[] if hidden else [str(x) for x in attrs.get("search_terms") or []],
        history=history,
        previous_reading=_previous_reading(session, theme, cutoff, hidden),
        calls=calls,
        positions=positions,
        attention_series=_attention_series(session, theme, now, cutoff),
        merged_from=sources,
        merged_at=_ts(attrs.get("merged_at")),
        reactivated_at=_ts(attrs.get("reactivated_at")),
        withheld=withheld,
        notes=notes,
    )


# ------------------------------------------------------------------ events, watch
def events_page(
    session: Session,
    p: Principal,
    raw_id: str,
    cursor: str | None = None,
    limit: int | None = None,
    now: datetime | None = None,
) -> ThemeEventPage:
    """A theme's events, newest first, with the role each plays in it. Event titles are
    events: the `news` section is required by the route."""
    from sova.intelligence.triage import outlet_counts

    cutoff = visible_before(p, now)
    theme = get_theme(session, raw_id, cutoff)
    n = clamp(limit)
    stmt = (
        select(ThemeEvent, Event)
        .join(Event, Event.id == ThemeEvent.event_id)
        .where(ThemeEvent.theme_id == theme.id)
        .options(defer(Event.embedding))
    )
    if cutoff is not None:
        stmt = stmt.where(Event.discovered_at <= cutoff, ThemeEvent.created_at <= cutoff)
    at = decode_cursor(cursor)
    if at is not None:
        stmt = stmt.where(tuple_(Event.discovered_at, Event.id) < tuple_(*at))
    rows = session.execute(
        stmt.order_by(Event.discovered_at.desc(), Event.id.desc()).limit(n + 1)
    ).all()
    nxt = None
    if len(rows) > n:
        rows = rows[:n]
        nxt = encode_cursor(rows[-1][1].discovered_at, rows[-1][1].id)
    outlets = outlet_counts(session, [ev.id for _, ev in rows])
    return ThemeEventPage(
        items=[
            ThemeEventRow(
                event=_event_ref(ev, cutoff),
                role=link.role,
                note=link.note or "",
                event_type=news_views.seen_type(ev, cutoff),
                source_count=int((ev.attrs or {}).get("source_count") or 1),
                outlets=outlets.get(str(ev.id), 1),
                needs_human_review=news_views.flagged(ev.attrs),
            )
            for link, ev in rows
        ],
        next_cursor=nxt,
        delayed_until=cutoff,
    )


def watch(
    session: Session, p: Principal, raw_id: str, now: datetime | None = None
) -> ThemeWatchOut:
    """The theme's watch list, newest first: `themes.watch_items_with_hits`, each item's
    status from `themes.watch_item_status`, and the rate from `themes.watch_hit_rates`.
    Matched headlines are events: the route requires `news` as well."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    theme = get_theme(session, raw_id, cutoff)
    clock = cutoff or now
    notes: list[str] = []
    items = []
    for item, hits in engine.watch_items_with_hits(session, theme, limit=WATCH_CAP):
        if cutoff is not None:
            if item.issued_at > cutoff:
                continue
            hits = [(h, ev) for h, ev in hits if h.matched_at <= cutoff]
        counts_as = engine.watch_item_status(item, len(hits), clock)
        retired = item.retired_at is not None and item.retired_at <= clock
        items.append(
            WatchItemOut(
                id=str(item.id),
                what=item.what,
                by_when=item.by_when,
                issued_at=item.issued_at,
                expires_at=item.expires_at,
                retired_at=item.retired_at if retired else None,
                status="retired" if counts_as == "open" and retired else counts_as,
                counts_as=counts_as,
                hits=[
                    WatchHitOut(
                        event=_event_ref(ev, cutoff),
                        similarity=float(hit.similarity),
                        matched_at=hit.matched_at,
                    )
                    for hit, ev in hits
                ],
                steered=bool(engine.watch_item_memory_ids(item)),
                # The notes are the owner's: only an admin is given their ids (as on a
                # ledger row).
                memory_ids=engine.watch_item_memory_ids(item) if p.is_admin else [],
            )
        )
    rate, steered = None, 0
    if cutoff is None:
        found = _watch_rates(session, now, [theme.id]).get(theme.id)
        rate = WatchRate(**found) if found else None
        steered = int(found.get(STEERED_ITEMS, 0)) if found else 0
    else:
        notes.append("the hit rate is not shown under this plan's delay")
    total = session.execute(
        select(func.count()).select_from(ThemeWatchItem).where(ThemeWatchItem.theme_id == theme.id)
    ).scalar_one()
    if cutoff is None and total > len(items):
        notes.append(f"the newest {len(items)} of {total} items are listed; the rate counts all")
    return ThemeWatchOut(
        theme=theme_ref(theme, _titles(session, [theme], cutoff).get(theme.id)),
        as_of=now,
        rate=rate,
        steered=steered,
        items=items,
        delayed_until=cutoff,
        notes=notes,
    )


# ------------------------------------------------------------- duplicates, merge
def _side(theme: Theme, counts: dict, open_calls: dict[str, int]) -> DuplicateSide:
    return DuplicateSide(
        theme=theme_ref(theme),
        stage=theme.stage,
        events=counts.get(theme.id, (0, 0, None))[0],
        first_seen_at=theme.first_seen_at,
        last_event_at=theme.last_event_at,
        open_calls=open_calls.get(str(theme.id), 0),
    )


def linked_exposure(session: Session, theme_ids: list) -> dict[str, tuple[int, int]]:
    """theme id -> (open lots, unfilled buy orders) bought for one of the theme's calls,
    in ANY portfolio. These are the links the `news_theme_exposure` risk check follows
    (`RiskEngine._call_theme_links`: prediction -> signal -> decision -> order -> fill ->
    lot, keyed by `predictions.attrs.theme_id`): money counted toward the theme's cap."""
    from sova.risk.engine import PENDING_ORDER_STATUSES

    wanted = [str(t) for t in theme_ids]
    if not wanted:
        return {}
    theme_id = Prediction.attrs["theme_id"].astext
    out = {t: [0, 0] for t in wanted}
    for tid, n in session.execute(
        select(theme_id, func.count())
        .select_from(Lot)
        .join(Fill, Fill.id == Lot.open_fill_id)
        .join(Order, Order.id == Fill.order_id)
        .join(Decision, Decision.id == Order.decision_id)
        .join(Signal, Signal.id == Decision.signal_id)
        .join(Prediction, Prediction.id == Signal.prediction_id)
        .where(Lot.quantity_remaining > 0, theme_id.in_(wanted))
        .group_by(theme_id)
    ):
        out[tid][0] = int(n)
    for tid, n in session.execute(
        select(theme_id, func.count())
        .select_from(Order)
        .join(Decision, Decision.id == Order.decision_id)
        .join(Signal, Signal.id == Decision.signal_id)
        .join(Prediction, Prediction.id == Signal.prediction_id)
        .where(
            Order.side == "buy",
            Order.status.in_(PENDING_ORDER_STATUSES),
            theme_id.in_(wanted),
        )
        .group_by(theme_id)
    ):
        out[tid][1] = int(n)
    return {t: (lots, orders) for t, (lots, orders) in out.items()}


def merge_check(
    keep: Theme,
    drop: Theme,
    linked: dict[str, tuple[int, int]],
    open_calls: dict[str, int],
) -> MergeCheck:
    """Would `POST /themes/merge` accept keep <- drop? The one rule beyond "two
    different, unmerged themes": the dropped theme must carry no call-linked money.

    A merged-away theme goes dormant, and the risk engine caps ACTIVE themes only; its
    calls keep their own theme id. So positions bought for the dropped theme's calls
    would stop counting toward any theme's cap, silently, and there is no un-merge.
    Merging the other way round keeps that money counted (the theme that holds it
    stays active under its own id), provided the other theme carries none itself."""
    lots, orders = linked.get(str(drop.id), (0, 0))
    calls = open_calls.get(str(drop.id), 0)
    blocked = None
    for theme, word in ((keep, "keep"), (drop, "drop")):
        into = (theme.attrs or {}).get("merged_into")
        if into and blocked is None:
            blocked = f"{word}: {ref_of(theme.id)} was already merged into {into}"
    # A dormant theme's money is already outside every cap: dropping it changes nothing.
    if blocked is None and drop.status == "active" and (lots or orders):
        held = " and ".join(
            text
            for text, n in (
                (f"{lots} open position lot(s)", lots),
                (f"{orders} unfilled buy order(s)", orders),
            )
            if n
        )
        other_lots, other_orders = linked.get(str(keep.id), (0, 0))
        way_out = (
            f"wait until they close, or merge the other way round (keep {ref_of(drop.id)}, "
            f"drop {ref_of(keep.id)}): {ref_of(drop.id)} then stays active and its exposure "
            "stays counted"
            if not (other_lots or other_orders)
            else f"wait until they close ({ref_of(keep.id)} carries call-linked positions "
            "too, so the other direction is refused as well)"
        )
        blocked = (
            f"{ref_of(drop.id)} has {held} bought for its calls. Merged away it goes "
            "dormant, and that money would count toward no theme's exposure cap; a merge "
            f"cannot be undone. To merge: {way_out}"
        )
    return MergeCheck(
        allowed=blocked is None,
        blocked_by=blocked,
        drop_open_calls=calls,
        drop_linked_positions=lots,
        drop_pending_buys=orders,
    )


def duplicates(
    session: Session, min_similarity: float = DEFAULT_MIN_SIMILARITY
) -> ThemeDuplicatesOut:
    """What `sova themes duplicates` lists: active theme pairs with similar centroids,
    closest first. Similar is not the same; the owner decides. Each pair says whether
    either direction of a merge would be accepted, and why not (`merge_check`), so the
    screen can switch off the option it would be refused."""
    pairs = engine.similar_theme_pairs(session, min_similarity)
    ids = list({t.id for _, a, b in pairs for t in (a, b)})
    counts = _event_counts(session, ids, datetime.now(UTC), None)
    open_calls = _open_calls(session, None)
    linked = linked_exposure(session, ids)
    return ThemeDuplicatesOut(
        min_similarity=min_similarity,
        pairs=[
            ThemeDuplicate(
                similarity=round(float(sim), 4),
                a=_side(a, counts, open_calls),
                b=_side(b, counts, open_calls),
                merge_keep_a=merge_check(a, b, linked, open_calls),
                merge_keep_b=merge_check(b, a, linked, open_calls),
            )
            for sim, a, b in pairs
        ],
    )


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{what} must be a theme id") from exc


def merge(
    session: Session, p: Principal, body: ThemeMergeBody, now: datetime | None = None
) -> MutationResult:
    """`sova themes merge --keep A --drop B` from the dashboard: `themes.merge_themes`,
    one audit row. What it does, to the end (lessons/0028): B's events are filed under A
    (those A already has are skipped), A's first-seen and last-event dates widen, B goes
    dormant with `merged_into` and is never offered to the theme map again.

    What it does NOT move: B's analyses, calls, watch items and GDELT readings stay
    under B's id. Its open calls keep scoring there, and the result says how many.

    What it refuses (409), which the CLI does not: dropping a theme that carries
    call-linked money in any portfolio (`merge_check`). The risk engine caps active
    themes only, so that money would leave B's cap and join no other; nothing would say
    so and a merge cannot be undone. The refusal names the way out (wait for the
    positions to close, or keep B and drop A)."""
    from sova.api.v1.controls import _audit

    now = now or datetime.now(UTC)
    keep_id, drop_id = _uuid(body.keep, "keep"), _uuid(body.drop, "drop")
    if keep_id == drop_id:
        raise HTTPException(status_code=422, detail="keep and drop are the same theme")
    keep, drop = session.get(Theme, keep_id), session.get(Theme, drop_id)
    if keep is None or drop is None:
        raise HTTPException(status_code=404, detail="no such theme")
    open_calls = len(engine.open_theme_calls(session, drop))
    check = merge_check(
        keep,
        drop,
        linked_exposure(session, [keep.id, drop.id]),
        {str(drop.id): open_calls},
    )
    if not check.allowed:
        raise HTTPException(status_code=409, detail=check.blocked_by)
    before = {
        "keep": {"id": str(keep.id), "title": keep.title, "status": keep.status},
        "drop": {"id": str(drop.id), "title": drop.title, "status": drop.status},
    }
    watch_items = session.execute(
        select(func.count()).select_from(ThemeWatchItem).where(ThemeWatchItem.theme_id == drop.id)
    ).scalar_one()
    moved = engine.merge_themes(session, keep, drop, now)
    after = {
        "keep": {"id": str(keep.id), "status": keep.status},
        "drop": {"id": str(drop.id), "status": drop.status, "merged_into": ref_of(keep.id)},
        "events_moved": moved,
        "drop_open_calls_left": open_calls,
        "drop_watch_items_left": int(watch_items),
        "drop_linked_positions": 0,  # a merge with any is refused
    }
    audit_id = _audit(session, p, "theme.merged", "theme", str(keep.id), before, after, body.reason)
    detail_text = f"{ref_of(drop.id)} retired into {ref_of(keep.id)}: {moved} event(s) moved"
    left = []
    if open_calls:
        left.append(f"{open_calls} open call(s) (none holds a position)")
    if watch_items:
        left.append(f"{watch_items} watch item(s)")
    if left:
        detail_text += f"; {' and '.join(left)} stay under {ref_of(drop.id)} and keep scoring there"
    if keep.status != "active":
        detail_text += (
            f"; {ref_of(keep.id)} is {keep.status} and stays so until a new event reaches it"
        )
    return MutationResult(audit_id=audit_id, detail=detail_text, before=before, after=after)
