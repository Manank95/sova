"""TimesFM over HTTP (3.0 since 2026-11-02; 2.5 before): the `ml` compose sidecar
(docker/ml/app.py) on 127.0.0.1:8100.

Wire shape (ours, not Google's):
- request  POST {url}/forecast
           {"series": [{"id": str, "values": [float, ...], "freq": "D"}],
            "horizon": int, "quantiles": [0.1, ..., 0.9]}
- response {"model": "google/timesfm-3.0-pytorch@<sha12>", "horizon": int,
            "quantiles": [levels], "series": [{"id", "point": [...], "mean": [...],
            "quantiles": {"0.1": [...], ...}}], "timing_ms": {...}}
- health   GET {url}/health -> 200 {"status": "ok", ...} once the weights are loaded,
           503 {"status": "loading"} while they download/load (first start: ~925 MB).

Retries: connection errors, 408 (request timeout), 429, 503 (loading / restarting) and the
other 5xx in `RETRY_STATUSES` back off `base_delay * 2**n` and give up after `attempts`
with `ForecastUnavailable`; any other 4xx
is our request shape being wrong and is raised at once (also `ForecastUnavailable`, with
the sidecar's validation message). The sidecar is local and keyless: nothing sensitive
travels and nothing is logged beyond ids, sizes and timings.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Sequence
from typing import Any

import httpx

from sova.providers.forecast.base import (
    Forecast,
    ForecastProvider,
    ForecastUnavailable,
    Series,
    validate_request,
)

log = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:8100"
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
MAX_BATCH = 64  # series per request; the sidecar pads to its batch size anyway

_sleep = time.sleep  # patched in tests


class TimesFMHTTPProvider(ForecastProvider):
    name = "timesfm"

    def __init__(
        self,
        url: str = DEFAULT_URL,
        timeout: float = 120.0,
        client: httpx.Client | None = None,
        attempts: int = 3,
        base_delay: float = 2.0,
        sleep=None,
        batch: int = MAX_BATCH,
    ):
        self._url = (url or DEFAULT_URL).rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)
        self._attempts = max(1, int(attempts))
        self._base_delay = base_delay
        self._sleep = sleep or _sleep
        self._batch = max(1, int(batch))
        self.model = "timesfm (version known after the first call)"

    @property
    def url(self) -> str:
        return self._url

    # ------------------------------------------------------------------- port
    def forecast(
        self,
        series: Sequence[Series],
        horizon: int,
        quantiles: Sequence[float] | None = None,
    ) -> list[Forecast]:
        horizon, levels = validate_request(series, horizon, quantiles)
        out: list[Forecast] = []
        for i in range(0, len(series), self._batch):
            chunk = list(series[i : i + self._batch])
            body = {
                "series": [{"id": s.id, "values": s.values, "freq": s.freq} for s in chunk],
                "horizon": horizon,
                "quantiles": list(levels),
            }
            t0 = time.perf_counter()
            payload = self._post_json("/forecast", body)
            ms = int((time.perf_counter() - t0) * 1000)
            out.extend(self._parse(payload, chunk, horizon, levels))
            log.info(
                "timesfm: %d series x %d steps in %d ms (%s)", len(chunk), horizon, ms, self.model
            )
        return out

    def health(self) -> dict[str, Any]:
        """The sidecar's /health body; raises ForecastUnavailable when it is down or loading."""
        try:
            resp = self._client.get(f"{self._url}/health")
        except httpx.HTTPError as exc:
            raise ForecastUnavailable(
                f"timesfm sidecar unreachable at {self._url} ({type(exc).__name__}); "
                "start it with `make ml-up`"
            ) from exc
        body = _json_or_none(resp)
        if resp.status_code == 503:
            raise ForecastUnavailable(
                f"timesfm sidecar still loading weights: {body or resp.text[:200]}"
            )
        if resp.status_code != 200:
            raise ForecastUnavailable(f"timesfm sidecar /health HTTP {resp.status_code}")
        if isinstance(body, dict) and body.get("model"):
            self.model = str(body["model"])
        return body if isinstance(body, dict) else {"status": "ok", "raw": resp.text[:200]}

    # -------------------------------------------------------------- transport
    def _post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._url}{path}"
        for n in range(self._attempts):
            last = n == self._attempts - 1
            try:
                resp = self._client.post(url, json=body)
            except httpx.HTTPError as exc:
                if last:
                    raise ForecastUnavailable(
                        f"timesfm sidecar unreachable at {self._url} after {self._attempts} "
                        f"attempts ({type(exc).__name__}); start it with `make ml-up`"
                    ) from exc
                self._backoff(n, type(exc).__name__)
                continue
            status = resp.status_code
            if 200 <= status < 300:
                payload = _json_or_none(resp)
                if not isinstance(payload, dict):
                    raise ForecastUnavailable("timesfm: response was not a JSON object")
                return payload
            if status in RETRY_STATUSES:
                if last:
                    detail = _json_or_none(resp) or resp.text[:200]
                    raise ForecastUnavailable(
                        f"timesfm: HTTP {status} after {self._attempts} attempts ({detail})"
                    )
                self._backoff(n, f"HTTP {status}")
                continue
            raise ForecastUnavailable(
                f"timesfm: request rejected (HTTP {status}): {resp.text[:300]}"
            )
        raise RuntimeError("unreachable")

    def _backoff(self, n: int, why: str) -> None:
        delay = self._base_delay * (2**n)
        log.warning(
            "timesfm %s (attempt %d/%d); retrying in %.1fs", why, n + 1, self._attempts, delay
        )
        self._sleep(delay)

    # ---------------------------------------------------------------- parsing
    def _parse(
        self, payload: dict[str, Any], chunk: list[Series], horizon: int, levels: tuple[float, ...]
    ) -> list[Forecast]:
        model = str(payload.get("model") or "").strip()
        if model:
            self.model = model
        rows = payload.get("series")
        if not isinstance(rows, list):
            raise ForecastUnavailable("timesfm: response has no series")
        by_id = {}
        for row in rows:
            if isinstance(row, dict) and "id" in row:
                by_id[str(row["id"])] = row
        out: list[Forecast] = []
        for s in chunk:
            row = by_id.get(s.id)
            if row is None:
                raise ForecastUnavailable(f"timesfm: no forecast for {s.id!r} in the response")
            quantiles_raw = row.get("quantiles")
            if not isinstance(quantiles_raw, dict):
                raise ForecastUnavailable(f"timesfm: malformed quantiles for {s.id!r}")
            paths: dict[float, list[float]] = {}
            try:
                for key, path in quantiles_raw.items():
                    q = round(float(key), 4)
                    paths[q] = [float(v) for v in path]
                mean = row.get("mean")
                mean_path = [float(v) for v in mean] if isinstance(mean, list) else None
            except (TypeError, ValueError) as exc:
                raise ForecastUnavailable(f"timesfm: non-numeric path for {s.id!r}") from exc
            missing = [q for q in levels if q not in paths]
            if missing:
                raise ForecastUnavailable(f"timesfm: {s.id!r} lacks quantiles {missing}")
            try:
                fc = Forecast(
                    id=s.id,
                    horizon=horizon,
                    quantiles={q: paths[q] for q in levels},
                    model=self.model,
                    mean=mean_path,
                    raw={"timing_ms": payload.get("timing_ms")},
                )
            except ValueError as exc:
                raise ForecastUnavailable(f"timesfm: {exc}") from exc
            if any(not math.isfinite(v) for v in fc.point):
                raise ForecastUnavailable(f"timesfm: non-finite median for {s.id!r}")
            out.append(fc)
        return out


def _json_or_none(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None
