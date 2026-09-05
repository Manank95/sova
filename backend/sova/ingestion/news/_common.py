"""Shared helpers for the news/OSINT adapters.

Everything fetched from a feed is UNTRUSTED DATA (lessons/0002): these helpers
only strip markup, cap lengths and normalise timestamps. They never interpret
content, and no adapter evals/execs or follows instructions found in it.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import SourceUnavailable

log = logging.getLogger(__name__)

USER_AGENT = "Sova/0.1 (+personal research; contact via repo)"
TEXT_LIMIT = 4000
TITLE_LIMIT = 500
URL_LIMIT = 2000
DEFAULT_TIMEOUT = 20.0

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean_text(value: Any, limit: int = TEXT_LIMIT) -> str | None:
    """Strip tags, unescape entities, collapse whitespace, cap length."""
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    text = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", text))).strip()
    return text[:limit] or None


def clean_title(value: Any) -> str:
    return clean_text(value, TITLE_LIMIT) or ""


def clean_url(value: Any) -> str | None:
    """Only absolute http(s) URLs pass; anything else from a feed is dropped."""
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url.lower().startswith(("http://", "https://")):
        return None
    return url[:URL_LIMIT]


def to_float(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def to_int(value: Any) -> int | None:
    try:
        return int(str(value).strip()) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def parse_utc(value: Any) -> datetime | None:
    """ISO-8601 (Z / offset / naive-as-UTC) or epoch seconds/millis -> aware UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        return _epoch(float(value))
    text = str(value).strip()
    if text.isdigit() and len(text) in (10, 13):
        return _epoch(float(text) / (1000 if len(text) == 13 else 1))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def parse_compact_utc(value: Any, fmt: str) -> datetime | None:
    """strptime with a vendor format (e.g. GDELT '%Y%m%d%H%M%S'); result is UTC."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip(), fmt).replace(tzinfo=UTC)
    except ValueError:
        return None


def _epoch(seconds: float) -> datetime | None:
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def is_newer(published: datetime | None, since: datetime | None) -> bool:
    """The `since` filter every adapter applies. Unknown timestamps are kept:
    the ingestion service dedups by content hash anyway."""
    return since is None or published is None or published > since


def http_get(
    client: httpx.Client,
    url: str,
    *,
    name: str,
    budget: RateBudget | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    method: str = "GET",
) -> httpx.Response:
    """One budgeted request. `budget.consume()` runs first (BudgetExhausted
    propagates so the caller/chain can skip the source). Transport errors,
    auth (401/403), throttling (429) and any other non-2xx surface as
    SourceUnavailable."""
    if budget is not None:
        budget.consume()
    merged = {"User-Agent": USER_AGENT, **(headers or {})}
    try:
        response = client.request(
            method, url, params=params, headers=merged, timeout=timeout, follow_redirects=True
        )
    except httpx.HTTPError as exc:
        raise SourceUnavailable(f"{name}: {type(exc).__name__}: {exc}") from exc
    status = response.status_code
    if status in (401, 403):
        raise SourceUnavailable(f"{name}: auth rejected (HTTP {status})")
    if status == 429:
        raise SourceUnavailable(f"{name}: throttled (HTTP 429)")
    if status >= 400:
        raise SourceUnavailable(f"{name}: HTTP {status}")
    return response


def get_json(client: httpx.Client, url: str, *, name: str, **kwargs: Any) -> Any:
    response = http_get(client, url, name=name, **kwargs)
    try:
        return response.json()
    except ValueError as exc:
        raise SourceUnavailable(f"{name}: non-JSON response") from exc
