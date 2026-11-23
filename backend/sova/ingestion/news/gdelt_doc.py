"""GDELT DOC 2.0 API client: coverage-volume and tone timelines for a search query (no key).

    GET https://api.gdeltproject.org/api/v2/doc/doc
        ?query=<terms>&mode=timelinevol|timelinetone&timespan=7d&format=json

This is a different service from the raw 15-minute event files `gdelt_source.py` reads: it
searches the full text of the news GDELT monitored and returns one number per time step.

- `timelinevol`: the share of ALL coverage GDELT monitored in that time step that matched
  the query, in percent (0.12 = 0.12 % of the world's monitored articles).
- `timelinetone`: the average GDELT tone of the matching coverage in that time step
  (roughly -10 very negative .. +10 very positive, 0 neutral; news sits mostly in -5 .. +2).

Reply shape (GDELT's documentation and examples; see docs/design/themes.md for what the
live probe of 2026-11-23 did and did not confirm):

    {"query_details": {"title": "...", "date_resolution": "hour"},
     "timeline": [{"series": "Volume Intensity",
                   "data": [{"date": "20261116T120000Z", "value": 0.0431}, ...]}]}

A query that matches nothing comes back as `{}` or with an empty `timeline`.

HARD LIMIT: one request every 5 seconds per client address. Beyond it - and, from a shared
address, sometimes on the first call - the API answers HTTP 429 with a PLAIN-TEXT body
("Please limit requests to one every 5 seconds or contact ..."). Query errors are also plain
text with HTTP 200 ("Your query was too short or too long", "The specified phrase is too
short", ...). So: calls are serialised process-wide with a gap of `MIN_INTERVAL_S` (6 s)
between the END of one call and the start of the next, and every reply that is not a JSON
object is a soft failure (`SourceUnavailable`), never an exception the job cannot handle.

The reply is UNTRUSTED text: only dates and numbers are read from it; the query title and
any message are cleaned, capped and never interpreted. The honest project User-Agent from
`_common` is sent (no spoofing)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from sova.ingestion.news._common import clean_text, http_get, parse_compact_utc
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import SourceUnavailable

log = logging.getLogger(__name__)

DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
MIN_INTERVAL_S = 6.0  # GDELT asks for 5 s; one second of margin
TIMEOUT_S = 15.0  # a timeline takes 2-10 s to compute on their side
MODES = ("timelinevol", "timelinetone")
_DATE_FORMATS = ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S")

# The limit is per client address, so the gap is kept per process, not per client object.
_gate = threading.Lock()
_last_call_end: float | None = None


class GdeltDocThrottled(SourceUnavailable):
    """HTTP 429 or the plain-text "Please limit requests" reply."""


@dataclass
class Timeline:
    mode: str
    query: str
    timespan: str
    points: list[tuple[datetime, float]] = field(default_factory=list)  # oldest first
    resolution: str | None = None  # GDELT's `date_resolution`, when given
    series: str | None = None


def parse_timeline(body: str, *, mode: str, query: str, timespan: str) -> Timeline:
    """A DOC 2.0 timeline reply -> `Timeline`. Anything that is not a JSON object raises
    `SourceUnavailable` with the (cleaned, capped) first line of what came back."""
    text = (body or "").strip()
    if not text.startswith("{"):
        msg = clean_text(text, 160) or "empty reply"
        if "limit requests" in text.lower():
            raise GdeltDocThrottled(f"gdelt.doc: throttled: {msg}")
        raise SourceUnavailable(f"gdelt.doc: non-JSON reply: {msg}")
    try:
        data = json.loads(text, strict=False)  # GDELT emits raw control characters at times
    except ValueError as exc:
        raise SourceUnavailable(f"gdelt.doc: unparseable JSON ({exc})"[:200]) from exc
    if not isinstance(data, dict):
        raise SourceUnavailable("gdelt.doc: JSON reply is not an object")
    out = Timeline(mode=mode, query=query, timespan=timespan)
    details = data.get("query_details")
    if isinstance(details, dict) and details.get("date_resolution"):
        out.resolution = clean_text(str(details["date_resolution"]), 20)
    timeline = data.get("timeline")
    first = timeline[0] if isinstance(timeline, list) and timeline else None
    if not isinstance(first, dict):
        return out  # the query matched no coverage
    out.series = clean_text(str(first.get("series") or ""), 60) or None
    rows = first.get("data")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        ts = next(
            (t for fmt in _DATE_FORMATS if (t := parse_compact_utc(row.get("date"), fmt))), None
        )
        try:
            value = float(row.get("value"))
        except (TypeError, ValueError):
            continue
        if ts is not None and value == value and abs(value) != float("inf"):
            out.points.append((ts, value))
    out.points.sort(key=lambda p: p[0])
    return out


_BUDGET: RateBudget | None = None


def _shared_budget() -> RateBudget:
    """One budget for the whole process: a budget per client would reset the day cap on
    every pass (each pass builds its own client)."""
    global _BUDGET
    if _BUDGET is None:
        _BUDGET = RateBudget("gdelt.doc", per_minute=10, per_day=400)
    return _BUDGET


class GdeltDocClient:
    """Serialised, budgeted access to the DOC 2.0 timeline modes. `sleep` and `clock` are
    injectable so tests can check the gap without waiting."""

    name = "gdelt.doc"

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        budget: RateBudget | None = None,
        min_interval_s: float = MIN_INTERVAL_S,
        timeout: float = TIMEOUT_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._client = client
        # at most ten calls can fit in a minute at a 6 s gap; the day cap is a backstop
        # (three passes x ten themes x two modes = 60)
        self._budget = budget or _shared_budget()
        self._min_interval_s = max(float(min_interval_s), 0.0)
        self._timeout = timeout
        self._sleep, self._clock = sleep, clock

    def timeline(self, query: str, mode: str, timespan: str = "7d") -> Timeline:
        """One request. Raises `SourceUnavailable` (throttled, HTTP error, non-JSON body) or
        `BudgetExhausted`; the caller treats both as a soft failure."""
        global _last_call_end
        if mode not in MODES:
            raise ValueError(f"unsupported GDELT DOC mode {mode!r}")
        params = {"query": query, "mode": mode, "timespan": timespan, "format": "json"}
        with _gate:  # one call at a time, process-wide
            if _last_call_end is not None:
                wait = self._min_interval_s - (self._clock() - _last_call_end)
                if wait > 0:
                    self._sleep(wait)
            own = self._client is None
            client = self._client or httpx.Client()
            try:
                response = http_get(
                    client,
                    DOC_URL,
                    name=self.name,
                    budget=self._budget,
                    params=params,
                    timeout=self._timeout,
                )
            except SourceUnavailable as exc:
                if "429" in str(exc):
                    raise GdeltDocThrottled(str(exc)) from exc
                raise
            finally:
                _last_call_end = self._clock()
                if own:
                    client.close()
        return parse_timeline(response.text, mode=mode, query=query, timespan=timespan)
