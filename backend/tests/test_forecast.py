"""Forecast sidecar workstream (docs/research/deferred-for-host-limitations.md, TimesFM row):
the ForecastProvider port over httpx.MockTransport (no sidecar, no network), the
persistence null's arithmetic, the quantile -> direction/confidence mapping, the calendar
horizon, the skip rules and prediction registration (rolled-back db_session, nonce
instruments - lessons/0008), the worker wiring, and the compose/Dockerfile shape (parsed,
no Docker)."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from sqlalchemy import select

from sova.config import Settings
from sova.intelligence import forecast_agent as fa
from sova.models import Agent, AgentRun, Bar, Event, Instrument, Prediction, PredictionEvidence
from sova.providers.forecast import (
    DEFAULT_QUANTILES,
    Forecast,
    ForecastProvider,
    ForecastUnavailable,
    PersistenceProvider,
    Series,
    TimesFMHTTPProvider,
    get_forecast_provider,
    normalise_quantiles,
    realized_vol,
)
from sova.worker import forecast_jobs
from sova.worker.jobs import JobFailed
from tests.conftest import requires_db

REPO = Path(__file__).resolve().parents[2]
SETTINGS = Settings(_env_file=None)
LEVELS = list(DEFAULT_QUANTILES)


def _body(series, horizon, model="google/timesfm-2.5-200m-pytorch@abc123def456", bump=0.0):
    """A sidecar-shaped response: median drifts +bump %/step, deciles fan out around it."""
    rows = []
    for s in series:
        last = s["values"][-1]
        paths = {
            f"{q:g}": [
                last * (1 + bump / 100 * k + (q - 0.5) * 0.04 * math.sqrt(k))
                for k in range(1, horizon + 1)
            ]
            for q in LEVELS
        }
        rows.append(
            {"id": s["id"], "point": paths["0.5"], "mean": paths["0.5"], "quantiles": paths}
        )
    return {
        "model": model,
        "horizon": horizon,
        "quantiles": LEVELS,
        "series": rows,
        "timing_ms": {"inference": 7},
    }


def _provider(handler, **kw) -> TimesFMHTTPProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return TimesFMHTTPProvider("http://sidecar.test", client=client, sleep=lambda s: None, **kw)


# ------------------------------------------------------------------ the port
def test_series_and_forecast_validate_their_shape():
    with pytest.raises(ValueError, match="at least 2"):
        Series("x", [1.0])
    with pytest.raises(ValueError, match="non-finite"):
        Series("x", [1.0, float("nan")])
    s = Series("x", [Decimal("1.5"), 2])
    assert s.values == [1.5, 2.0] and s.last == 2.0
    with pytest.raises(ValueError, match="no median"):
        Forecast("x", 2, {0.1: [1, 1], 0.9: [2, 2]}, "m")
    with pytest.raises(ValueError, match="expected 2"):
        Forecast("x", 2, {0.5: [1.0]}, "m")
    fc = Forecast("x", 3, {0.1: [1, 1, 1], 0.5: [2, 2, 2.5], 0.9: [3, 3, 3]}, "m", mean=[2, 2, 2])
    assert fc.point == [2.0, 2.0, 2.5] and fc.at(3) == 2.5 and fc.at(1, 0.9) == 3.0
    assert fc.step_quantiles(3) == {0.1: 1.0, 0.5: 2.5, 0.9: 3.0}
    assert fc.as_dict()["quantiles"]["0.5"] == [2.0, 2.0, 2.5]
    assert normalise_quantiles([0.9, 0.1]) == (0.1, 0.5, 0.9)
    with pytest.raises(ValueError):
        normalise_quantiles([1.0])


def test_timesfm_request_and_response_mapping():
    seen: list[dict] = []

    def handler(request: httpx.Request):
        assert request.url.path == "/forecast"
        body = httpx.Response(200).json if False else None  # noqa: F841 (keeps linters quiet)
        payload = __import__("json").loads(request.content)
        seen.append(payload)
        resp = _body(payload["series"], payload["horizon"], bump=0.5)
        resp["series"].reverse()  # order in the reply must not matter
        return httpx.Response(200, json=resp)

    prov = _provider(handler)
    series = [Series("SPY", [100.0, 101.0, 102.0]), Series("QQQ", [50.0, 51.0, 50.5])]
    out = prov.forecast(series, horizon=3, quantiles=[0.1, 0.5, 0.9])
    assert seen[0]["horizon"] == 3 and seen[0]["quantiles"] == [0.1, 0.5, 0.9]
    assert [s["id"] for s in seen[0]["series"]] == ["SPY", "QQQ"]
    assert (
        seen[0]["series"][0]["values"] == [100.0, 101.0, 102.0]
        and seen[0]["series"][0]["freq"] == "D"
    )
    assert [f.id for f in out] == ["SPY", "QQQ"]  # input order, not reply order
    spy = out[0]
    assert spy.horizon == 3 and spy.model.startswith("google/timesfm-2.5-200m-pytorch@")
    assert prov.model == spy.model
    assert spy.point == spy.quantiles[0.5] and spy.mean is not None
    assert spy.at(1, 0.1) < spy.at(1, 0.5) < spy.at(1, 0.9)
    assert spy.at(3, 0.5) == pytest.approx(102.0 * 1.015)


def test_timesfm_retries_on_503_then_succeeds_and_gives_up():
    calls: list[int] = []
    sleeps: list[float] = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"status": "loading"})
        payload = __import__("json").loads(request.content)
        return httpx.Response(200, json=_body(payload["series"], payload["horizon"]))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    prov = TimesFMHTTPProvider(
        "http://sidecar.test/", client=client, sleep=sleeps.append, base_delay=2.0
    )
    assert prov.url == "http://sidecar.test"
    out = prov.forecast([Series("SPY", [1.0, 2.0, 3.0])], horizon=2)
    assert len(out) == 1 and len(calls) == 3 and sleeps == [2.0, 4.0]
    with pytest.raises(ForecastUnavailable, match="HTTP 503"):
        _provider(lambda r: httpx.Response(503, json={"status": "loading"}), attempts=2).forecast(
            [Series("SPY", [1.0, 2.0])], horizon=1
        )


def test_timesfm_network_error_and_bad_request_are_unavailable():
    def refused(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(ForecastUnavailable, match="unreachable"):
        _provider(refused, attempts=2).forecast([Series("SPY", [1.0, 2.0])], horizon=1)
    calls: list[int] = []

    def rejected(request):
        calls.append(1)
        return httpx.Response(
            422, json={"detail": [{"loc": ["body", "horizon"], "msg": "too big"}]}
        )

    with pytest.raises(ForecastUnavailable, match="rejected .*HTTP 422"):
        _provider(rejected).forecast([Series("SPY", [1.0, 2.0])], horizon=1)
    assert len(calls) == 1  # a 4xx is our bug: no retry


def test_timesfm_malformed_bodies_are_unavailable():
    s = [Series("SPY", [1.0, 2.0, 3.0])]
    with pytest.raises(ForecastUnavailable, match="no series"):
        _provider(lambda r: httpx.Response(200, json={"model": "m"})).forecast(s, horizon=1)
    with pytest.raises(ForecastUnavailable, match="no forecast for 'SPY'"):
        _provider(
            lambda r: httpx.Response(200, json={"model": "m", "series": [{"id": "QQQ"}]})
        ).forecast(s, horizon=1)
    short = {
        "model": "m",
        "series": [{"id": "SPY", "quantiles": {f"{q:g}": [1.0] for q in LEVELS}}],
    }
    with pytest.raises(ForecastUnavailable, match="expected 2"):
        _provider(lambda r: httpx.Response(200, json=short)).forecast(s, horizon=2)
    missing = {"model": "m", "series": [{"id": "SPY", "quantiles": {"0.5": [1.0]}}]}
    with pytest.raises(ForecastUnavailable, match="lacks quantiles"):
        _provider(lambda r: httpx.Response(200, json=missing)).forecast(s, horizon=1)
    with pytest.raises(ForecastUnavailable, match="not a JSON object"):
        _provider(lambda r: httpx.Response(200, text="<html>")).forecast(s, horizon=1)


def test_timesfm_batches_and_health():
    posts: list[int] = []

    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "model": "repo@sha"})
        posts.append(1)
        payload = __import__("json").loads(request.content)
        return httpx.Response(200, json=_body(payload["series"], payload["horizon"]))

    prov = _provider(handler, batch=2)
    out = prov.forecast([Series(f"S{i}", [1.0, 2.0]) for i in range(5)], horizon=1)
    assert len(out) == 5 and len(posts) == 3
    assert prov.health()["status"] == "ok" and prov.model == "repo@sha"
    with pytest.raises(ForecastUnavailable, match="loading"):
        _provider(lambda r: httpx.Response(503, json={"status": "loading"})).health()
    with pytest.raises(ForecastUnavailable, match="unreachable"):

        def down(request):
            raise httpx.ConnectError("down")

        _provider(down).health()


# -------------------------------------------------------------- persistence
def test_persistence_bands_are_flat_median_lognormal_and_sqrt_time():
    sigma = 0.01
    values = [
        100.0 * math.exp(sigma * ((-1) ** i)) ** (i % 7) for i in range(120)
    ]  # noisy but positive
    prov = PersistenceProvider(vol_lookback=60)
    assert prov.name == "persistence" and prov.model == "persistence-vol60"
    [fc] = prov.forecast([Series("X", values)], horizon=9)
    last = values[-1]
    assert fc.point == [last] * 9 and fc.mean == [last] * 9
    for k in range(1, 10):
        q = fc.step_quantiles(k)
        assert q[0.1] < q[0.5] == last < q[0.9]
        assert q[0.1] * q[0.9] == pytest.approx(last * last, rel=1e-9)  # symmetric in log space
    w1 = math.log(fc.at(1, 0.9) / last)
    w4 = math.log(fc.at(4, 0.9) / last)
    w9 = math.log(fc.at(9, 0.9) / last)
    assert w4 / w1 == pytest.approx(2.0, rel=1e-9) and w9 / w1 == pytest.approx(3.0, rel=1e-9)
    s = fc.raw["sigma_daily"]
    assert w1 == pytest.approx(1.2815515655 * s, rel=1e-6)  # z(0.9) * sigma
    assert realized_vol(values, 60) == s
    # a constant series still yields ordered (degenerate) bands; too few points is a miss
    [flat] = prov.forecast([Series("F", [5.0] * 30)], horizon=2)
    assert flat.at(2, 0.1) <= flat.at(2, 0.5) <= flat.at(2, 0.9)
    with pytest.raises(ForecastUnavailable, match="needs >= 20"):
        prov.forecast([Series("S", [1.0, 2.0, 3.0])], horizon=1)
    with pytest.raises(ValueError, match="horizon"):
        prov.forecast([Series("S", values)], horizon=0)


# ------------------------------------------------------------------ mapping
def test_quantile_cdf_interpolates_extrapolates_and_clamps():
    pts = {0.1: 90.0, 0.5: 100.0, 0.9: 110.0}
    assert fa.quantile_cdf(pts, 100.0) == pytest.approx(0.5)
    assert fa.quantile_cdf(pts, 95.0) == pytest.approx(0.3)
    assert fa.quantile_cdf(pts, 90.0) == pytest.approx(0.1)
    assert fa.quantile_cdf(pts, 110.0) == pytest.approx(0.9)
    assert fa.quantile_cdf(pts, 88.0) == pytest.approx(0.02)  # tail slope 0.04 per unit
    assert fa.quantile_cdf(pts, 80.0) == 0.0 and fa.quantile_cdf(pts, 120.0) == 1.0
    crossed = {0.1: 101.0, 0.5: 100.0, 0.9: 102.0}  # quantile crossing is made monotone
    assert fa.quantile_cdf(crossed, 101.0) == pytest.approx(0.5)
    flat = {0.1: 100.0, 0.5: 100.0, 0.9: 100.0}
    assert fa.quantile_cdf(flat, 99.0) == 0.0 and fa.quantile_cdf(flat, 101.0) == 1.0
    assert fa.quantile_cdf(flat, 100.0) == pytest.approx(0.9)


def _fan(last, move_pct, spread=0.04):
    return {q: last * (1 + move_pct / 100 + (q - 0.5) * spread) for q in LEVELS}


def test_call_mapping_direction_confidence_and_band():
    up = fa.call_from_quantiles("SPY", 100.0, _fan(100.0, 1.0))
    assert up.direction == "up" and up.median_move_pct == pytest.approx(1.0)
    # deciles at h: 99.4, 99.8, 100.2, 100.6, 101 ... 102.6 -> F(100.5) between q0.3 and q0.4
    assert up.confidence == pytest.approx(1 - (0.3 + 0.3 / 0.4 * 0.1), abs=1e-6)
    assert up.magnitude_min_pct == 0.5 and up.magnitude_max_pct == pytest.approx(2.6, abs=1e-6)
    down = fa.call_from_quantiles("SPY", 100.0, _fan(100.0, -1.0))
    assert down.direction == "down" and down.confidence == pytest.approx(up.confidence, abs=1e-6)
    assert down.magnitude_max_pct == pytest.approx(2.6, abs=1e-6)
    neutral = fa.call_from_quantiles("SPY", 100.0, _fan(100.0, 0.1, spread=0.004))
    assert neutral.direction == "neutral" and neutral.magnitude_min_pct is None
    assert neutral.magnitude_max_pct == 0.5 and neutral.confidence == fa.MAX_CONFIDENCE
    wide = fa.call_from_quantiles("SPY", 100.0, _fan(100.0, 1.0, spread=0.12))
    assert wide.direction == "up" and wide.confidence < up.confidence  # wider spread, less sure
    for move in (0.6, 0.75, 2.0, 5.0, -0.6, -3.0):  # off the +/-0.5 boundary (float ties)
        for spread in (0.01, 0.05, 0.2):
            c = fa.call_from_quantiles("X", 50.0, _fan(50.0, move, spread))
            assert c.direction in ("up", "down") and 0.5 <= c.confidence <= fa.MAX_CONFIDENCE
            assert c.magnitude_min_pct == 0.5 <= c.magnitude_max_pct
    assert fa.call_from_quantiles("X", 100.0, _fan(100.0, 0.49)).direction == "neutral"
    with pytest.raises(ValueError, match="median"):
        fa.call_from_quantiles("X", 100.0, {0.1: 1.0, 0.9: 2.0})
    d = up.as_dict()
    assert d["quantiles_at_h"]["0.9"] == pytest.approx(102.6) and 0 <= d["cdf_at_last"] <= 1
    assert d["p_up"] == pytest.approx(up.confidence, abs=1e-4) and d["band_pct"] == 0.5
    assert d["p_up"] + d["p_neutral"] + d["p_down"] == pytest.approx(1.0, abs=2e-3)
    assert neutral.probs["neutral"] > 0.95  # the clamp bites `confidence`, not the raw probability


def test_horizon_end_walks_the_exchange_calendar_and_crypto_days():
    friday_close = datetime(2026, 10, 30, 20, 0, tzinfo=UTC)  # EDT; DST ends 2026-11-01
    assert fa.horizon_end_after("US", friday_close, 1) == datetime(2026, 11, 2, 21, 0, tzinfo=UTC)
    assert fa.horizon_end_after("US", friday_close, 5) == datetime(2026, 11, 6, 21, 0, tzinfo=UTC)
    tuesday_close = datetime(2026, 10, 27, 20, 0, tzinfo=UTC)
    assert fa.horizon_end_after("US", tuesday_close, 3) == datetime(2026, 10, 30, 20, 0, tzinfo=UTC)
    nse = fa.horizon_end_after("NSE", datetime(2026, 10, 30, 10, 0, tzinfo=UTC), 1)
    assert nse.weekday() < 5 and nse > datetime(2026, 10, 30, 10, 0, tzinfo=UTC) and nse.hour == 10
    c0 = datetime(2026, 10, 31, 0, 0, tzinfo=UTC)
    assert fa.horizon_end_after("CRYPTO", c0, 5) == c0 + timedelta(days=5)
    assert fa.horizon_end_after("CRYPTO", c0.replace(tzinfo=None), 1) == c0 + timedelta(days=1)


def test_forecast_core_universe_is_seeded():
    symbols = fa.universe_symbols("forecast_core")
    assert symbols == [
        "SPY",
        "QQQ",
        "IWM",
        "XLE",
        "GLD",
        "TLT",
        "BTC-USD",
        "^NSEI",
        "RELIANCE.NS",
        "CL=F",
    ]
    seeded = (REPO / "backend/sova/knowledge/seed/instruments.yaml").read_text()
    assert all(f"symbol: {s}" in seeded for s in symbols)
    with pytest.raises(KeyError):
        fa.universe_symbols("nope")


# ------------------------------------------------------------------- the DB
NOW = datetime.now(UTC)
TODAY0 = NOW.replace(hour=0, minute=0, second=0, microsecond=0)


def _instrument(session) -> Instrument:
    inst = Instrument(
        symbol=f"ZZ{uuid.uuid4().hex[:6].upper()}", exchange="TEST", asset_class="crypto"
    )
    session.add(inst)
    session.flush()
    return inst


def _bars(session, inst, n: int, end_offset_days: int = 1, drift: float = 0.001) -> list[Bar]:
    """n daily crypto bars, the last stamped `end_offset_days` days before today 00:00 UTC
    (a crypto bar closes 24 h after its stamp: offset 1 -> closed at today 00:00)."""
    rows = []
    for i in range(n):
        ts = TODAY0 - timedelta(days=end_offset_days + (n - 1 - i))
        px = Decimal(str(round(100.0 * (1 + drift) ** i, 6)))
        rows.append(
            Bar(
                instrument_id=inst.id,
                ts=ts,
                timeframe="1d",
                open=px,
                high=px,
                low=px,
                close=px,
                volume=1,
                source="test",
            )
        )
    session.add_all(rows)
    session.flush()
    return rows


class FakeProvider(ForecastProvider):
    name = "fake"
    model = "fake-model-1"

    def __init__(self, move_pct_per_step=0.4, spread=0.05):
        self.calls: list[tuple[list[str], int]] = []
        self._m, self._s = move_pct_per_step, spread

    def forecast(self, series, horizon, quantiles=None):
        self.calls.append(([s.id for s in series], horizon))
        out = []
        for s in series:
            paths = {
                q: [
                    s.last * (1 + self._m / 100 * k + (q - 0.5) * self._s * math.sqrt(k))
                    for k in range(1, horizon + 1)
                ]
                for q in LEVELS
            }
            out.append(Forecast(s.id, horizon, paths, self.model, mean=paths[0.5]))
        return out


@requires_db
def test_load_series_skips_missing_short_stale_and_unclosed(db_session):
    assert fa.load_series(db_session, f"NOPE{uuid.uuid4().hex[:4]}", NOW) == (
        None,
        "no active instrument row",
    )
    short = _instrument(db_session)
    _bars(db_session, short, 10)
    si, why = fa.load_series(db_session, short.symbol, NOW)
    assert si is None and why.startswith("insufficient history (10 < 300")
    stale = _instrument(db_session)
    _bars(db_session, stale, 320, end_offset_days=10)
    si, why = fa.load_series(db_session, stale.symbol, NOW)
    assert si is None and why.startswith("stale bars")
    fresh = _instrument(db_session)
    bars = _bars(db_session, fresh, 320)
    live = Bar(
        instrument_id=fresh.id,
        ts=TODAY0,
        timeframe="1d",
        open=1,
        high=1,
        low=1,
        close=Decimal("999"),
        source="test",
    )
    db_session.add(live)  # today's bar: its 24h close is still ahead -> must be ignored
    db_session.flush()
    si, why = fa.load_series(db_session, fresh.symbol, NOW)
    assert why is None and si.market == "CRYPTO" and len(si.bars) == 320
    assert si.last.ts == bars[-1].ts and si.last_close_at == TODAY0
    assert si.closes[-1] == float(bars[-1].close)
    si2, _ = fa.load_series(db_session, fresh.symbol, NOW, context=50)
    assert len(si2.bars) == 50 and si2.last.ts == bars[-1].ts


@requires_db
def test_run_forecast_registers_scoreable_predictions_with_run_event_and_is_idempotent(db_session):
    inst = _instrument(db_session)
    bars = _bars(db_session, inst, 320)
    last = float(bars[-1].close)
    prov = FakeProvider()
    rep = fa.run_forecast(
        db_session, prov, symbols=[inst.symbol, "NOPE-X"], horizon=5, now=NOW, trigger="manual"
    )
    assert (
        rep.provider == "fake" and rep.model == "fake-model-1" and rep.agent_key == "forecast.fake"
    )
    assert prov.calls == [([inst.symbol], 5)]
    assert rep.skipped == {"NOPE-X": "no active instrument row"} and not rep.errors
    assert len(rep.registered) == 1 and rep.inference_ms is not None and rep.seconds > 0
    row = rep.registered[0]
    assert row["direction"] == "up" and row["market"] == "CRYPTO" and row["context_bars"] == 320
    assert row["median_move_pct"] == pytest.approx(2.0, abs=1e-6)
    # F(last*1.005) sits between q0.3 (99.76 %) and q0.4 (100.88 %) of last at step 5
    assert row["confidence"] == pytest.approx(
        1 - (0.3 + (100.5 - 99.7639) / (100.8820 - 99.7639) * 0.1), abs=2e-3
    )
    pred = db_session.get(Prediction, uuid.UUID(row["prediction_id"]))
    agent = db_session.execute(select(Agent).where(Agent.key == "forecast.fake")).scalar_one()
    assert (
        pred.agent_id == agent.id
        and agent.kind == "research"
        and agent.config["model"] == "fake-model-1"
    )
    assert pred.instrument_id == inst.id and pred.market == "CRYPTO" and pred.mode == "live"
    assert pred.direction == "up" and Decimal("0.50") <= pred.confidence <= Decimal("0.95")
    assert pred.horizon_start == TODAY0 and pred.horizon_end == TODAY0 + timedelta(days=5)
    assert float(pred.magnitude_min_pct) == 0.5 and float(pred.magnitude_max_pct) > 0.5
    assert pred.attrs["model"] == "fake-model-1" and pred.attrs["last_close"] == last
    assert pred.attrs["quantiles_at_h"]["0.5"] == pytest.approx(last * 1.02, rel=1e-6)
    assert len(pred.attrs["quantile_paths"]["0.1"]) == 5 and pred.attrs["horizon_sessions"] == 5
    assert "fake-model-1 median" in pred.claim and inst.symbol in pred.claim
    # self-describing extras (forecast_eval reads them; older rows are recomputed)
    a = pred.attrs
    assert a["attrs_schema"] == fa.ATTRS_SCHEMA and a["horizon_step"] == 5
    assert a["context_requested"] == fa.CONTEXT_BARS and a["context_bars"] == 320
    assert a["quantile_levels"] == [f"{q:g}" for q in LEVELS]
    assert a["p_up"] + a["p_neutral"] + a["p_down"] == pytest.approx(1.0, abs=2e-3)
    assert a["p_up"] == pytest.approx(row["confidence"], abs=1e-3)  # up call: unclamped here
    assert a["band_lo"] == pytest.approx(last * 0.995) and a["band_hi"] == pytest.approx(
        last * 1.005
    )
    evidence = (
        db_session.execute(
            select(PredictionEvidence).where(PredictionEvidence.prediction_id == pred.id)
        )
        .scalars()
        .all()
    )
    assert len(evidence) == 1
    event = db_session.get(Event, evidence[0].event_id)
    assert event.event_type == fa.RUN_EVENT_TYPE and event.created_by_id == "forecast.fake"
    assert event.triaged_at is not None and event.attrs["symbols"] == [inst.symbol]
    assert str(event.id) == rep.event_id
    run = db_session.get(AgentRun, uuid.UUID(rep.agent_run_id))
    assert (
        run.status == "succeeded"
        and run.trigger == "manual"
        and run.output["counts"]["registered"] == 1
    )
    # same session again: idempotent (no second prediction for the same horizon_end)
    again = fa.run_forecast(db_session, prov, symbols=[inst.symbol], horizon=5, now=NOW)
    assert again.registered == [] and again.duplicates == {inst.symbol: str(pred.id)}
    n = (
        db_session.execute(select(Prediction).where(Prediction.instrument_id == inst.id))
        .scalars()
        .all()
    )
    assert len(n) == 1
    # a dry run computes the call but writes nothing
    dry = fa.run_forecast(
        db_session,
        FakeProvider(move_pct_per_step=-0.4),
        symbols=[inst.symbol],
        horizon=3,
        now=NOW,
        dry_run=True,
    )
    assert dry.registered[0]["direction"] == "down" and dry.registered[0]["prediction_id"] is None
    assert dry.event_id is None
    assert (
        len(
            db_session.execute(select(Prediction).where(Prediction.instrument_id == inst.id))
            .scalars()
            .all()
        )
        == 1
    )
    # the persistence null on the same series: a neutral call with its own probability
    null = fa.run_forecast(
        db_session, PersistenceProvider(), symbols=[inst.symbol], horizon=5, now=NOW
    )
    assert null.agent_key == "forecast.persistence" and len(null.registered) == 1
    assert null.registered[0]["direction"] == "neutral"
    assert fa.MIN_CONFIDENCE <= null.registered[0]["confidence"] <= fa.MAX_CONFIDENCE
    shown = fa.show_forecasts(db_session, inst.symbol)
    assert {r["agent"] for r in shown} == {"forecast.persistence", "forecast.fake"}
    fake_row = next(r for r in shown if r["agent"] == "forecast.fake")
    assert fake_row["direction"] == "up" and fake_row["status"] == "open"
    assert fake_row["q90"] is not None and fake_row["id"] == str(pred.id)
    # `show` detail: context, horizon, deciles at h, derived probabilities, the registered call
    assert fake_row["context_bars"] == 320 and fake_row["context_requested"] == fa.CONTEXT_BARS
    assert fake_row["horizon_sessions"] == 5 and fake_row["band_pct"] == 0.5
    assert fake_row["q10"] < fake_row["median"] < fake_row["q90"]
    assert fake_row["p_up"] == pytest.approx(pred.attrs["p_up"], abs=1e-3)
    assert fake_row["claim"] == pred.claim and fake_row["brier3"] is None
    assert fake_row["eval_error"] is None and fake_row["horizon_start"] is not None
    null_row = next(r for r in shown if r["agent"] == "forecast.persistence")
    # confidence is the clamped probability (<= 0.95); the raw P(neutral) is not clamped
    assert min(fa.MAX_CONFIDENCE, null_row["p_neutral"]) == pytest.approx(
        null_row["confidence"], abs=0.01
    )


# ------------------------------------------------------------------ wiring
class FakeScheduler:
    def __init__(self):
        self.jobs = {}

    def add_cron_job(self, key, cron, fn):
        self.jobs[key] = (cron, fn)

    def start(self):
        pass

    def shutdown(self):
        pass


def test_factory_and_job_registration():
    assert isinstance(get_forecast_provider(SETTINGS), PersistenceProvider)
    assert isinstance(get_forecast_provider(SETTINGS, "persistence"), PersistenceProvider)
    with pytest.raises(ValueError, match="SOVA_FORECAST_URL"):
        get_forecast_provider(SETTINGS, "timesfm")
    with_url = Settings(_env_file=None, forecast_url="http://127.0.0.1:8100/")
    prov = get_forecast_provider(with_url)
    assert isinstance(prov, TimesFMHTTPProvider) and prov.url == "http://127.0.0.1:8100"
    with pytest.raises(ValueError, match="unknown forecast provider"):
        get_forecast_provider(with_url, "kronos")
    assert SETTINGS.forecast_horizon_sessions == 5 and SETTINGS.forecast_universe == "forecast_core"
    sched = FakeScheduler()
    forecast_jobs.register_forecast_jobs(sched, SETTINGS)
    assert sched.jobs["forecast.daily"] == ("40 22 * * 1-5", forecast_jobs.job_forecast_daily)
    sched2 = FakeScheduler()
    forecast_jobs.register_forecast_jobs(
        sched2, Settings(_env_file=None, cron_forecast="0 1 * * *")
    )
    assert sched2.jobs["forecast.daily"][0] == "0 1 * * *"
    names = [p.name for p in forecast_jobs.forecast_providers(SETTINGS)]
    assert names == ["persistence"]
    assert [p.name for p in forecast_jobs.forecast_providers(with_url)] == [
        "persistence",
        "timesfm",
    ]


def test_run_forecast_job_skips_timesfm_without_url_and_fails_when_the_sidecar_is_down(monkeypatch):
    recorded: dict = {}
    monkeypatch.setattr(
        forecast_jobs,
        "_record_run",
        lambda key, name, fn: recorded.update(key=key, name=name, fn=fn),
    )
    forecast_jobs.job_forecast_daily()
    assert recorded["key"] == "forecast.daily" and callable(recorded["fn"])

    seen: list[tuple[str, int, str]] = []

    def fake_run(session, provider, horizon, now, universe_key, trigger):
        seen.append((provider.name, horizon, universe_key))
        return SimpleNamespace(
            as_dict=lambda: {"provider": provider.name, "counts": {"registered": 1}}
        )

    out = forecast_jobs.run_forecast_job(None, SETTINGS, run_fn=fake_run)
    assert seen == [("persistence", 5, "forecast_core")]
    assert (
        out["persistence"]["counts"]["registered"] == 1
        and "SOVA_FORECAST_URL" in out["timesfm"]["skipped"]
    )

    class Down(ForecastProvider):
        name = "timesfm"
        model = "?"

        def forecast(self, series, horizon, quantiles=None):
            raise ForecastUnavailable("sidecar unreachable")

    def run_or_raise(session, provider, **kw):
        if provider.name == "timesfm":
            return provider.forecast([], 1)
        return SimpleNamespace(as_dict=lambda: {"provider": provider.name})

    with_url = Settings(_env_file=None, forecast_url="http://127.0.0.1:8100")
    with pytest.raises(JobFailed) as exc:
        forecast_jobs.run_forecast_job(
            None, with_url, providers=[PersistenceProvider(), Down()], run_fn=run_or_raise
        )
    assert exc.value.output["persistence"] == {"provider": "persistence"}  # the null's writes stand
    assert "unreachable" in exc.value.output["timesfm"]["error"]


# ------------------------------------------------------------------- compose
def test_compose_ml_service_is_profiled_loopback_only_and_pinned():
    compose = yaml.safe_load((REPO / "compose.yaml").read_text())
    ml = compose["services"]["ml"]
    assert ml["profiles"] == ["ml"] and ml["restart"] == "unless-stopped"
    assert ml["build"] == {"context": "./docker", "dockerfile": "ml.Dockerfile"}
    assert all(str(p).startswith("127.0.0.1:") for p in ml["ports"]), ml["ports"]
    assert "timesfm_weights:/weights" in ml["volumes"] and "timesfm_weights" in compose["volumes"]
    assert ml["deploy"]["resources"]["limits"]["memory"] == "4g"
    assert ml["environment"]["HF_HOME"] == "/weights" and "healthcheck" in ml
    # the sidecar URL is the WORKER's setting (M2): on the worker service, not on ml itself
    assert "SOVA_FORECAST_URL" not in ml["environment"]
    worker = compose["services"]["worker"]
    # sidecar off by default since 2026-11-22 (ledger R63): blank unless the owner opts in
    assert worker["environment"]["SOVA_FORECAST_URL"] == "${SOVA_WORKER_FORECAST_URL:-}"
    assert "ports" not in worker  # the worker serves nothing
    # every published port in the stack is bound to the loopback interface
    for name in ("db", "api", "ollama", "ml"):
        ports = compose["services"][name]["ports"]
        assert ports and all(str(p).startswith("127.0.0.1:") for p in ports), (name, ports)
    env_example = (REPO / ".env.example").read_text()
    assert "http://127.0.0.1:8100" in env_example and "http://ml:8000" in env_example
    assert "SOVA_WORKER_FORECAST_URL=" in env_example
    # TimesFM 3.0 since 2026-11-02 (ledger B40 resolved): non-commercial weights accepted for
    # this paper-only personal project; the licence condition must stay in the Dockerfile header
    dockerfile = (REPO / "docker/ml.Dockerfile").read_text()
    assert "timesfm[torch]==3.0.2" in dockerfile and "download.pytorch.org/whl/cpu" in dockerfile
    assert "timesfm[torch]==2.0.2" not in dockerfile.split("RUN pip install", 1)[1]
    assert "TIMESFM_REPO_ID=google/timesfm-3.0-pytorch" in dockerfile
    assert "Non-Commercial" in dockerfile and "IF SOVA EVER GOES COMMERCIAL OR HOSTED" in dockerfile
    assert "FROM python:3.12-slim" in dockerfile
    app = (REPO / "docker/ml/app.py").read_text()
    assert "google/timesfm-3.0-pytorch" in app and "TimesFM3Evaluator" in app
    assert 'DEVICE = "cpu"' in app and 'LICENSE = "non-commercial (TimesFM 3.0)"' in app
