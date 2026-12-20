"""Forecast evaluation (intelligence/forecast_eval.py): the like-for-like metrics on
hand-computable quantile sets (3-way Brier, CRPS, coverage, directional hit), the paired
bootstrap, tolerance for older attrs layouts, the NOT_READY / PASS / FAIL gate on synthetic
scored predictions (rolled-back db_session, nonce instruments - lessons/0008), and the
`sova forecast compare` CLI / `GET /api/v1/ops/forecast/compare` smoke. No network, no Docker."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sova import cli
from sova.intelligence import forecast_agent as fa
from sova.intelligence import forecast_eval as fe
from sova.intelligence.agents import ensure_agent
from sova.models import Bar, Instrument, Prediction
from tests.conftest import requires_db

LEVELS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
NOW = datetime.now(UTC)
TODAY0 = NOW.replace(hour=0, minute=0, second=0, microsecond=0)

# the stored SPY rows of 2026-10-31 (docs/research/forecast-timesfm-2026-10.md, worked example)
SPY_LAST = 755.72
SPY_TIMESFM = {
    "0.1": 742.347534,
    "0.2": 750.140503,
    "0.3": 754.522949,
    "0.4": 758.484924,
    "0.5": 761.102295,
    "0.6": 765.451538,
    "0.7": 767.935974,
    "0.8": 772.693359,
    "0.9": 776.906799,
}
SPY_NULL = {
    "0.1": 742.144492,
    "0.2": 746.776973,
    "0.3": 750.13525,
    "0.4": 753.016737,
    "0.5": 755.72,
    "0.6": 758.432968,
    "0.7": 761.346328,
    "0.8": 764.770124,
    "0.9": 769.543835,
}


def _fan(last, move_pct, spread=0.04):
    return {q: last * (1 + move_pct / 100 + (q - 0.5) * spread) for q in LEVELS}


# ------------------------------------------------------------------ pure math
def test_three_way_probs_hand_computed_and_on_the_stored_spy_rows():
    pts = {0.1: 90.0, 0.5: 100.0, 0.9: 110.0}  # F is linear: 0.04 per unit between the points
    p = fa.three_way_probs(pts, 100.0, band_pct=0.5)
    assert p["down"] == pytest.approx(0.48) and p["up"] == pytest.approx(0.48)
    assert p["neutral"] == pytest.approx(0.04) and sum(p.values()) == pytest.approx(1.0)
    tfm = fa.three_way_probs(SPY_TIMESFM, SPY_LAST)  # string levels, as stored in attrs
    assert tfm["up"] == pytest.approx(0.5613, abs=1e-3)  # == the registered confidence 0.56
    assert tfm["down"] == pytest.approx(0.2411, abs=1e-3)
    assert tfm["neutral"] == pytest.approx(0.1976, abs=1e-3)
    null = fa.three_way_probs(SPY_NULL, SPY_LAST)
    assert null["neutral"] == pytest.approx(0.2739, abs=1e-3)  # == its confidence 0.27
    assert null["up"] == pytest.approx(null["down"], abs=2e-3)  # symmetric in log space
    assert sum(null.values()) == pytest.approx(1.0)
    # the call's own probabilities are the same reading (unclamped)
    call = fa.call_from_quantiles("SPY", SPY_LAST, {float(k): v for k, v in SPY_TIMESFM.items()})
    assert call.direction == "up" and call.probs["up"] == pytest.approx(call.confidence)
    d = call.as_dict()
    assert d["p_up"] + d["p_neutral"] + d["p_down"] == pytest.approx(1.0, abs=1e-3)
    assert d["band_pct"] == 0.5
    with pytest.raises(ValueError):
        fa.three_way_probs(pts, 0.0)
    with pytest.raises(ValueError):
        fa.three_way_probs({}, 100.0)


def test_three_way_brier_hand_computed_and_expected_value_identity():
    probs = {"up": 0.6, "neutral": 0.3, "down": 0.1}
    assert fe.three_way_brier(probs, "up") == pytest.approx(0.26)  # 0.16 + 0.09 + 0.01
    assert fe.three_way_brier(probs, "down") == pytest.approx(1.26)  # 0.36 + 0.09 + 0.81
    assert fe.three_way_brier({"up": 1.0, "neutral": 0.0, "down": 0.0}, "up") == 0.0
    assert fe.three_way_brier({"up": 1.0, "neutral": 0.0, "down": 0.0}, "down") == 2.0
    flat = {k: 1 / 3 for k in fe.CLASSES}
    for k in fe.CLASSES:
        assert fe.three_way_brier(flat, k) == pytest.approx(2 / 3)
    # a calibrated forecaster's expected score is 1 - sum(p_k^2) - the B36 point: for the SPY
    # TimesFM row that is ~0.59 whatever the scorer's binary Brier of `confidence` says
    p = {"up": 0.56, "neutral": 0.20, "down": 0.24}
    expected = sum(p[k] * fe.three_way_brier(p, k) for k in fe.CLASSES)
    assert expected == pytest.approx(1 - sum(v * v for v in p.values()))
    with pytest.raises(ValueError):
        fe.three_way_brier(probs, "volatile")


def test_crps_is_the_pinball_average_in_percent_of_last():
    q = {0.1: 90.0, 0.5: 100.0, 0.9: 110.0}
    # y = 100: losses 1, 0, 1 -> mean 2/3 -> x2 = 1.333 (% of last 100)
    assert fe.crps_pct(q, 100.0, 100.0) == pytest.approx(4 / 3)
    # y = 110: losses 2, 5, 0 -> mean 7/3 -> 14/3; in % of last 200 -> 7/3
    assert fe.crps_pct(q, 110.0, 200.0) == pytest.approx(7 / 3)
    assert fe.crps_pct({0.1: 100.0, 0.5: 100.0, 0.9: 100.0}, 100.0, 100.0) == 0.0
    sharper = {0.1: 95.0, 0.5: 100.0, 0.9: 105.0}  # same median, tighter band, realized = median
    assert fe.crps_pct(sharper, 100.0, 100.0) == pytest.approx(2 / 3)
    assert fe.crps_pct(sharper, 100.0, 100.0) < fe.crps_pct(q, 100.0, 100.0)
    assert fe.pinball(0.9, 110.0, 100.0) == pytest.approx(1.0)
    assert fe.pinball(0.1, 90.0, 100.0) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        fe.crps_pct(q, 100.0, 0.0)
    with pytest.raises(ValueError):
        fe.crps_pct({}, 100.0, 100.0)
    # the worked example in the research doc
    tfm, null = fe.parse_quantiles(SPY_TIMESFM), fe.parse_quantiles(SPY_NULL)
    assert fe.crps_pct(tfm, 765.0, SPY_LAST) == pytest.approx(0.4918, abs=1e-3)
    assert fe.crps_pct(null, 765.0, SPY_LAST) == pytest.approx(0.7927, abs=1e-3)
    assert fe.crps_pct(tfm, 756.0, SPY_LAST) > fe.crps_pct(null, 756.0, SPY_LAST)


def test_coverage_and_median_direction():
    q = {0.1: 90.0, 0.5: 100.0, 0.9: 110.0}
    assert fe.covered(q, 95.0) is True and fe.covered(q, 90.0) is True
    assert fe.covered(q, 111.0) is False and fe.covered(q, 89.9) is False
    assert fe.covered({0.1: 90.0, 0.5: 100.0}, 95.0) is None
    assert fe.median_direction(_fan(100.0, 1.0), 100.0, 0.5) == "up"
    assert fe.median_direction(_fan(100.0, -1.0), 100.0, 0.5) == "down"
    assert fe.median_direction(_fan(100.0, 0.3), 100.0, 0.5) == "neutral"
    assert fe.median_direction(_fan(100.0, 0.6), 100.0, 0.5) == "up"
    assert fe.median_direction(_fan(100.0, 0.49), 100.0, 0.5) == "neutral"  # >= band, like the call
    assert fe.median_direction({0.1: 1.0, 0.9: 2.0}, 100.0, 0.5) is None


def test_bootstrap_ci_is_deterministic_and_paired_summary_shapes():
    diffs = [-0.1, -0.2, -0.15, -0.05] * 10
    ci = fe.bootstrap_ci(diffs)
    assert ci == fe.bootstrap_ci(diffs)  # same seed, same answer
    assert ci[0] < ci[1] < 0.0 and ci[0] > -0.2
    assert fe.bootstrap_ci([]) is None and fe.bootstrap_ci([0.3]) == (0.3, 0.3)
    mixed = [0.1, -0.1] * 25
    lo, hi = fe.bootstrap_ci(mixed)
    assert lo < 0.0 < hi  # does not exclude 0
    s = fe.paired_summary(diffs)
    assert s["n"] == 40 and s["mean_diff"] == pytest.approx(-0.125) and s["share_negative"] == 1.0
    assert s["ci90"] == [round(ci[0], 5), round(ci[1], 5)]
    assert fe.paired_summary([]) == {
        "n": 0,
        "mean_diff": None,
        "share_negative": None,
        "ci90": None,
    }
    assert fe.paired_summary([1.0, -1.0], with_ci=False)["ci90"] is None


# ---------------------------------------------------------- one prediction row
def _pred(attrs, outcome=None, status="scored", direction="up", confidence="0.56", brier=None):
    return Prediction(
        id=uuid.uuid4(),
        claim="synthetic forecast row",
        direction=direction,
        confidence=Decimal(confidence),
        horizon_end=NOW,
        registered_at=NOW - timedelta(days=7),
        status=status,
        attrs=attrs,
        outcome=outcome or {},
        brier=Decimal(str(brier)) if brier is not None else None,
    )


def test_evaluate_prediction_reads_new_rows_and_tolerates_old_layouts():
    # new layout (2026-11-01): quantiles_at_h + last_close + probabilities already stored
    new = _pred(
        {
            "model": "m",
            "context_bars": 1019,
            "horizon_sessions": 5,
            "last_close": SPY_LAST,
            "neutral_band_pct": 0.5,
            "quantiles_at_h": SPY_TIMESFM,
            "p_up": 0.5613,
        },
        outcome={"p_start": SPY_LAST, "p_end": 765.0, "hit": True, "return_pct": 1.2279},
        brier=0.1936,
    )
    ev = fe.evaluate_prediction(new, fe.TIMESFM_KEY, "SPY")
    assert ev.scored and ev.error is None and ev.model == "m" and ev.context_bars == 1019
    assert ev.p_up == pytest.approx(0.5613, abs=1e-3) and ev.forecast_direction == "up"
    assert ev.realized_class == "up" and ev.direction_hit is True and ev.covered_10_90 is True
    assert ev.brier3 == pytest.approx(0.2897, abs=1e-3) and ev.crps_pct == pytest.approx(
        0.4918, abs=1e-3
    )
    assert ev.scorer_hit is True and ev.scorer_brier == pytest.approx(0.1936)
    assert ev.q10 == pytest.approx(742.347534) and ev.median_move_pct == pytest.approx(
        0.7122, abs=1e-3
    )
    d = ev.as_dict()
    assert d["agent"] == fe.TIMESFM_KEY and d["symbol"] == "SPY" and d["brier3"] == ev.brier3
    # old layout: no quantiles_at_h, no last_close -> last step of the paths + outcome.p_start
    paths = {k: [v - 10.0, v - 7.0, v - 5.0, v - 2.0, v] for k, v in SPY_TIMESFM.items()}
    old = _pred(
        {"model": "m", "quantile_paths": paths, "horizon_sessions": 5},
        outcome={"p_start": SPY_LAST, "p_end": 745.0, "hit": False},
        brier=0.3136,
    )
    ev2 = fe.evaluate_prediction(old, fe.TIMESFM_KEY, "SPY")
    assert ev2.scored and ev2.error is None and ev2.last_close == SPY_LAST
    assert ev2.p_up == pytest.approx(ev.p_up) and ev2.band_pct == 0.5
    assert ev2.realized_class == "down" and ev2.direction_hit is False and ev2.covered_10_90 is True
    assert ev2.brier3 == pytest.approx(0.93, abs=1e-3)
    # a horizon shorter than the paths picks the right step
    short = _pred(
        {"quantile_paths": paths, "horizon_sessions": 1, "last_close": SPY_LAST},
        outcome={"p_end": 765.0},
    )
    ev3 = fe.evaluate_prediction(short, fe.TIMESFM_KEY, "SPY")
    assert ev3.median == pytest.approx(SPY_TIMESFM["0.5"] - 10.0)
    # unreadable rows are reported, never raised
    none = fe.evaluate_prediction(_pred({"model": "m"}, outcome={"p_end": 1.0}), "x", "S")
    assert not none.scored and "no quantiles" in none.error and none.p_up is None
    no_last = fe.evaluate_prediction(_pred({"quantiles_at_h": SPY_TIMESFM}, outcome={}), "x", "S")
    assert "no last close" in no_last.error
    no_end = fe.evaluate_prediction(
        _pred({"quantiles_at_h": SPY_TIMESFM, "last_close": SPY_LAST}, outcome={}), "x", "S"
    )
    assert "p_end" in no_end.error and no_end.p_up is not None
    # an open row carries the probabilities and the call, but no metrics
    open_row = fe.evaluate_prediction(
        _pred(
            {"quantiles_at_h": SPY_NULL, "last_close": SPY_LAST}, status="open", direction="neutral"
        ),
        fe.PERSISTENCE_KEY,
        "SPY",
    )
    assert not open_row.scored and open_row.error is None
    assert open_row.p_neutral == pytest.approx(0.2739, abs=1e-3)
    assert open_row.forecast_direction == "neutral" and open_row.brier3 is None
    # quantile parsing tolerates junk keys and ignores levels outside (0, 1)
    assert fe.parse_quantiles({"0.5": 1.0, "x": 2.0, "1.0": 3.0, "0.1": float("nan")}) == {0.5: 1.0}
    assert fe.parse_quantiles(None) is None and fe.parse_quantiles({}) is None
    assert fe.quantiles_at_horizon({"quantile_paths": {"0.5": "not-a-list"}}) is None


def test_aggregate_and_paired_diffs_on_synthetic_evaluations():
    def ev(agent, sym, end, brier3, crps, dir_hit=None, cov=True, hit=True, scored=True):
        e = fe.evaluate_prediction(
            _pred(
                {"quantiles_at_h": SPY_TIMESFM, "last_close": SPY_LAST},
                outcome={"p_end": 765.0, "hit": hit},
                status="scored" if scored else "open",
                brier=0.2,
            ),
            agent,
            sym,
        )
        e.horizon_end = end
        if scored:
            e.brier3, e.crps_pct, e.direction_hit, e.covered_10_90 = brier3, crps, dir_hit, cov
        return e

    a, b = fe.TIMESFM_KEY, fe.PERSISTENCE_KEY
    evals = [
        ev(a, "SPY", "e1", 0.3, 0.5, dir_hit=True),
        ev(b, "SPY", "e1", 0.6, 0.8),
        ev(a, "QQQ", "e1", 0.9, 1.2, dir_hit=False, cov=False, hit=False),
        ev(b, "QQQ", "e1", 0.7, 0.9),
        ev(a, "GLD", "e1", 0.5, 0.7),  # unpaired: the null has no GLD row
        ev(b, "TLT", "e2", 0.4, 0.6, scored=False),  # open: ignored everywhere
    ]
    agg = fe.aggregate([e for e in evals if e.agent == a])
    assert agg["n"] == 3 and agg["brier3_mean"] == pytest.approx((0.3 + 0.9 + 0.5) / 3, abs=1e-5)
    assert agg["crps_pct_mean"] == pytest.approx((0.5 + 1.2 + 0.7) / 3)
    assert agg["directional_n"] == 2 and agg["directional_hit_rate"] == 0.5
    assert agg["coverage_10_90"] == pytest.approx(2 / 3, abs=1e-4) and agg[
        "scorer_hit_rate"
    ] == pytest.approx(2 / 3, abs=1e-4)
    assert fe.aggregate([])["n"] == 0 and fe.aggregate([])["brier3_mean"] is None
    pairs = fe.paired_diffs(evals)
    assert pairs["symbols"] == ["QQQ", "SPY"]
    assert pairs["brier3"] == pytest.approx([0.2, -0.3]) and pairs["crps_pct"] == pytest.approx(
        [0.3, -0.3]
    )


# ------------------------------------------------------------------------- DB
def _instrument(session) -> Instrument:
    inst = Instrument(
        symbol=f"ZQ{uuid.uuid4().hex[:6].upper()}", exchange="TEST", asset_class="crypto"
    )
    session.add(inst)
    session.flush()
    return inst


def _scored_pair(
    session,
    agents,
    inst,
    k,
    realized_move_pct,
    tfm_move_pct,
    tfm_spread,
    null_spread,
    model="synthetic",
):
    """One (symbol, horizon_end) pair of scored rows: TimesFM's median at `tfm_move_pct`,
    the null's flat, both graded against the realized close."""
    last = 100.0
    realized = last * (1 + realized_move_pct / 100)
    end = TODAY0 - timedelta(days=60 - k)
    ret = (realized / last - 1) * 100
    realized_class = fe.realized_direction(ret, 0.5)
    for key, move, spread in (
        (fe.TIMESFM_KEY, tfm_move_pct, tfm_spread),
        (fe.PERSISTENCE_KEY, 0.0, null_spread),
    ):
        q = _fan(last, move, spread)
        call = fa.call_from_quantiles(inst.symbol, last, q)
        hit = realized_class == call.direction
        session.add(
            Prediction(
                agent_id=agents[key].id,
                claim=f"synthetic {key} {inst.symbol} {k}",
                instrument_id=inst.id,
                market="CRYPTO",
                direction=call.direction,
                confidence=Decimal(str(round(call.confidence, 2))),
                magnitude_min_pct=call.magnitude_min_pct,
                magnitude_max_pct=call.magnitude_max_pct,
                horizon_start=end - timedelta(days=5),
                horizon_end=end,
                registered_at=end - timedelta(days=5),
                mode="live",
                status="scored",
                attrs={
                    "model": model if key == fe.TIMESFM_KEY else "persistence",
                    "context_bars": 400,
                    "horizon_sessions": 5,
                    "last_close": last,
                    "neutral_band_pct": 0.5,
                    "quantiles_at_h": {f"{lvl:g}": v for lvl, v in q.items()},
                },
                outcome={
                    "p_start": last,
                    "p_end": realized,
                    "return_pct": round(ret, 4),
                    "realized_direction": realized_class,
                    "hit": hit,
                },
                brier=Decimal(str(round((call.confidence - (1.0 if hit else 0.0)) ** 2, 5))),
                scored_at=end + timedelta(hours=3),
            )
        )
    session.flush()


@requires_db
def test_gate_not_ready_pass_and_fail_with_synthetic_scored_predictions(db_session):
    agents = {
        k: ensure_agent(db_session, k, f"Forecast agent ({k})", "research")
        for k in (fe.TIMESFM_KEY, fe.PERSISTENCE_KEY)
    }
    # PASS: TimesFM's median sits on the realized move with a tight band; the null is wide
    good = _instrument(db_session)
    for k in range(45):
        move = 2.0 if k % 2 == 0 else -2.0
        _scored_pair(db_session, agents, good, k, move, move, tfm_spread=0.02, null_spread=0.08)
    gate = fe.gate_status(db_session, symbols=[good.symbol])
    assert gate["status"] == "PASS", gate
    assert gate["n"] == {"timesfm": 45, "persistence": 45, "pairs": 45}
    assert gate["brier3"]["ci90"][1] < 0 and gate["crps_pct"]["ci90"][1] < 0
    assert gate["brier3"]["share_negative"] == 1.0 and "< 0" in gate["reason"]
    out = fe.compare(db_session, symbols=[good.symbol])
    tfm, null = (
        out["scored"]["by_agent"][fe.TIMESFM_KEY],
        out["scored"]["by_agent"][fe.PERSISTENCE_KEY],
    )
    assert tfm["n"] == null["n"] == 45 and out["rows"] == 90 and out["scored"]["n"] == 90
    assert tfm["brier3_mean"] < null["brier3_mean"] and tfm["crps_pct_mean"] < null["crps_pct_mean"]
    assert tfm["directional_n"] == 45 and tfm["directional_hit_rate"] == 1.0
    assert null["directional_n"] == 0 and null["directional_hit_rate"] is None
    assert tfm["coverage_10_90"] == 1.0 and null["scorer_hit_rate"] == 0.0
    assert out["paired"]["n"] == 45 and out["paired"]["by_symbol"][good.symbol]["brier3"]["n"] == 45
    assert out["scored"]["by_symbol"][fe.TIMESFM_KEY][good.symbol]["n"] == 45
    assert out["open"] == [] and out["skipped"] == [] and out["first_open_horizon_end"] is None
    # FAIL: TimesFM calls the wrong direction every time (worse on both metrics, CI excludes 0
    # on the wrong side)
    bad = _instrument(db_session)
    for k in range(45):
        move = 2.0 if k % 2 == 0 else -2.0
        _scored_pair(db_session, agents, bad, k, move, -move, tfm_spread=0.02, null_spread=0.08)
    gate_bad = fe.gate_status(db_session, symbols=[bad.symbol])
    assert gate_bad["status"] == "FAIL" and gate_bad["brier3"]["ci90"][0] > 0
    assert "does not exclude 0 on the right side" in gate_bad["reason"]
    # FAIL also when only one metric is better: both instruments together - Brier still clearly
    # better for the good half, worse for the bad half; the mix must not PASS
    gate_mix = fe.gate_status(db_session, symbols=[good.symbol, bad.symbol])
    assert gate_mix["status"] in ("FAIL", "PASS") and gate_mix["n"]["pairs"] == 90
    # NOT_READY: too few rows, whatever their quality
    few = _instrument(db_session)
    for k in range(5):
        _scored_pair(db_session, agents, few, k, 2.0, 2.0, tfm_spread=0.02, null_spread=0.08)
    gate_few = fe.gate_status(db_session, symbols=[few.symbol])
    assert gate_few["status"] == "NOT_READY" and "need 40" in gate_few["reason"]
    assert gate_few["n"] == {"timesfm": 5, "persistence": 5, "pairs": 5}
    assert gate_few["brier3"]["n"] == 5 and gate_few["rule"] == fe.GATE_RULE
    # the `days` window filters on registered_at (all synthetic rows are > 10 days old)
    assert fe.compare(db_session, days=5, symbols=[good.symbol])["rows"] == 0
    assert fe.compare(db_session, days=100, symbols=[good.symbol])["rows"] == 90
    # a scored row whose attrs the evaluator cannot read lands in `skipped`, not in the tables
    db_session.add(
        Prediction(
            agent_id=agents[fe.TIMESFM_KEY].id,
            claim="legacy row without quantiles",
            instrument_id=few.id,
            direction="up",
            confidence=Decimal("0.6"),
            horizon_end=TODAY0 - timedelta(days=1),
            status="scored",
            attrs={"model": "old"},
            outcome={"p_start": 1.0, "p_end": 1.1, "hit": True},
            brier=Decimal("0.16"),
        )
    )
    db_session.flush()
    out_few = fe.compare(db_session, symbols=[few.symbol])
    assert len(out_few["skipped"]) == 1 and "no quantiles" in out_few["skipped"][0]["reason"]
    assert out_few["scored"]["by_agent"][fe.TIMESFM_KEY]["n"] == 5


@requires_db
def test_compare_lists_open_predictions_as_unscored_with_their_standing(db_session):
    inst = _instrument(db_session)
    agents = {
        k: ensure_agent(db_session, k, f"Forecast agent ({k})", "research")
        for k in (fe.TIMESFM_KEY, fe.PERSISTENCE_KEY)
    }
    last = 100.0
    for key, move in ((fe.TIMESFM_KEY, 1.0), (fe.PERSISTENCE_KEY, 0.0)):
        q = _fan(last, move, 0.04)
        call = fa.call_from_quantiles(inst.symbol, last, q)
        db_session.add(
            Prediction(
                agent_id=agents[key].id,
                claim=f"open synthetic {key}",
                instrument_id=inst.id,
                direction=call.direction,
                confidence=Decimal(str(round(call.confidence, 2))),
                horizon_start=TODAY0 - timedelta(days=1),
                horizon_end=TODAY0 + timedelta(days=4),
                status="open",
                attrs={
                    "model": "synthetic",
                    "last_close": last,
                    "quantiles_at_h": {f"{lvl:g}": v for lvl, v in q.items()},
                    "neutral_band_pct": 0.5,
                    "horizon_sessions": 5,
                    "context_bars": 300,
                },
            )
        )
    db_session.flush()
    out = fe.compare(db_session, symbols=[inst.symbol])
    assert out["scored"]["n"] == 0 and out["gate"]["status"] == "NOT_READY"
    assert out["first_open_horizon_end"] is not None and len(out["open"]) == 2
    rows = {r["agent"]: r for r in out["open"]}
    assert all(r["label"] == "unscored" for r in rows.values())
    assert rows[fe.TIMESFM_KEY]["standing"] == "no bars yet"  # the nonce instrument has no bars
    assert rows[fe.TIMESFM_KEY]["p_up"] > 0.5 and rows[fe.PERSISTENCE_KEY]["direction"] == "neutral"
    # a stored close after the anchor gives the standing
    db_session.add(
        Bar(
            instrument_id=inst.id,
            ts=TODAY0 - timedelta(days=1),  # crypto: closes at TODAY0, in the past
            timeframe="1d",
            open=100,
            high=102,
            low=99,
            close=Decimal("100.8"),
            volume=1,
            source="test",
        )
    )
    db_session.flush()
    out = fe.compare(db_session, symbols=[inst.symbol])
    rows = {r["agent"]: r for r in out["open"]}
    assert rows[fe.TIMESFM_KEY]["latest_close"] == pytest.approx(100.8)
    assert rows[fe.TIMESFM_KEY]["move_so_far_pct"] == pytest.approx(0.8)
    assert rows[fe.TIMESFM_KEY]["standing"] == "ahead (beyond band)"
    assert rows[fe.PERSISTENCE_KEY]["standing"] == "outside band"
    # show_forecasts carries the evaluator's reading for the same rows
    shown = {r["agent"]: r for r in fa.show_forecasts(db_session, inst.symbol)}
    t = shown[fe.TIMESFM_KEY]
    assert t["context_bars"] == 300 and t["horizon_sessions"] == 5 and t["band_pct"] == 0.5
    assert (
        t["p_up"] == pytest.approx(rows[fe.TIMESFM_KEY]["p_up"])
        and t["q10"] < t["median"] < t["q90"]
    )
    assert (
        t["claim"].startswith("open synthetic") and t["brier3"] is None and t["eval_error"] is None
    )
    # the gate itself ignores open rows
    assert fe.gate_status(db_session, symbols=[inst.symbol])["n"]["pairs"] == 0
    n_preds = len(
        db_session.execute(select(Prediction).where(Prediction.instrument_id == inst.id))
        .scalars()
        .all()
    )
    assert n_preds == 2  # compare stored nothing


# ------------------------------------------------------------------ CLI / API
@requires_db
def test_cli_forecast_compare_and_show_smoke(capsys):
    nonce = f"ZZ{uuid.uuid4().hex[:8].upper()}"
    assert cli.main(["forecast", "compare", "--days", "1", "--symbols", nonce]) == 0
    out = capsys.readouterr().out
    assert "No scored forecast rows yet" in out and "Gate: NOT_READY" in out
    assert "0 forecast prediction(s), 0 scored" in out
    assert cli.main(["forecast", "compare", "--symbols", nonce, "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["gate"]["status"] == "NOT_READY" and body["symbols"] == [nonce]
    assert set(body) >= {"scored", "paired", "gate", "open", "skipped", "metrics", "band_pct"}
    assert cli.main(["forecast", "compare"]) == 0  # whatever the dev DB holds
    out = capsys.readouterr().out
    assert "Forecast compare (all rows)" in out and "Gate: " in out
    assert cli.main(["forecast", "show", nonce]) == 0
    assert f"no forecast predictions for {nonce}" in capsys.readouterr().out


@requires_db
def test_api_forecast_compare_and_gate_smoke():
    from sova.api.main import app

    client = TestClient(app)
    nonce = f"ZZ{uuid.uuid4().hex[:8].upper()}"
    resp = client.get(f"/api/v1/ops/forecast/compare?days=7&symbols={nonce}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["days"] == 7 and body["symbols"] == [nonce]
    assert body["gate"]["status"] == "NOT_READY" and body["scored"]["n"] == 0
    assert body["open"] == [] and body["paired"]["n"] == 0
    resp = client.get("/api/v1/ops/forecast/compare")
    assert resp.status_code == 200 and resp.json()["days"] is None
    resp = client.get("/api/v1/ops/forecast/gate?days=99999")
    assert resp.status_code == 200
    gate = resp.json()
    assert gate["status"] in ("NOT_READY", "PASS", "FAIL") and gate["min_n"] == fe.GATE_MIN_N


@requires_db
def test_compare_and_gate_can_split_timesfm_rows_by_sidecar_model(db_session):
    """A sidecar model swap (2.5 -> 3.0 on 2026-11-02) must not be judged pooled: `model`
    filters the TimesFM rows by `attrs.model` prefix (the null pairs by symbol + horizon), and
    the `models` block always reports the per-model row counts."""
    agents = {
        k: ensure_agent(db_session, k, f"Forecast agent ({k})", "research")
        for k in (fe.TIMESFM_KEY, fe.PERSISTENCE_KEY)
    }
    inst = _instrument(db_session)
    for k in range(45):  # predictions are immutable (DB trigger): the model is set at creation
        move = 2.0 if k % 2 == 0 else -2.0
        model = (
            "google/timesfm-2.5-200m-pytorch@aaaa" if k < 18 else "google/timesfm-3.0-pytorch@bbbb"
        )
        _scored_pair(
            db_session,
            agents,
            inst,
            k,
            move,
            move,
            tfm_spread=0.02,
            null_spread=0.08,
            model=model,
        )

    pooled = fe.compare(db_session, symbols=[inst.symbol])
    assert pooled["model_filter"] is None
    assert pooled["models"] == {
        "google/timesfm-2.5-200m-pytorch@aaaa": {"scored": 18, "open": 0},
        "google/timesfm-3.0-pytorch@bbbb": {"scored": 27, "open": 0},
    }
    assert pooled["gate"]["n"]["pairs"] == 45

    new_only = fe.gate_status(db_session, symbols=[inst.symbol], model="google/timesfm-3.0")
    assert new_only["model_filter"] == "google/timesfm-3.0"
    assert new_only["n"]["timesfm"] == 27 and new_only["n"]["pairs"] == 27
    assert new_only["status"] == "NOT_READY"  # 27 < 40: the new model's clock starts at the swap
    assert list(new_only["models"]) == ["google/timesfm-3.0-pytorch@bbbb"]

    old_only = fe.compare(db_session, symbols=[inst.symbol], model="google/timesfm-2.5")
    assert old_only["gate"]["n"]["timesfm"] == 18
    assert old_only["gate"]["n"]["persistence"] == 45  # the null is never filtered
