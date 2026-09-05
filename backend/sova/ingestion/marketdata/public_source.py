"""Public.com: documented API, deliberately NOT wired as a MarketDataSource.

What the developer docs (https://public.com/api/docs, checked 2026-09) expose:

* Auth: POST /userapiauthservice/personal/access-tokens with
  {"secret": <personal secret from Settings > Security > API>,
   "validityInMinutes": 5..1440 (default 15)} -> {"accessToken": <JWT>}; the
  JWT is required on every other call (header name is not stated on the docs
  page; the official SDK `PublicDotCom/publicdotcom-py` handles exchange and
  refresh). There is ONE secret, not a key/secret pair, so of the two settings
  fields only `SOVA_PUBLIC_API_SECRET` would ever be needed.
* Market data: POST get-quotes, POST get-option-expirations / get-option-chain,
  GET get-bond-details, and two bar endpoints:
  GET /userapigateway/historicdata/{EQUITY|CRYPTO|OPTION|INDEX}/{symbol}/{period}
  (plus an "with aggregation" variant, SDK enum ONE_MINUTE..ONE_YEAR) where
  period is one of DAY, WEEK, MONTH, QUARTER, HALF_YEAR, YEAR, FIVE_YEARS,
  TEN_YEARS, ALL, YTD, SINCE_PURCHASE; the response splits bars into
  preMarket / regularMarket / afterMarket groups with string prices.

Why a stub rather than an adapter:

1. The bar endpoints are period buckets anchored on "now": no start/end
   parameters, so `get_bars(symbol, timeframe, start, end)` cannot be honoured
   for arbitrary historical ranges without guessing which bucket covers them.
2. Neither the docs pages nor the SDK README state the API host; hard-coding
   one would be inventing an endpoint.
3. The Individual API is personal/non-commercial (fine for Sova) but the
   short-lived JWT needs a refresh loop that belongs with a Phase 3 broker
   adapter, where Public.com is more useful anyway (it is a brokerage first).

Revisit once a Public.com broker adapter exists: token plumbing can be shared
and the aggregation endpoint used for "recent bars" refreshes (period=DAY/WEEK).
`build()` returns an unconfigured stub so `sova check-sources` lists it as SKIP
with this explanation instead of FAIL, and the chain never selects it."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

if TYPE_CHECKING:
    from sova.config import Settings

_REASON = (
    "public.com market data not wired: the documented bars endpoint "
    "(/userapigateway/historicdata/{type}/{symbol}/{period}) is period-bucketed with no "
    "start/end, and the docs do not state the API host; see module docstring"
)


class PublicStubSource(MarketDataSource):
    name = "public"
    asset_classes = frozenset({"equity", "etf", "crypto"})

    def __init__(self, has_secret: bool = False):
        self._has_secret = has_secret

    def is_configured(self) -> bool:
        return False  # never selected by the chain, even with a secret present

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        raise SourceUnavailable(_REASON)

    def check(self) -> SourceCheck:
        suffix = " (a Public.com secret is present in settings)" if self._has_secret else ""
        return SourceCheck(self.name, False, _REASON + suffix, configured=False)


def build(settings: Settings) -> PublicStubSource:
    return PublicStubSource(has_secret=bool(settings.public_api_secret or settings.public_api_key))
