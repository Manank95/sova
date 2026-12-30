"""Live quotes: the last traded price of a symbol, right now, for the owner's manual account.

NOTHING HERE IS STORED. A quote lives in this process's memory for a few seconds and is then
forgotten: no `bars` row, no file. That is the owner's rule for the manual account (2026-12-29:
trade at the live price, record the trade, keep no price history of what was picked).

Source order:
1. yfinance (Yahoo): price, its time, currency, name and exchange in one call, every market.
   The same call returns the last few daily closes; the previous one gives today's change.
2. Alpaca, for US stocks and funds and for crypto, when Yahoo fails and keys are set. It knows
   no name or currency, so it only serves a symbol whose instrument row the caller has.

`Quote.at` is when the price traded, not when it was asked for. The caller decides whether that
is recent enough to trade on (`sova.execution.manual`).
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sova.ingestion.ratelimit import BudgetExhausted, RateBudget
from sova.providers.base import SourceUnavailable

log = logging.getLogger("sova.ingestion.quotes")

TTL_S = 15.0  # how long a page refresh may reuse a price; a trade asks for a fresh one
MISS_TTL_S = 60.0  # a symbol nobody knows is not asked for again for this long
FRESH_S = 3.0  # what "fresh" means for a trade: at most this old in the cache
MAX_CACHE = 500
WORKERS = 8
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.\-&]{0,19}")

# Yahoo's exchange codes -> the names Sova uses. A code not listed is a market Sova has no
# trading hours for, so it cannot be traded (`Quote.exchange` is then None).
EXCHANGES = {
    "NMS": "NASDAQ",
    "NGM": "NASDAQ",
    "NCM": "NASDAQ",
    "NYQ": "NYSE",
    "ASE": "NYSE",
    "PCX": "ARCA",
    "BTS": "BATS",
    "PNK": "OTC",
    "OQB": "OTC",
    "OQX": "OTC",
    "NSI": "NSE",
    "BSE": "BSE",
    "CCC": "CRYPTO",
}
KINDS = {"EQUITY": "equity", "ETF": "etf", "CRYPTOCURRENCY": "crypto"}


class QuoteError(RuntimeError):
    """No price to give. The message is a plain sentence for the person at the screen."""


class UnknownSymbol(QuoteError):
    pass


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: Decimal
    at: datetime  # when it traded (UTC)
    currency: str
    source: str
    name: str | None = None
    exchange: str | None = None  # Sova's name; None for a market it does not know
    asset_class: str | None = None  # 'equity' | 'etf' | 'crypto'; None for anything else
    previous_close: Decimal | None = None


def clean_symbol(raw: str) -> str:
    """The symbol as the sources spell it, or UnknownSymbol for text that cannot be one."""
    symbol = (raw or "").strip().upper()
    if not SYMBOL.fullmatch(symbol):
        raise UnknownSymbol(f"'{(raw or '').strip()[:20]}' is not a ticker symbol")
    return symbol


def _decimal(value: Any) -> Decimal | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    # A coin worth less than the ledger's eighth decimal has no usable price.
    if round(number, 8) == 0:
        return None
    # Yahoo's daily closes are 32-bit floats (343.76000977): four places from 1 up is the
    # finest tick any market here uses; below 1 (small coins) keep all eight.
    return Decimal(str(round(number, 4 if number >= 1 else 8)))


# --------------------------------------------------------------------------- sources
def from_yahoo(symbol: str) -> Quote:
    """One yfinance call: the quote and, from the same answer, the previous close."""
    import yfinance as yf

    ticker = yf.Ticker(symbol)
    try:
        # Without `raise_errors` an outage comes back as an empty answer, exactly like a
        # symbol that does not exist.
        frame = ticker.history(
            period="5d", interval="1d", auto_adjust=False, actions=False, raise_errors=True
        )
        meta = ticker.history_metadata or {}
    except Exception as exc:
        # Only Yahoo's own stated reason means the symbol is wrong; all else is an outage.
        if getattr(exc, "yahoo_reason", None):
            raise UnknownSymbol(
                f"no price was found for {symbol}; check the ticker symbol"
            ) from exc
        raise SourceUnavailable(f"yfinance {symbol}: {type(exc).__name__}") from exc
    price, stamp = _decimal(meta.get("regularMarketPrice")), meta.get("regularMarketTime")
    if price is None or stamp is None:
        raise SourceUnavailable(f"yfinance {symbol}: an answer without a price")
    if isinstance(stamp, int | float):
        stamp = datetime.fromtimestamp(stamp, tz=UTC)
    elif hasattr(stamp, "to_pydatetime"):
        stamp = stamp.to_pydatetime()
    # The daily rows are stamped in the exchange's own zone, as `stamp` is, so the dates
    # compare. Yahoo's own "previous close" field is five sessions old for this range.
    previous = None
    if frame is not None and "Close" in getattr(frame, "columns", ()):
        for ts, close in frame["Close"].items():
            value = _decimal(close)
            if value is not None and ts.date() < stamp.date():
                previous = value
    name = meta.get("longName") or meta.get("shortName")
    return Quote(
        symbol=symbol,
        price=price,
        at=stamp.astimezone(UTC),
        currency=str(meta.get("currency") or ""),
        source="yfinance",
        name=str(name)[:300] if name else None,
        exchange=EXCHANGES.get(str(meta.get("exchangeName") or "")),
        asset_class=KINDS.get(str(meta.get("instrumentType") or "")),
        previous_close=previous,
    )


def from_alpaca(symbol: str) -> Quote | None:
    """The last trade on Alpaca's free feed (IEX for stocks), or None: no keys, or a symbol
    it does not serve. Currency is USD; name, exchange and kind are unknown here."""
    from sova.config import get_settings
    from sova.ingestion.marketdata import alpaca_source as alpaca
    from sova.ingestion.marketdata._http import get_json, parse_ts

    if "." in symbol:  # NSE / BSE and other suffixed listings
        return None
    source = alpaca.build(get_settings())
    if not source.is_configured():
        return None
    pair = alpaca.to_crypto_pair(symbol)
    key = pair or alpaca.to_stock_symbol(symbol)
    path = "/v1beta3/crypto/us/snapshots" if pair else "/v2/stocks/snapshots"
    params = {"symbols": key} if pair else {"symbols": key, "feed": "iex"}
    answer = get_json(
        "alpaca",
        source._client,
        source._budget,
        source.data_url + path,
        params=params,
        headers=source._headers(),
    )
    snapshots = (answer or {}).get("snapshots") if pair else answer
    snapshot = (snapshots or {}).get(key) or {}
    trade = snapshot.get("latestTrade") or {}
    price = _decimal(trade.get("p"))
    if price is None or not trade.get("t"):
        return None
    return Quote(
        symbol=symbol,
        price=price,
        at=parse_ts(trade["t"]),
        currency="USD",
        source="alpaca",
        previous_close=_decimal((snapshot.get("prevDailyBar") or {}).get("c")),
    )


# --------------------------------------------------------------------------- service
class Quotes:
    """Quotes with a short memory, so a page that refreshes and a second tab do not each ask
    the source. One per process (`quotes()`); safe to call from several threads."""

    def __init__(
        self,
        primary: Callable[[str], Quote] = from_yahoo,
        backup: Callable[[str], Quote | None] | None = from_alpaca,
        clock: Callable[[], float] = time.monotonic,
        per_minute: int = 120,
    ):
        self._primary, self._backup, self._clock = primary, backup, clock
        self._budget = RateBudget("live quotes", per_minute=per_minute)
        self._memory: dict[str, tuple[float, Quote | QuoteError]] = {}
        self._lock = threading.Lock()

    def _recall(self, symbol: str, max_age: float) -> Quote | QuoteError | None:
        with self._lock:
            kept = self._memory.get(symbol)
        if kept is None:
            return None
        age = self._clock() - kept[0]
        limit = MISS_TTL_S if isinstance(kept[1], UnknownSymbol) else max_age
        return kept[1] if age <= limit else None

    def _keep(self, symbol: str, value: Quote | QuoteError) -> None:
        with self._lock:
            if len(self._memory) >= MAX_CACHE:
                oldest = min(self._memory, key=lambda s: self._memory[s][0])
                self._memory.pop(oldest, None)
            self._memory[symbol] = (self._clock(), value)

    def get(self, symbol: str, fresh: bool = False) -> Quote:
        """One quote, at most `TTL_S` old in memory (`FRESH_S` with `fresh`). Raises
        QuoteError with a sentence for the screen."""
        symbol = clean_symbol(symbol)
        kept = self._recall(symbol, FRESH_S if fresh else TTL_S)
        if isinstance(kept, Quote):
            return kept
        if kept is not None:
            raise kept
        try:
            self._budget.consume()
        except BudgetExhausted as exc:
            raise QuoteError("too many price requests this minute; try again shortly") from exc
        try:
            quote = self._primary(symbol)
        except UnknownSymbol as exc:
            self._keep(symbol, exc)
            raise
        except Exception as exc:  # noqa: BLE001 - a source failing is ordinary; try the next
            log.warning("live quote for %s failed: %s", symbol, exc)
            quote = self._from_backup(symbol)
        self._keep(symbol, quote)
        return quote

    def _from_backup(self, symbol: str) -> Quote:
        quote = None
        if self._backup is not None:
            try:
                quote = self._backup(symbol)
            except Exception as exc:  # noqa: BLE001
                log.warning("backup quote for %s failed: %s", symbol, exc)
        if quote is None:
            raise QuoteError(f"no live price for {symbol} right now; try again in a minute")
        return quote

    def many(self, symbols: Iterable[str]) -> dict[str, Quote | QuoteError]:
        """Every symbol's quote, or why there is none. Asks for them side by side."""
        wanted = list(dict.fromkeys(symbols))
        if not wanted:
            return {}

        def one(symbol: str) -> Quote | QuoteError:
            try:
                return self.get(symbol)
            except QuoteError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=min(WORKERS, len(wanted))) as pool:
            return dict(zip(wanted, pool.map(one, wanted), strict=True))


_QUOTES: Quotes | None = None
_QUOTES_LOCK = threading.Lock()


def quotes() -> Quotes:
    """The process's one quote service."""
    global _QUOTES
    with _QUOTES_LOCK:
        if _QUOTES is None:
            _QUOTES = Quotes()
        return _QUOTES


def known(quote: Quote, **facts: Any) -> Quote:
    """`quote` with the facts a source left out filled in from the instrument row."""
    return replace(quote, **{k: v for k, v in facts.items() if getattr(quote, k) in (None, "")})
