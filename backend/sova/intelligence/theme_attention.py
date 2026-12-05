"""Media attention per theme, from the GDELT DOC 2.0 API (docs/design/themes.md).

For each active theme a search query is built from the theme's key terms and two timelines
are read (`ingestion/news/gdelt_doc.py`): the share of the world's monitored news coverage
that matches, and the average tone of that coverage. One row per theme per pass
(`theme_attention`) stores the latest day against the days before it:

    coverage 2.3x its 7-day average, tone 1.4 lower

What it is for: a theme whose coverage is rising faster than its prices is `accelerating`
or already crowded; one whose coverage fades while the analyst still calls it
`accelerating` is being kept alive by recaps. It is context for the analyst and the owner,
never a trading signal on its own, and it is UNTRUSTED: volume measures how much is
written, not what is true, and anyone can add to it.

Shape of a pass (lessons/0013: no network call while a transaction holds locks):
1. a short read-only session picks the themes and builds their queries;
2. the HTTP calls run with NO session open, one at a time, `min_interval_s` apart;
3. a second short session stores the readings.
GDELT failing (throttled, plain-text reply, timeout) is a soft failure: it is reported in
the job output. Measured 2026-12-05 (lessons/0026): this host is answered HTTP 429 on about
two calls in three even 30 s apart, later the same day on seven in eight (the address is
shared; the limit is per address). So the scheduled job (`themes.attention`, its own cron,
not part of the intelligence pass) spaces calls 40 s, tries each one up to six times, goes
on to the next theme after a failure and stops at a wall-clock ceiling. Still well under
GDELT's stated limit of one request per 5 s.
The first 18 readings were all empty for another reason: the queries were long exact
phrases ("US jobs miss November payrolls") that no article contains. A query is now built
from single keywords and two-word names only.
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.ingestion.news.gdelt_doc import GdeltDocClient, Timeline
from sova.models import Theme
from sova.models.themes import ThemeAttention, ThemeEvent

log = logging.getLogger(__name__)

MAX_QUERY_TERMS = 4
MIN_TERM_CHARS = 3  # GDELT rejects shorter keywords ("The specified phrase is too short")
MAX_TERM_CHARS = 40
LATEST_WINDOW_H = 24.0  # "now" = the last 24 h of the series; a single step is noise
MIN_BASELINE_POINTS = 3
MIN_LATEST_POINTS = 6  # fewer than this in the last 24 h: use the last six points instead
MAX_PASS_SECONDS = 180.0  # default wall-clock ceiling for the HTTP phase of one pass
MAX_CONSECUTIVE_FAILURES = 3  # themes that failed every try, in a row
MAX_TERM_WORDS = 2  # a longer phrase is cut to its keywords: nobody prints it verbatim
_STOPWORDS = frozenset(
    """a an and the of in on at to for from by with amid over under after before into as is are
    was vs via new us u.s usa january february march april may june july august september
    october november december miss misses beat beats risk risks signal signals or not
    near""".split()
)
FRESH_H = 36.0  # a reading older than this is not shown as current
_TERM_CHARS_RE = re.compile(r"[^A-Za-z0-9&.'\- ]+")
_FUTURES_RE = re.compile(r"[=^]")  # NG=F, ^VIX: a quote symbol, not a news search term
_TIMESPAN_RE = re.compile(r"^\d{1,3}(min|h|d|w|m)$")


@dataclass
class AttentionReport:
    themes: int = 0  # themes with a usable query
    stored: int = 0
    no_terms: int = 0
    fresh: int = 0  # skipped: a reading younger than `min_gap_h` exists
    failed: int = 0
    calls: int = 0
    stopped: str | None = None
    skipped: str | None = None
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["errors"] = self.errors[:5]
        return out


# -------------------------------------------------------------------------- query
def clean_term(term: Any) -> str | None:
    """A model- or news-derived term made safe for the query string: letters, digits and a
    few joiners only (no quotes, parentheses or operators), bounded length, and not a
    futures/index quote symbol."""
    raw = unicodedata.normalize("NFKD", str(term or "")).encode("ascii", "ignore").decode()
    if _FUTURES_RE.search(raw):
        return None
    text = " ".join(_TERM_CHARS_RE.sub(" ", raw).split()).strip(" .-'&")
    if not (MIN_TERM_CHARS <= len(text) <= MAX_TERM_CHARS):
        return None
    if text.upper() in ("AND", "OR", "NOT", "NEAR"):
        return None
    return text


def keywords(term: str) -> list[str]:
    """A cleaned term as search keywords. Up to `MAX_TERM_WORDS` words stay one term (a
    name: "Sabine Pass"); a longer phrase gives its two most distinctive words - proper
    nouns first, then the longest - because GDELT matches a quoted phrase exactly."""
    words = term.split()
    if len(words) <= MAX_TERM_WORDS:
        return [term]
    usable = [
        w.strip(".-'&")
        for w in words
        if w.lower().strip(".-'&") not in _STOPWORDS and len(w.strip(".-'&")) >= MIN_TERM_CHARS
    ]
    # acronyms (NATO, RBI), then names, then the longest plain words
    ranked = sorted(usable, key=lambda w: (not w.isupper(), not w[:1].isupper(), -len(w)))
    return ranked[:2]


def _quoted(term: str) -> str:
    return f'"{term}"' if " " in term else term


def build_query(terms: list[str]) -> str | None:
    """`first (second OR third OR fourth)`: the theme's most distinctive name must appear,
    together with at least one of the others, so the series follows the theme and not all
    news about its largest actor. One term gives `first`; two give `first second`."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in terms:
        term = clean_term(raw)
        for word in keywords(term) if term else []:
            if word.lower() not in seen and len(out) < MAX_QUERY_TERMS:
                seen.add(word.lower())
                out.append(word)
    if not out:
        return None
    if len(out) <= 2:
        return " ".join(_quoted(t) for t in out)
    return f"{_quoted(out[0])} ({' OR '.join(_quoted(t) for t in out[1:])})"


def query_for(session: Session, theme: Theme) -> tuple[str | None, list[str]]:
    """The theme's query and the terms it was built from. The analyst's own `search_terms`
    (latest analysis) come first; without them, the entities its events name most."""
    from sova.intelligence.themes import theme_terms

    own = [t for t in ((theme.attrs or {}).get("search_terms") or []) if isinstance(t, str)]
    terms = own or theme_terms(session, theme)
    return build_query(terms), [t for t in terms if clean_term(t)][:MAX_QUERY_TERMS]


# ------------------------------------------------------------------------- reading
@dataclass
class Reading:
    volume_latest: float | None = None
    volume_avg: float | None = None
    volume_ratio: float | None = None
    tone_latest: float | None = None
    tone_avg: float | None = None
    tone_delta: float | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    points: int = 0
    latest_points: int = 0


def _mean(values: list[float], weights: list[float] | None = None) -> float | None:
    if not values:
        return None
    if weights is not None and sum(weights) > 0:
        return sum(v * w for v, w in zip(values, weights, strict=True)) / sum(weights)
    return sum(values) / len(values)


def summarise(volume: Timeline, tone: Timeline | None = None) -> Reading:
    """Latest against trailing. "Latest" is the last `LATEST_WINDOW_H` hours of the series
    (ending at its last time step, which may be a partial one), "trailing" everything
    before. The ratio needs `MIN_BASELINE_POINTS` trailing steps and a non-zero trailing
    average. Tone is averaged weighted by that step's volume, so hours with no coverage
    (reported as tone 0) do not pull the average towards neutral."""
    r = Reading(points=len(volume.points))
    if not volume.points:
        return r
    r.window_start, r.window_end = volume.points[0][0], volume.points[-1][0]
    cut = r.window_end - timedelta(hours=LATEST_WINDOW_H)
    # Live series are sparse (64 of 158 hours on 2026-12-05, with day-long holes): one point
    # in the last 24 h gave "coverage 0.0x". Widen "latest" to the last few points.
    if sum(1 for ts, _ in volume.points if ts > cut) < MIN_LATEST_POINTS:
        tail = volume.points[-MIN_LATEST_POINTS:]
        if len(volume.points) >= MIN_LATEST_POINTS + MIN_BASELINE_POINTS:
            cut = tail[0][0] - timedelta(seconds=1)
    latest = [v for ts, v in volume.points if ts > cut]
    base = [v for ts, v in volume.points if ts <= cut]
    r.latest_points = len(latest)
    r.volume_latest, r.volume_avg = _mean(latest), _mean(base)
    if len(base) >= MIN_BASELINE_POINTS and r.volume_avg and r.volume_avg > 0:
        r.volume_ratio = r.volume_latest / r.volume_avg
    if tone is not None and tone.points:
        vol_at = dict(volume.points)
        lt = [(v, vol_at.get(ts, 0.0)) for ts, v in tone.points if ts > cut]
        bt = [(v, vol_at.get(ts, 0.0)) for ts, v in tone.points if ts <= cut]
        r.tone_latest = _mean([v for v, _ in lt], [w for _, w in lt])
        r.tone_avg = _mean([v for v, _ in bt], [w for _, w in bt])
        if r.tone_latest is not None and r.tone_avg is not None and len(bt) >= MIN_BASELINE_POINTS:
            r.tone_delta = r.tone_latest - r.tone_avg
    return r


def _dec(value: float | None, places: int) -> Decimal | None:
    return None if value is None else Decimal(str(round(float(value), places)))


def _span_words(timespan: str) -> str:
    m = _TIMESPAN_RE.match(timespan or "")
    if not m:
        return timespan
    unit = {"min": "minute", "h": "hour", "d": "day", "w": "week", "m": "month"}[m.group(1)]
    return f"{timespan[: -len(m.group(1))]}-{unit}"


def format_attention(row: ThemeAttention) -> str:
    """`coverage 2.3x its 7-day average, tone 1.4 lower (-3.2 vs -1.8)`."""
    span = _span_words(row.timespan)
    if row.status != "ok" or row.volume_latest is None:
        return f"no coverage matched over {span}"
    if row.volume_ratio is None:
        parts = [f"coverage {float(row.volume_latest):.3f}% of monitored news (no {span} baseline)"]
    else:
        parts = [f"coverage {float(row.volume_ratio):.1f}x its {span} average"]
    if row.tone_delta is not None:
        d = float(row.tone_delta)
        word = (
            "unchanged"
            if abs(d) < 0.05
            else (f"{abs(d):.1f} lower" if d < 0 else f"{d:.1f} higher")
        )
        parts.append(f"tone {word} ({float(row.tone_latest):+.1f} vs {float(row.tone_avg):+.1f})")
    elif row.tone_latest is not None:
        parts.append(f"tone {float(row.tone_latest):+.1f}")
    return ", ".join(parts)


def latest_attention(
    session: Session, theme: Theme, now: datetime | None = None, max_age_h: float | None = FRESH_H
) -> ThemeAttention | None:
    stmt = (
        select(ThemeAttention)
        .where(ThemeAttention.theme_id == theme.id)
        .order_by(ThemeAttention.fetched_at.desc())
        .limit(1)
    )
    row = session.execute(stmt).scalar_one_or_none()
    if row is None or (
        max_age_h is not None
        and now is not None
        and not (now - timedelta(hours=max_age_h) <= row.fetched_at <= now)
    ):
        return None
    return row


def attention_line(session: Session, theme: Theme, now: datetime) -> str | None:
    """One line for the analysis prompt, or None when there is no fresh reading."""
    row = latest_attention(session, theme, now)
    if row is None:
        return None
    return f"{format_attention(row)}; query {row.query!r}, read {row.fetched_at:%Y-%m-%d %H:%M}Z"


# ---------------------------------------------------------------------------- pass
def run_attention_pass(
    *,
    max_themes: int = 10,
    timespan: str = "7d",
    min_gap_h: float = 4.0,
    tries: int = 1,
    min_interval_s: float | None = None,
    max_seconds: float = MAX_PASS_SECONDS,
    max_failures_in_a_row: int | None = MAX_CONSECUTIVE_FAILURES,
    client: GdeltDocClient | None = None,
    now: datetime | None = None,
    session_factory=None,
) -> AttentionReport:
    """One attention pass over the active themes, largest first. Never
    raises: every failure ends up in the report. A theme read less than `min_gap_h` ago
    is left alone, so a manual `sova themes update` right after a scheduled pass does not
    spend the rate limit on numbers that cannot have changed."""
    from sova.db import session_scope
    from sova.ingestion.ratelimit import BudgetExhausted
    from sova.providers.base import SourceUnavailable

    report = AttentionReport()
    if not _TIMESPAN_RE.match(timespan or ""):
        report.skipped = f"invalid timespan {timespan!r} (examples: 72h, 7d, 4w, 3m)"
        return report
    now = now or datetime.now(UTC)
    scope = session_factory or session_scope
    try:
        plan: list[tuple[Any, str, list[str]]] = []
        with scope() as session:
            size = (
                select(func.count())
                .where(ThemeEvent.theme_id == Theme.id)
                .correlate(Theme)
                .scalar_subquery()
            )
            themes = (
                session.execute(
                    select(Theme)
                    .where(Theme.status == "active")
                    .order_by(size.desc(), Theme.last_event_at.desc())
                    .limit(max(0, int(max_themes)))
                )
                .scalars()
                .all()
            )
            for theme in themes:
                last = latest_attention(session, theme, max_age_h=None)
                if last is not None and now - timedelta(hours=min_gap_h) < last.fetched_at <= now:
                    report.fresh += 1
                    continue
                query, terms = query_for(session, theme)
                if query is None:
                    report.no_terms += 1
                    continue
                plan.append((theme.id, query, terms))
        report.themes = len(plan)
        if not plan:
            return report
        if client is None:
            client = (
                GdeltDocClient()
                if min_interval_s is None
                else GdeltDocClient(min_interval_s=min_interval_s)
            )

        def read(query: str, mode: str) -> Timeline:
            for attempt in range(max(1, int(tries))):
                report.calls += 1
                try:
                    return client.timeline(query, mode, timespan)
                except SourceUnavailable:
                    if attempt + 1 >= max(1, int(tries)):
                        raise
            raise SourceUnavailable("unreachable")  # pragma: no cover

        results: list[tuple[Any, str, list[str], Timeline, Timeline | None]] = []
        streak = 0
        started = time.monotonic()
        for theme_id, query, terms in plan:  # no session is open here
            if time.monotonic() - started > max_seconds:
                report.errors.append(
                    f"stopped after {max_seconds:.0f} s; the remaining themes wait for "
                    "the next pass"
                )
                break
            try:
                volume = read(query, "timelinevol")
                tone: Timeline | None = None
                if volume.points:
                    try:
                        tone = read(query, "timelinetone")
                    except SourceUnavailable as exc:  # volume alone is still a reading
                        report.errors.append(f"tone {query!r}: {exc}"[:200])
                results.append((theme_id, query, terms, volume, tone))
                streak = 0
            except (SourceUnavailable, BudgetExhausted) as exc:
                report.failed += 1
                streak += 1
                report.errors.append(f"{query!r}: {type(exc).__name__}: {exc}"[:200])
                stop = max_failures_in_a_row is not None and streak >= max_failures_in_a_row
                if stop or isinstance(exc, BudgetExhausted):
                    report.stopped = (
                        f"stopped after {streak} failure(s) in a row; "
                        f"{len(plan) - len(results) - report.failed} theme(s) not read"
                    )
                    break
        if results:
            with scope() as session:
                for theme_id, query, terms, volume, tone in results:
                    r = summarise(volume, tone)
                    session.add(
                        ThemeAttention(
                            theme_id=theme_id,
                            fetched_at=now,
                            query=query,
                            timespan=timespan,
                            status="ok" if volume.points else "empty",
                            volume_latest=_dec(r.volume_latest, 6),
                            volume_avg=_dec(r.volume_avg, 6),
                            volume_ratio=_dec(r.volume_ratio, 4),
                            tone_latest=_dec(r.tone_latest, 4),
                            tone_avg=_dec(r.tone_avg, 4),
                            tone_delta=_dec(r.tone_delta, 4),
                            window_start=r.window_start,
                            window_end=r.window_end,
                            attrs={
                                "terms": terms,
                                "points": r.points,
                                "latest_points": r.latest_points,
                                "resolution": volume.resolution,
                                "tone_points": len(tone.points) if tone else 0,
                            },
                        )
                    )
                    report.stored += 1
    except Exception as exc:  # noqa: BLE001 - attention must never fail the themes job
        log.exception("theme attention pass failed")
        report.errors.append(f"{type(exc).__name__}: {exc}"[:300])
    return report
