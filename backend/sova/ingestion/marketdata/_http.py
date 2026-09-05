"""Shared plumbing for the REST market-data adapters: a budget-aware GET with
vendor-agnostic error mapping, plus Decimal/UTC helpers so every adapter emits
identical BarData (UTC-aware timestamps, Decimal-from-str prices).

Key handling: vendors that accept an Authorization header get the key there
(Alpaca, Twelve Data, Tiingo, Massive); FRED and EIA only accept a query
parameter. Keys are never logged and never included in exception text."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 20.0


def make_client(client: httpx.Client | None) -> httpx.Client:
    """Use the injected client (tests pass a MockTransport) or a default one."""
    return client if client is not None else httpx.Client(timeout=DEFAULT_TIMEOUT)


def get_json(
    source: str,
    client: httpx.Client,
    budget: RateBudget,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Any | None:
    """One budgeted GET. Returns parsed JSON, or None on 404 ("vendor has no
    such data"). Network failures and 4xx/5xx (auth, quota, server, bad
    request) become SourceUnavailable so the fallback chain moves on.
    BudgetExhausted from `budget.consume()` propagates untouched."""
    budget.consume()
    try:
        resp = client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise SourceUnavailable(f"{source}: {type(exc).__name__}: {exc}") from exc
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        log.warning("%s: HTTP %s from vendor", source, resp.status_code)
        raise SourceUnavailable(f"{source}: HTTP {resp.status_code}: {snippet(resp.text)}")
    try:
        return resp.json()
    except ValueError as exc:
        raise SourceUnavailable(f"{source}: non-JSON response: {snippet(resp.text)}") from exc


def snippet(text: str, limit: int = 160) -> str:
    return " ".join(text.split())[:limit]


def dec(value: Any) -> Decimal | None:
    """Decimal via str() so floats keep their printed precision. None, '' and
    FRED's '.' placeholder map to None."""
    if value is None or value in ("", "."):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def make_bar(ts: datetime, o: Any, h: Any, lo: Any, c: Any, v: Any = None) -> BarData | None:
    """BarData, or None when any OHLC field is missing/unparseable."""
    open_, high, low, close = dec(o), dec(h), dec(lo), dec(c)
    if open_ is None or high is None or low is None or close is None:
        return None
    return BarData(ts=ts, open=open_, high=high, low=low, close=close, volume=dec(v))


def to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def parse_ts(value: str) -> datetime:
    """ISO-8601/RFC-3339 text ('2024-01-02', '2024-01-02 15:59:00',
    '2024-01-02T15:59:00.123456789Z') -> UTC-aware datetime. Naive means UTC."""
    return to_utc(datetime.fromisoformat(value.strip()))


def from_epoch_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms // 1000, tz=UTC) + timedelta(milliseconds=ms % 1000)


def epoch_ms(dt: datetime) -> int:
    return int(to_utc(dt).timestamp() * 1000)


def iso_date(dt: datetime) -> str:
    return to_utc(dt).date().isoformat()


def rfc3339(dt: datetime) -> str:
    return to_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_check(name: str, configured: bool, probe: Callable[[], str]) -> SourceCheck:
    """Wrap a cheap live probe so `check()` never raises."""
    if not configured:
        return SourceCheck(name, False, "API key not set", configured=False)
    try:
        return SourceCheck(name, True, probe())
    except Exception as exc:
        return SourceCheck(name, False, f"{type(exc).__name__}: {exc}")
