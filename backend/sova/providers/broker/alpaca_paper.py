"""Alpaca paper-trading adapter (Trading API v2 on paper-api.alpaca.markets).

Structural live gate (ADR-0005): the constructor raises `LiveTradingLockedError`
for any base URL whose hostname is not exactly `paper-api.alpaca.markets`, so a
pasted live URL (api.alpaca.markets) can never build a broker; `base_url` is a
read-only property pinned to the paper host root. Redirects are never followed
(also on an injected client) and every response is checked to have come from the
paper host — a 3xx pointing anywhere else raises `LiveTradingLockedError` before
the keys could travel. Every order additionally runs `assert_paper_mode(request.mode)`.

Credentials travel only in the APCA-API-KEY-ID / APCA-API-SECRET-KEY headers; they
never appear in URLs, logs, exception text or reprs.

Order lifecycle is asynchronous: POST /v2/orders normally answers `accepted` or
`pending_new` and the fill happens later, so `submit_order` returns
status 'submitted' with no fills and the execution engine reconciles through
`get_order(broker_order_id)` (GET /v2/orders/{id}) on the next tick. `filled_qty` /
`filled_avg_price` in the order JSON are cumulative; the engine backs out the
increment against the fills it has already recorded.

Docs verified 2026-09: POST /v2/orders (symbol, qty, side, type, time_in_force,
limit_price) and GET /v2/orders/{id} return the order JSON with `id`, `status`,
`filled_qty`, `filled_avg_price`, `filled_at`; GET /v2/orders?status=open lists
working orders; GET /v2/positions; GET /v2/account (cash, equity, buying_power,
status). Order-level refusals come back as HTTP 403 (buying power) or 422 (invalid
parameters) with a JSON `message`. Limit: 200 requests/minute.

Scope: US equities/ETFs only. Crypto/options routes are deliberately not wired."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import (
    BrokerAdapter,
    FillResult,
    LiveTradingLockedError,
    OrderRequest,
    OrderResult,
    SourceCheck,
    assert_paper_mode,
)
from sova.providers.broker.sim import classify_symbol

log = logging.getLogger(__name__)

PAPER_HOST = "paper-api.alpaca.markets"
DEFAULT_TIMEOUT = 20.0

# Alpaca order lifecycle -> OrderResult.status. Anything unknown is treated as
# still working ("submitted") so a new vendor state never fakes a fill or a reject.
_CANCELLED = frozenset({"canceled", "cancelled", "expired", "replaced"})
_REJECTED = frozenset({"rejected"})
TERMINAL_STATUSES = frozenset({"filled", "cancelled", "rejected"})


class AlpacaError(RuntimeError):
    """Transport, server or auth failure talking to Alpaca — not an order rejection."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class AlpacaAuthError(AlpacaError):
    """Missing or refused API credentials (configuration problem, not market state)."""


def to_alpaca_symbol(symbol: str) -> str:
    """Yahoo-style share classes ('BRK-B') use a dot at Alpaca ('BRK.B')."""
    return symbol.strip().upper().replace("-", ".")


def from_alpaca_symbol(symbol: str) -> str:
    return symbol.strip().upper().replace(".", "-")


def map_order_status(status: str) -> str:
    """Alpaca status -> orders.status vocabulary: filled | partially_filled |
    cancelled (canceled/expired/replaced) | rejected | submitted (anything working)."""
    status = (status or "").lower()
    if status == "filled":
        return "filled"
    if status == "partially_filled":
        return "partially_filled"
    if status in _REJECTED:
        return "rejected"
    if status in _CANCELLED:
        return "cancelled"
    return "submitted"


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _parse_ts(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    try:
        ts = datetime.fromisoformat(value.strip())
    except ValueError:
        return datetime.now(UTC)
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)


def _message(payload: Any, fallback: str = "") -> str:
    if isinstance(payload, dict) and payload.get("message"):
        return str(payload["message"])
    return " ".join(str(fallback).split())[:160]


def parse_order(payload: dict[str, Any]) -> OrderResult:
    """Order JSON -> OrderResult. `fills` carries at most one entry: the CUMULATIVE
    filled quantity at the cumulative average price (that is what Alpaca reports);
    callers reconciling an order they already booked must diff against their ledger."""
    raw_status = str(payload.get("status") or "")
    status = map_order_status(raw_status)
    fills: list[FillResult] = []
    filled_qty, avg_price = _dec(payload.get("filled_qty")), _dec(payload.get("filled_avg_price"))
    if filled_qty and filled_qty > 0 and avg_price is not None:
        fills.append(
            FillResult(
                quantity=filled_qty,
                price=avg_price,
                fee=Decimal("0"),  # Alpaca paper: commission-free US equities
                filled_at=_parse_ts(payload.get("filled_at") or payload.get("updated_at")),
            )
        )
    reason = None if status == "filled" else f"alpaca status {raw_status or 'unknown'}"
    return OrderResult(
        status=status,
        broker_order_id=str(payload["id"]) if payload.get("id") is not None else None,
        fills=fills,
        reason=reason,
    )


class AlpacaPaperBroker(BrokerAdapter):
    name = "alpaca_paper"
    mode = "paper"
    # Alpaca queues market orders placed outside the session for the next open, so
    # the engine may submit deferred orders even while the calendar says closed.
    accepts_when_closed = True

    def __init__(
        self,
        api_key: str,
        secret: str,
        base_url: str = f"https://{PAPER_HOST}",
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
    ):
        parsed = urlparse(base_url or "")
        if parsed.hostname != PAPER_HOST:
            raise LiveTradingLockedError(
                f"AlpacaPaperBroker only talks to https://{PAPER_HOST}; refusing base_url "
                f"host {parsed.hostname!r} (ADR-0005: live trading is hard-gated)"
            )
        if parsed.scheme != "https":
            raise ValueError("Alpaca base_url must use https: API keys travel in headers")
        self._key = (api_key or "").strip()
        self._secret = (secret or "").strip()
        self._client = (
            client
            if client is not None
            else httpx.Client(timeout=DEFAULT_TIMEOUT, follow_redirects=False)
        )
        # Belt and braces: an injected client built with follow_redirects=True must not
        # be able to carry the keys to whatever host a 3xx names. Every request below
        # also passes follow_redirects=False explicitly.
        try:
            self._client.follow_redirects = False
        except Exception:  # pragma: no cover - exotic client doubles
            pass
        self._budget = budget or RateBudget("alpaca_paper", per_minute=200)

    @property
    def base_url(self) -> str:
        """Canonical paper root; any pasted /v2 path is dropped. Read-only by design."""
        return f"https://{PAPER_HOST}"

    def __repr__(self) -> str:  # never expose credentials
        return f"AlpacaPaperBroker(host={PAPER_HOST!r}, configured={self.is_configured()})"

    def is_configured(self) -> bool:
        return bool(self._key and self._secret)

    def _headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self._key,
            "APCA-API-SECRET-KEY": self._secret,
            "Accept": "application/json",
        }

    @staticmethod
    def _assert_paper_response(resp: httpx.Response) -> None:
        """The gate, re-checked on the way back: the answer must come from the paper
        host and must not be a redirect (never followed; the target may be live)."""
        host = resp.url.host
        if host != PAPER_HOST:
            raise LiveTradingLockedError(
                f"response came from host {host!r}, not {PAPER_HOST}; refusing (ADR-0005)"
            )
        if resp.is_redirect or 300 <= resp.status_code < 400:
            target = urlparse(resp.headers.get("location", "")).hostname
            if target != PAPER_HOST:
                raise LiveTradingLockedError(
                    f"Alpaca paper API answered HTTP {resp.status_code} redirect to host "
                    f"{target!r}; redirects are never followed (ADR-0005)"
                )
            raise AlpacaError(
                f"HTTP {resp.status_code} redirect within {PAPER_HOST}; not followed",
                resp.status_code,
            )

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """One budgeted call. Raises AlpacaAuthError when unconfigured or on 401,
        AlpacaError on network failure or 5xx, LiveTradingLockedError when the answer
        did not come straight from the paper host; returns (status, payload) otherwise
        so callers decide what a 4xx means for their endpoint."""
        if not self.is_configured():
            raise AlpacaAuthError("API key/secret not set (SOVA_ALPACA_API_KEY/_SECRET)")
        self._budget.consume()
        try:
            resp = self._client.request(
                method,
                f"{self.base_url}{path}",
                json=json,
                params=params,
                headers=self._headers(),
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise AlpacaError(f"network error: {type(exc).__name__}: {exc}") from exc
        self._assert_paper_response(resp)
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        if resp.status_code == 401:
            raise AlpacaAuthError("HTTP 401 unauthorized: Alpaca refused the API key", 401)
        if resp.status_code >= 500:
            log.warning("alpaca_paper: HTTP %s from %s %s", resp.status_code, method, path)
            raise AlpacaError(
                f"HTTP {resp.status_code}: {_message(payload, resp.text)}", resp.status_code
            )
        return resp.status_code, payload

    # ------------------------------------------------------------------ orders
    def submit_order(self, request: OrderRequest) -> OrderResult:
        assert_paper_mode(request.mode)
        reason = self._validate(request)
        if reason:
            return OrderResult(status="rejected", reason=reason)
        body: dict[str, Any] = {
            "symbol": to_alpaca_symbol(request.symbol),
            "qty": format(request.quantity, "f"),
            "side": request.side,
            "type": request.order_type,
            "time_in_force": "day",
        }
        if request.order_type == "limit":
            body["limit_price"] = format(request.limit_price, "f")
        code, payload = self._request("POST", "/v2/orders", json=body)
        if code >= 400:  # 403 buying power / 422 invalid params: the broker said no
            return OrderResult(status="rejected", reason=f"alpaca HTTP {code}: {_message(payload)}")
        if not isinstance(payload, dict):
            raise AlpacaError("unexpected order response shape", code)
        return parse_order(payload)

    def get_order(self, broker_order_id: str) -> OrderResult:
        """Current state of an accepted order (GET /v2/orders/{id}); `fills` holds the
        cumulative filled quantity/average price. Raises AlpacaError when the id is
        unknown to Alpaca (never a silent 'rejected')."""
        code, payload = self._request("GET", f"/v2/orders/{quote(str(broker_order_id), safe='')}")
        if code == 404:
            raise AlpacaError(f"order {broker_order_id} not found at Alpaca", 404)
        if code >= 400:
            raise AlpacaError(f"order {broker_order_id}: HTTP {code}: {_message(payload)}", code)
        if not isinstance(payload, dict):
            raise AlpacaError("unexpected order response shape", code)
        return parse_order(payload)

    def list_open_orders(self) -> list[tuple[str, OrderResult]]:
        """(symbol, OrderResult) for every working order on the paper account."""
        code, payload = self._request(
            "GET", "/v2/orders", params={"status": "open", "limit": 500, "nested": "false"}
        )
        if code >= 400:
            raise AlpacaError(f"orders: HTTP {code}: {_message(payload)}", code)
        out: list[tuple[str, OrderResult]] = []
        for row in payload or []:
            if isinstance(row, dict):
                out.append((from_alpaca_symbol(str(row.get("symbol", ""))), parse_order(row)))
        return out

    @staticmethod
    def estimate_fee(asset_class: str, quantity: Decimal, price: Decimal) -> Decimal:
        """Commission-free US equities/ETFs on paper; used by the engine's sizing buffer."""
        return Decimal("0")

    @staticmethod
    def _validate(request: OrderRequest) -> str | None:
        if request.side not in ("buy", "sell"):
            return f"unknown side {request.side!r}"
        if request.quantity <= 0:
            return "quantity must be positive"
        if request.order_type not in ("market", "limit"):
            return f"unsupported order type {request.order_type!r} (market|limit)"
        if request.order_type == "limit" and request.limit_price is None:
            return "limit order needs limit_price"
        asset_class, exchange = classify_symbol(request.symbol)
        if asset_class not in ("equity", "etf") or exchange:
            where = f" on {exchange}" if exchange else ""
            return (
                f"alpaca_paper trades US equities/ETFs only; {request.symbol} looks like "
                f"{asset_class}{where}"
            )
        return None

    # ----------------------------------------------------------------- account
    def get_positions(self) -> dict[str, Decimal]:
        code, payload = self._request("GET", "/v2/positions")
        if code >= 400:
            raise AlpacaError(f"positions: HTTP {code}: {_message(payload)}", code)
        out: dict[str, Decimal] = {}
        for row in payload or []:
            qty = _dec(row.get("qty"))
            if qty is None:
                continue
            if row.get("side") == "short" and qty > 0:
                qty = -qty
            out[from_alpaca_symbol(str(row.get("symbol", "")))] = qty
        return out

    def get_account(self) -> dict[str, Decimal]:
        code, payload = self._request("GET", "/v2/account")
        if code >= 400:
            raise AlpacaError(f"account: HTTP {code}: {_message(payload)}", code)
        acct = payload if isinstance(payload, dict) else {}
        out: dict[str, Decimal] = {}
        for key in ("cash", "equity", "buying_power"):
            value = _dec(acct.get(key))
            out[key] = value if value is not None else Decimal("0")
        return out

    def check(self) -> SourceCheck:
        if not self.is_configured():
            return SourceCheck(self.name, False, "API key/secret not set", configured=False)
        try:
            code, payload = self._request("GET", "/v2/account")
        except AlpacaAuthError as exc:
            return SourceCheck(self.name, False, f"auth failed: {exc}")
        except AlpacaError as exc:
            return SourceCheck(self.name, False, f"unreachable: {exc}")
        except Exception as exc:  # check() must never raise
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")
        if code == 403:
            return SourceCheck(self.name, False, f"auth failed: HTTP 403 {_message(payload)}")
        if code >= 400:
            return SourceCheck(self.name, False, f"HTTP {code}: {_message(payload)}")
        acct = payload if isinstance(payload, dict) else {}
        return SourceCheck(
            self.name,
            True,
            f"paper account {acct.get('status')} ({acct.get('currency')}): "
            f"equity={acct.get('equity')} cash={acct.get('cash')} "
            f"buying_power={acct.get('buying_power')}",
        )
