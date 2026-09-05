"""Offline tests for the Phase 1 REST market-data adapters. Every vendor call
goes through httpx.MockTransport with realistic sample payloads: no network,
no database."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from sova.config import Settings
from sova.ingestion.marketdata import (
    alpaca_source,
    eia_source,
    fred_source,
    massive_source,
    public_source,
    tiingo_source,
    twelvedata_source,
)
from sova.ingestion.marketdata.alpaca_source import AlpacaSource, to_crypto_pair
from sova.ingestion.marketdata.eia_source import EIASource, period_to_ts
from sova.ingestion.marketdata.fred_source import FREDSource
from sova.ingestion.marketdata.massive_source import DEFAULT_BASE_URL, MassiveSource
from sova.ingestion.marketdata.tiingo_source import TiingoSource
from sova.ingestion.marketdata.twelvedata_source import TwelveDataSource, to_twelvedata_symbol
from sova.ingestion.ratelimit import BudgetExhausted, RateBudget
from sova.providers.base import MarketDataSource, SourceUnavailable

START = datetime(2024, 1, 2, tzinfo=UTC)
END = datetime(2024, 1, 5, tzinfo=UTC)

Responder = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """MockTransport handler that records requests and replays canned responses."""

    def __init__(self, responder: Responder):
        self.requests: list[httpx.Request] = []
        self._responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responder(request)


def mock_client(responder: Responder) -> tuple[httpx.Client, Recorder]:
    recorder = Recorder(responder)
    return httpx.Client(transport=httpx.MockTransport(recorder)), recorder


def reply(payload, status: int = 200) -> Responder:
    def responder(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return responder


def network_failure(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


# ------------------------------------------------------------------ Alpaca
ALPACA_STOCK_PAGE1 = {
    "bars": [
        {
            "t": "2024-01-02T05:00:00Z",
            "o": 472.16,
            "h": 473.67,
            "l": 470.49,
            "c": 472.65,
            "v": 123456789,
            "n": 500000,
            "vw": 472.1,
        }
    ],
    "symbol": "SPY",
    "next_page_token": "MjAyNC0wMS0wMg==",
}
ALPACA_STOCK_PAGE2 = {
    "bars": [
        {
            "t": "2024-01-03T05:00:00Z",
            "o": 470.43,
            "h": 471.19,
            "l": 468.17,
            "c": 468.79,
            "v": 98765432,
            "n": 400000,
            "vw": 469.5,
        }
    ],
    "symbol": "SPY",
    "next_page_token": None,
}
ALPACA_CRYPTO = {
    "bars": {
        "BTC/USD": [
            {
                "t": "2024-01-02T00:00:00.123456789Z",
                "o": 44187.3,
                "h": 45899.7,
                "l": 44148.1,
                "c": 44946.9,
                "v": 1234.56789,
                "n": 120000,
                "vw": 45000.1,
            }
        ]
    },
    "next_page_token": None,
}


def test_alpaca_stock_bars_paginate_and_parse():
    def responder(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/stocks/SPY/bars"
        page = ALPACA_STOCK_PAGE2 if request.url.params.get("page_token") else ALPACA_STOCK_PAGE1
        return httpx.Response(200, json=page)

    client, rec = mock_client(responder)
    bars = AlpacaSource("key", "secret", client=client).get_bars("SPY", "1d", START, END)

    assert [b.close for b in bars] == [Decimal("472.65"), Decimal("468.79")]
    assert bars[0].ts == datetime(2024, 1, 2, 5, tzinfo=UTC) and bars[0].ts.tzinfo is not None
    assert isinstance(bars[0].open, Decimal) and bars[0].open == Decimal("472.16")
    assert bars[0].volume == Decimal("123456789")
    first, second = rec.requests
    assert first.headers["APCA-API-KEY-ID"] == "key"
    assert first.headers["APCA-API-SECRET-KEY"] == "secret"
    assert first.url.params["feed"] == "iex" and first.url.params["timeframe"] == "1Day"
    assert first.url.params["start"] == "2024-01-02T00:00:00Z"
    assert "page_token" not in first.url.params
    assert second.url.params["page_token"] == "MjAyNC0wMS0wMg=="


def test_alpaca_crypto_symbol_translation():
    client, rec = mock_client(reply(ALPACA_CRYPTO))
    bars = AlpacaSource("k", "s", client=client).get_bars("BTC-USD", "1h", START, END)

    req = rec.requests[0]
    assert req.url.path == "/v1beta3/crypto/us/bars"
    assert req.url.params["symbols"] == "BTC/USD" and req.url.params["timeframe"] == "1Hour"
    assert bars[0].close == Decimal("44946.9") and bars[0].volume == Decimal("1234.56789")
    assert bars[0].ts == datetime(2024, 1, 2, 0, 0, 0, 123456, tzinfo=UTC)  # ns truncated
    assert to_crypto_pair("eth-usd") == "ETH/USD"
    assert to_crypto_pair("BRK-B") is None  # share class, not a crypto pair


def test_alpaca_share_class_symbol_uses_dot():
    client, rec = mock_client(reply({"bars": None, "symbol": "BRK.B", "next_page_token": None}))
    assert AlpacaSource("k", "s", client=client).get_bars("BRK-B", "1d", START, END) == []
    assert rec.requests[0].url.path == "/v2/stocks/BRK.B/bars"


def test_alpaca_unconfigured():
    client, rec = mock_client(reply({}))
    src = AlpacaSource("", "", client=client)
    assert src.is_configured() is False
    with pytest.raises(SourceUnavailable):
        src.get_bars("SPY", "1d", START, END)
    check = src.check()
    assert check.ok is False and check.configured is False
    assert rec.requests == []


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_alpaca_http_errors_become_source_unavailable(status):
    client, _ = mock_client(reply({"message": "nope"}, status))
    with pytest.raises(SourceUnavailable, match=str(status)):
        AlpacaSource("k", "s", client=client).get_bars("SPY", "1d", START, END)


def test_alpaca_network_error_becomes_source_unavailable():
    client, _ = mock_client(network_failure)
    with pytest.raises(SourceUnavailable, match="ConnectError"):
        AlpacaSource("k", "s", client=client).get_bars("SPY", "1d", START, END)


def test_alpaca_budget_exhaustion_propagates():
    client, rec = mock_client(reply(ALPACA_STOCK_PAGE2))
    src = AlpacaSource("k", "s", client=client, budget=RateBudget("t", per_minute=1))
    src.get_bars("SPY", "1d", START, END)
    with pytest.raises(BudgetExhausted):
        src.get_bars("SPY", "1d", START, END)
    assert len(rec.requests) == 1


def test_alpaca_check_probes_latest_bar_and_never_raises():
    latest = {
        "bar": {
            "t": "2024-01-05T20:59:00Z",
            "o": 467.5,
            "h": 468.0,
            "l": 467.4,
            "c": 467.92,
            "v": 100,
            "n": 10,
            "vw": 467.7,
        },
        "symbol": "SPY",
    }
    client, rec = mock_client(reply(latest))
    result = AlpacaSource("k", "s", client=client).check()
    assert result.ok and "467.92" in result.detail
    assert rec.requests[0].url.path == "/v2/stocks/SPY/bars/latest"

    failing = AlpacaSource("k", "s", client=mock_client(network_failure)[0]).check()
    assert failing.ok is False and failing.configured is True


# ------------------------------------------------------------- Twelve Data
TD_FOREX = {
    "meta": {
        "symbol": "EUR/USD",
        "interval": "1h",
        "currency_base": "Euro",
        "currency_quote": "US Dollar",
        "type": "Physical Currency",
    },
    "values": [
        {
            "datetime": "2024-01-02 09:00:00",
            "open": "1.10420",
            "high": "1.10530",
            "low": "1.10380",
            "close": "1.10490",
        },
        {
            "datetime": "2024-01-02 10:00:00",
            "open": "1.10490",
            "high": "1.10600",
            "low": "1.10450",
            "close": "1.10570",
        },
    ],
    "status": "ok",
}
TD_ERROR_429 = {
    "code": 429,
    "status": "error",
    "message": "You have run out of API credits for the current minute.",
}
TD_NO_DATA = {
    "code": 400,
    "status": "error",
    "message": "No data is available on the specified dates.",
}


@pytest.mark.parametrize(
    ("sova", "vendor"),
    [
        ("EURUSD=X", "EUR/USD"),
        ("BTC-USD", "BTC/USD"),
        ("ETH-USDT", "ETH/USDT"),
        ("EUR/USD", "EUR/USD"),
    ],
)
def test_twelvedata_symbol_translation(sova, vendor):
    assert to_twelvedata_symbol(sova) == vendor


def test_twelvedata_forex_bars_parse_without_volume():
    client, rec = mock_client(reply(TD_FOREX))
    bars = TwelveDataSource("td-key", client=client).get_bars("EURUSD=X", "1h", START, END)

    assert len(bars) == 2
    assert bars[0].ts == datetime(2024, 1, 2, 9, tzinfo=UTC)
    assert bars[0].open == Decimal("1.10420") and bars[1].close == Decimal("1.10570")
    assert bars[0].volume is None
    req = rec.requests[0]
    assert req.url.path == "/time_series"
    assert req.url.params["symbol"] == "EUR/USD" and req.url.params["interval"] == "1h"
    assert req.url.params["timezone"] == "UTC" and req.url.params["order"] == "asc"
    assert req.url.params["start_date"] == "2024-01-02T00:00:00"
    assert req.headers["Authorization"] == "apikey td-key" and "apikey" not in req.url.params


def test_twelvedata_json_error_shape_is_source_unavailable():
    client, _ = mock_client(reply(TD_ERROR_429))  # HTTP 200 with an error body
    with pytest.raises(SourceUnavailable, match="429"):
        TwelveDataSource("k", client=client).get_bars("EURUSD=X", "1d", START, END)


def test_twelvedata_no_data_returns_empty():
    client, _ = mock_client(reply(TD_NO_DATA))
    assert TwelveDataSource("k", client=client).get_bars("BTC-USD", "1d", START, END) == []


def test_twelvedata_daily_budget_and_unconfigured():
    client, rec = mock_client(reply(TD_FOREX))
    src = TwelveDataSource("k", client=client, budget=RateBudget("t", per_day=1))
    src.get_bars("EURUSD=X", "1d", START, END)
    with pytest.raises(BudgetExhausted):
        src.get_bars("EURUSD=X", "1d", START, END)
    assert len(rec.requests) == 1

    blank = TwelveDataSource("  ", client=client)
    assert blank.is_configured() is False
    with pytest.raises(SourceUnavailable):
        blank.get_bars("EURUSD=X", "1d", START, END)


# ------------------------------------------------------------------ Tiingo
TIINGO_ROWS = [
    {
        "date": "2024-01-02T00:00:00.000Z",
        "close": 472.65,
        "high": 473.67,
        "low": 470.49,
        "open": 472.16,
        "volume": 123456789,
        "adjClose": 470.12,
        "adjHigh": 471.13,
        "adjLow": 467.97,
        "adjOpen": 469.63,
        "adjVolume": 123456789,
        "divCash": 0.0,
        "splitFactor": 1.0,
    }
]


def test_tiingo_daily_bars_parse_and_auth_header():
    client, rec = mock_client(reply(TIINGO_ROWS))
    bars = TiingoSource("tg-key", client=client).get_bars("spy", "1d", START, END)

    assert bars[0].ts == datetime(2024, 1, 2, tzinfo=UTC)
    assert bars[0].open == Decimal("472.16") and bars[0].volume == Decimal("123456789")
    req = rec.requests[0]
    assert req.url.path == "/tiingo/daily/SPY/prices"
    assert req.url.params["startDate"] == "2024-01-02" and req.url.params["endDate"] == "2024-01-05"
    assert req.headers["Authorization"] == "Token tg-key" and "token" not in req.url.params


def test_tiingo_intraday_is_source_unavailable_without_a_call():
    client, rec = mock_client(reply(TIINGO_ROWS))
    with pytest.raises(SourceUnavailable, match="1d"):
        TiingoSource("k", client=client).get_bars("SPY", "5m", START, END)
    assert rec.requests == []


def test_tiingo_unknown_ticker_404_returns_empty():
    client, _ = mock_client(reply({"detail": "Not found."}, 404))
    assert TiingoSource("k", client=client).get_bars("NOPE", "1d", START, END) == []


def test_tiingo_auth_and_quota_errors():
    client, _ = mock_client(reply({"detail": "Invalid token."}, 401))
    with pytest.raises(SourceUnavailable, match="401"):
        TiingoSource("k", client=client).get_bars("SPY", "1d", START, END)
    client, _ = mock_client(reply({"detail": "You have exceeded your hourly limit."}, 429))
    with pytest.raises(SourceUnavailable, match="429"):
        TiingoSource("k", client=client).get_bars("SPY", "1d", START, END)


# ----------------------------------------------------------------- Massive
MASSIVE_PAGE1 = {
    "ticker": "SPY",
    "queryCount": 2,
    "resultsCount": 1,
    "adjusted": True,
    "results": [
        {
            "v": 123456789,
            "vw": 472.1,
            "o": 472.16,
            "c": 472.65,
            "h": 473.67,
            "l": 470.49,
            "t": 1704171600000,
            "n": 500000,
        }
    ],
    "status": "OK",
    "request_id": "abc",
    "count": 1,
    "next_url": "https://api.massive.com/v2/aggs/ticker/SPY/range/1/day/1704171600000/"
    "1704412800000?cursor=bGltaXQ9Mg",
}
MASSIVE_PAGE2 = {
    "ticker": "SPY",
    "queryCount": 1,
    "resultsCount": 1,
    "adjusted": True,
    "results": [
        {
            "v": 98765432,
            "vw": 469.5,
            "o": 470.43,
            "c": 468.79,
            "h": 471.19,
            "l": 468.17,
            "t": 1704258000000,
            "n": 400000,
        }
    ],
    "status": "DELAYED",
    "request_id": "def",
    "count": 1,
}
MASSIVE_EMPTY = {
    "ticker": "SPY",
    "queryCount": 0,
    "resultsCount": 0,
    "adjusted": True,
    "status": "OK",
    "request_id": "ghi",
}


def test_massive_default_base_url_pagination_and_epoch_ms():
    def responder(request: httpx.Request) -> httpx.Response:
        page = MASSIVE_PAGE2 if request.url.params.get("cursor") else MASSIVE_PAGE1
        return httpx.Response(200, json=page)

    client, rec = mock_client(responder)
    src = MassiveSource("mk", client=client)
    assert src.base_url == DEFAULT_BASE_URL == "https://api.massive.com"
    bars = src.get_bars("SPY", "1d", START, END)

    assert [b.close for b in bars] == [Decimal("472.65"), Decimal("468.79")]
    assert bars[0].ts == datetime(2024, 1, 2, 5, tzinfo=UTC)
    assert bars[0].volume == Decimal("123456789")
    first, second = rec.requests
    assert first.url.host == "api.massive.com"
    assert first.url.path == (
        f"/v2/aggs/ticker/SPY/range/1/day/{int(START.timestamp() * 1000)}"
        f"/{int(END.timestamp() * 1000)}"
    )
    assert first.url.params["adjusted"] == "true" and first.url.params["sort"] == "asc"
    assert first.url.params["limit"] == "50000"
    assert first.headers["Authorization"] == "Bearer mk" and "apiKey" not in first.url.params
    assert second.url.params["cursor"] == "bGltaXQ9Mg"
    assert second.headers["Authorization"] == "Bearer mk"


def test_massive_span_mapping_and_share_class():
    client, rec = mock_client(reply(MASSIVE_EMPTY))
    assert MassiveSource("mk", client=client).get_bars("BRK-B", "15m", START, END) == []
    assert "/v2/aggs/ticker/BRK.B/range/15/minute/" in rec.requests[0].url.path


def test_massive_errors_become_source_unavailable():
    bad_key = {"status": "ERROR", "request_id": "x", "error": "Unknown API Key"}
    client, _ = mock_client(reply(bad_key))
    with pytest.raises(SourceUnavailable, match="Unknown API Key"):
        MassiveSource("mk", client=client).get_bars("SPY", "1d", START, END)
    throttled = {"status": "ERROR", "error": "exceeded the maximum requests"}
    client, _ = mock_client(reply(throttled, 429))
    with pytest.raises(SourceUnavailable, match="429"):
        MassiveSource("mk", client=client).get_bars("SPY", "1d", START, END)


def test_massive_default_budget_is_five_per_minute():
    client, rec = mock_client(reply(MASSIVE_EMPTY))
    src = MassiveSource("mk", client=client)
    for _ in range(5):
        src.get_bars("SPY", "1d", START, END)
    with pytest.raises(BudgetExhausted):
        src.get_bars("SPY", "1d", START, END)
    assert len(rec.requests) == 5


def test_massive_unconfigured_and_custom_base_url():
    src = MassiveSource("", base_url="https://api.polygon.io/", client=mock_client(reply({}))[0])
    assert src.is_configured() is False and src.base_url == "https://api.polygon.io"
    with pytest.raises(SourceUnavailable):
        src.get_bars("SPY", "1d", START, END)


# -------------------------------------------------------------------- FRED
FRED_OBS = {
    "realtime_start": "2024-01-06",
    "realtime_end": "2024-01-06",
    "observation_start": "2024-01-02",
    "observation_end": "2024-01-05",
    "units": "lin",
    "output_type": 1,
    "file_type": "json",
    "order_by": "observation_date",
    "sort_order": "asc",
    "count": 4,
    "offset": 0,
    "limit": 100000,
    "observations": [
        {
            "realtime_start": "2024-01-06",
            "realtime_end": "2024-01-06",
            "date": "2024-01-01",
            "value": ".",
        },
        {
            "realtime_start": "2024-01-06",
            "realtime_end": "2024-01-06",
            "date": "2024-01-02",
            "value": "70.38",
        },
        {
            "realtime_start": "2024-01-06",
            "realtime_end": "2024-01-06",
            "date": "2024-01-03",
            "value": "72.70",
        },
        {
            "realtime_start": "2024-01-06",
            "realtime_end": "2024-01-06",
            "date": "2024-01-04",
            "value": "72.19",
        },
    ],
}
FRED_BAD_KEY = {
    "error_code": 400,
    "error_message": "Bad Request.  The value for variable api_key is not registered.",
}


def test_fred_bars_skip_missing_observations():
    client, rec = mock_client(reply(FRED_OBS))
    bars = FREDSource("fk", client=client).get_bars("FRED:DCOILWTICO", "1d", START, END)

    assert len(bars) == 3  # the '.' row is dropped
    assert bars[0].ts == datetime(2024, 1, 2, tzinfo=UTC)
    assert bars[0].open == bars[0].high == bars[0].low == bars[0].close == Decimal("70.38")
    assert bars[0].volume is None
    params = rec.requests[0].url.params
    assert rec.requests[0].url.path == "/fred/series/observations"
    assert params["series_id"] == "DCOILWTICO" and params["api_key"] == "fk"
    assert params["file_type"] == "json"
    assert params["observation_start"] == "2024-01-02"
    assert params["observation_end"] == "2024-01-05"


def test_fred_rejects_non_fred_symbols_and_intraday_without_calling():
    client, rec = mock_client(reply(FRED_OBS))
    src = FREDSource("fk", client=client)
    with pytest.raises(SourceUnavailable, match="not a FRED symbol"):
        src.get_bars("CL=F", "1d", START, END)
    with pytest.raises(SourceUnavailable, match="1d"):
        src.get_bars("FRED:DCOILWTICO", "1h", START, END)
    assert rec.requests == []


def test_fred_bad_key_and_unconfigured():
    client, _ = mock_client(reply(FRED_BAD_KEY, 400))
    with pytest.raises(SourceUnavailable, match="400"):
        FREDSource("fk", client=client).get_bars("FRED:DCOILWTICO", "1d", START, END)
    blank = FREDSource("", client=client)
    assert blank.is_configured() is False
    with pytest.raises(SourceUnavailable):
        blank.get_bars("FRED:DCOILWTICO", "1d", START, END)


def test_fred_check_probes_latest_wti():
    client, rec = mock_client(reply(FRED_OBS))
    result = FREDSource("fk", client=client).check()
    assert result.ok and "DCOILWTICO" in result.detail
    params = rec.requests[0].url.params
    assert params["limit"] == "1" and params["sort_order"] == "desc"


# --------------------------------------------------------------------- EIA
def eia_payload(rows, total):
    return {
        "response": {
            "total": str(total),
            "dateFormat": "YYYY-MM-DD",
            "frequency": "daily",
            "data": rows,
            "description": "Spot prices",
        },
        "request": {"command": "/v2/seriesid/PET.RWTC.D", "params": {"data": ["value"]}},
        "apiVersion": "2.1.8",
    }


EIA_ROWS = [
    {
        "period": "2024-01-02",
        "duoarea": "Y35NY",
        "area-name": "NA",
        "product": "EPCWTI",
        "product-name": "WTI Crude Oil",
        "process": "PF4",
        "process-name": "Spot Price FOB",
        "series": "RWTC",
        "series-description": "Cushing, OK WTI Spot Price FOB",
        "value": "70.38",
        "units": "$/BBL",
    },
    {"period": "2024-01-03", "series": "RWTC", "value": "72.7", "units": "$/BBL"},
    {"period": "2024-01-04", "series": "RWTC", "value": None, "units": "$/BBL"},
]


def test_eia_alias_mapping_and_bars():
    client, rec = mock_client(reply(eia_payload(EIA_ROWS, 3)))
    bars = EIASource("ek", client=client).get_bars("EIA:RWTC", "1d", START, END)

    assert len(bars) == 2  # null value dropped
    assert bars[0].ts == datetime(2024, 1, 2, tzinfo=UTC)
    assert bars[1].open == bars[1].close == Decimal("72.7") and bars[1].volume is None
    req = rec.requests[0]
    assert req.url.path == "/v2/seriesid/PET.RWTC.D"
    params = req.url.params
    assert params["api_key"] == "ek" and params["data[0]"] == "value"
    assert params["start"] == "2024-01-02" and params["end"] == "2024-01-05"
    assert params["sort[0][column]"] == "period" and params["sort[0][direction]"] == "asc"
    assert params["offset"] == "0" and params["length"] == "5000"


def test_eia_full_series_id_passthrough_and_offset_paging():
    weekly = [
        {"period": "2024-01-05", "value": "432400"},
        {"period": "2024-01-12", "value": "429900"},
    ]
    tail = [{"period": "2024-01-19", "value": "420700"}]

    def responder(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/seriesid/PET.WCESTUS1.W"
        rows = tail if request.url.params["offset"] == "2" else weekly
        return httpx.Response(200, json=eia_payload(rows, 3))

    client, rec = mock_client(responder)
    bars = EIASource("ek", client=client).get_bars(
        "EIA:PET.WCESTUS1.W", "1d", START, datetime(2024, 1, 31, tzinfo=UTC)
    )
    assert [b.close for b in bars] == [Decimal("432400"), Decimal("429900"), Decimal("420700")]
    assert len(rec.requests) == 2


def test_eia_errors_and_non_eia_symbols():
    client, rec = mock_client(reply({"error": "API_KEY_MISSING", "code": 403}, 403))
    src = EIASource("ek", client=client)
    with pytest.raises(SourceUnavailable, match="403"):
        src.get_bars("EIA:RBRTE", "1d", START, END)
    with pytest.raises(SourceUnavailable, match="not an EIA symbol"):
        src.get_bars("CL=F", "1d", START, END)
    assert len(rec.requests) == 1
    assert EIASource("", client=client).is_configured() is False


def test_eia_period_parsing_handles_annual_monthly_daily():
    assert period_to_ts("2024") == datetime(2024, 1, 1, tzinfo=UTC)
    assert period_to_ts("2024-02") == datetime(2024, 2, 1, tzinfo=UTC)
    assert period_to_ts("2024-01-05") == datetime(2024, 1, 5, tzinfo=UTC)


# ------------------------------------------------------------- Public.com
def test_public_stub_is_unconfigured_and_explains_why():
    src = public_source.build(Settings(_env_file=None, public_api_key="k", public_api_secret="s"))
    assert isinstance(src, MarketDataSource) and src.is_configured() is False
    check = src.check()
    assert check.ok is False and check.configured is False
    assert "period-bucketed" in check.detail and "secret is present" in check.detail
    with pytest.raises(SourceUnavailable):
        src.get_bars("AAPL", "1d", START, END)


# ------------------------------------------------------------- build(settings)
MODULES = [alpaca_source, twelvedata_source, tiingo_source, massive_source, fred_source, eia_source]
KEY_FIELDS = (
    "alpaca_api_key",
    "alpaca_api_secret",
    "twelvedata_api_key",
    "tiingo_api_key",
    "massive_api_key",
    "fred_api_key",
    "eia_api_key",
)


def test_build_with_blank_keys_is_unconfigured():
    settings = Settings(_env_file=None, **dict.fromkeys(KEY_FIELDS, ""))
    for module in MODULES:
        src = module.build(settings)
        assert isinstance(src, MarketDataSource), module.__name__
        assert src.is_configured() is False, module.__name__
        assert src.check().configured is False, module.__name__


def test_build_with_keys_is_configured_and_honours_urls():
    settings = Settings(
        _env_file=None,
        alpaca_data_url="https://data.sandbox.alpaca.markets/",
        **dict.fromkeys(KEY_FIELDS, "x"),
    )
    for module in MODULES:
        src = module.build(settings)
        assert src.is_configured() is True, module.__name__
        assert src.name and src.asset_classes, module.__name__
    assert alpaca_source.build(settings).data_url == "https://data.sandbox.alpaca.markets"
    assert massive_source.build(settings).base_url == DEFAULT_BASE_URL
