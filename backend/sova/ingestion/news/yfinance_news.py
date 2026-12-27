"""yfinance ticker-news adapter (no key) — ticker-specific headlines for the
active equity / ETF / index watchlist.

Uses `yfinance.Search(sym).news` (then `Ticker.get_news()`; unofficial Yahoo endpoint; owner-
verified reliable). Yahoo has shipped two payload shapes and yfinance passes
both through, so both are normalised:
  * current: {"id", "content": {"title", "summary", "pubDate" ISO,
              "canonicalUrl": {"url"}, "provider": {"displayName"}}}
  * legacy:  {"uuid", "title", "link", "providerPublishTime" epoch, "publisher"}
The Yahoo call is injectable (`fetch_fn(symbol) -> list[dict]`) so tests and
dry runs need no network. One budget unit per symbol (30/min); an article seen
under several symbols is merged into one item carrying all of them. If the
budget runs out mid-watchlist the partial result is returned (logged) so a
long watchlist degrades instead of failing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from sova.ingestion.news._common import clean_text, clean_title, clean_url, is_newer, parse_utc
from sova.ingestion.ratelimit import BudgetExhausted, RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

WATCHLIST_ASSET_CLASSES = ("equity", "etf", "index")
FetchFn = Callable[[str], list[dict]]


class YFinanceTickerNewsSource(NewsSource):
    name = "yfinance.news"
    kind = "api"

    def __init__(
        self,
        symbols: list[str],
        fetch_fn: FetchFn | None = None,
        budget: RateBudget | None = None,
        per_symbol: int = 10,
        names: dict[str, str] | None = None,
    ):
        self._symbols = list(dict.fromkeys(s.strip() for s in symbols if s and s.strip()))
        self._per_symbol = max(1, per_symbol)
        self._names = dict(names or {})
        self._fetch_fn = fetch_fn or (
            lambda sym: _yahoo_news(sym, self._per_symbol, self._names.get(sym))
        )
        self._budget = budget or RateBudget(self.name, per_minute=30)

    @property
    def symbols(self) -> list[str]:
        return list(self._symbols)

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        merged: dict[str, NewsItem] = {}
        failures: list[str] = []
        processed = 0
        for symbol in self._symbols:
            try:
                self._budget.consume()
            except BudgetExhausted:
                if processed == 0:
                    raise
                log.warning("%s: budget exhausted after %d symbols", self.name, processed)
                break
            processed += 1
            try:
                rows = self._fetch_fn(symbol)
            except Exception as exc:  # one bad ticker must not sink the watchlist
                failures.append(f"{symbol}: {type(exc).__name__}: {exc}")
                log.warning("%s: %s failed: %s", self.name, symbol, exc)
                continue
            for row in rows or []:
                item = normalise_item(row, symbol)
                if item is None or not is_newer(item.published_at, since):
                    continue
                key = item.external_id or item.url or item.title
                existing = merged.get(key)
                if existing is not None:
                    if symbol not in existing.symbols:
                        existing.symbols.append(symbol)
                    continue
                merged[key] = item
        if failures and len(failures) == processed:
            raise SourceUnavailable(f"{self.name}: all {processed} symbols failed: {failures[:3]}")
        items = sorted(
            merged.values(),
            key=lambda i: i.published_at or datetime.min.replace(tzinfo=UTC),
            reverse=True,
        )
        return items[:limit]

    def check(self) -> SourceCheck:
        if not self._symbols:
            return SourceCheck(self.name, True, "watchlist empty; nothing to fetch")
        symbol = self._symbols[0]
        try:
            self._budget.consume()
            rows = self._fetch_fn(symbol) or []
            return SourceCheck(self.name, True, f"{len(rows)} items for {symbol}")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def normalise_item(row: object, symbol: str) -> NewsItem | None:
    """Map either Yahoo payload shape to a NewsItem; None if there is no title."""
    if not isinstance(row, dict):
        return None
    content = row.get("content")
    if isinstance(content, dict):
        title = clean_title(content.get("title"))
        url = clean_url(
            _nested(content, "canonicalUrl", "url") or _nested(content, "clickThroughUrl", "url")
        )
        published = parse_utc(content.get("pubDate") or content.get("displayTime"))
        text = clean_text(content.get("summary") or content.get("description"))
        provider = clean_text(_nested(content, "provider", "displayName"), 100)
        external_id = row.get("id") or content.get("id")
        schema = "content"
    else:
        title = clean_title(row.get("title"))
        url = clean_url(row.get("link"))
        published = parse_utc(row.get("providerPublishTime"))
        text = clean_text(row.get("summary"))
        provider = clean_text(row.get("publisher"), 100)
        external_id = row.get("uuid")
        schema = "legacy"
    if not title:
        return None
    return NewsItem(
        title=title,
        url=url,
        published_at=published,
        text=text,
        external_id=clean_text(external_id, 100) or url,
        symbols=[symbol],
        raw={"provider": provider, "schema": schema, "watch_symbol": symbol},
    )


def _nested(obj: dict, *keys: str) -> object:
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


_NAME_CACHE: dict[str, str | None] = {}
INDIAN_SUFFIXES = (".NS", ".BO")


def resolve_name(symbol: str) -> str | None:
    """Company name for a symbol from the instruments table (cached per process).
    Yahoo's search endpoint returns nothing for Indian tickers but answers for the
    company name ('RELIANCE.NS' -> 0 items, 'Reliance Industries' -> items; 2026-10-12)."""
    if symbol in _NAME_CACHE:
        return _NAME_CACHE[symbol]
    name = None
    try:
        from sqlalchemy import select

        from sova.db import session_scope
        from sova.models import Instrument

        with session_scope() as session:
            name = session.execute(
                select(Instrument.name).where(Instrument.symbol == symbol).limit(1)
            ).scalar_one_or_none()
    except Exception as exc:  # pragma: no cover - DB optional for this helper
        log.info("yfinance.news: name lookup failed for %s: %s", symbol, exc)
    _NAME_CACHE[symbol] = name
    return name


def _yahoo_news(symbol: str, count: int, name: str | None = None) -> list[dict]:
    """Ticker headlines from Yahoo. `Ticker.get_news()` started returning an empty list
    for every symbol from this host on yfinance 1.7.0 while the search endpoint kept
    answering (verified 2026-10-12: HTTP 200 with items, so neither a block nor a
    throttle). Order: Search(symbol) -> Search(company name; needed for NSE/BSE names,
    which Yahoo does not index by ticker) -> legacy Ticker.get_news()."""
    import yfinance as yf

    def search(query: str) -> list[dict]:
        try:
            return list(yf.Search(query, news_count=count, max_results=0).news or [])
        except Exception as exc:  # pragma: no cover - network-dependent
            log.info("yfinance.news: search failed for %r: %s", query, exc)
            return []

    rows = search(symbol)
    if not rows:
        name = name or (resolve_name(symbol) if symbol.upper().endswith(INDIAN_SUFFIXES) else None)
        if name:
            rows = search(name)
    if not rows:
        # Legacy call, kept as a last resort. Its endpoint returned HTTP 404 for every
        # symbol on 2026-11-21 (yfinance raises "YAHOO! FINANCE IS CURRENTLY DOWN"): a dead
        # last resort means "no headlines", not a failed source.
        try:
            rows = list(yf.Ticker(symbol).get_news(count=count) or [])
        except Exception as exc:
            log.info("yfinance get_news unavailable for %s (%s)", symbol, type(exc).__name__)
            rows = []
    return rows


def build_all(settings, session=None) -> list[NewsSource]:
    """Watchlist = active equity/ETF/index instruments; nothing without a session."""
    symbols: list[str] = []
    if session is not None:
        from sqlalchemy import select

        from sova.models import Instrument
        from sova.models.markets import researchable

        stmt = (
            select(Instrument.symbol, Instrument.name)
            .where(
                Instrument.is_active.is_(True),
                Instrument.asset_class.in_(WATCHLIST_ASSET_CLASSES),
                researchable(),
            )
            .order_by(Instrument.symbol)
        )
        rows = session.execute(stmt).all()
        symbols = [sym for sym, _ in rows if sym]
        names = {sym: nm for sym, nm in rows if sym and nm}
    else:
        names = {}
    if not symbols:
        return []
    return [YFinanceTickerNewsSource(symbols, names=names)]
