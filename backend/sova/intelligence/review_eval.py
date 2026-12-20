"""Evaluation before activation: a parameter proposal measured by the backtest harness
(P5 M5; design §6 "promotion requires the evidence to beat the incumbent on the same
window").

For one proposed change the 1d harness (`execution.backtest.run_backtest`) runs the
strategy twice per window, with the value in force and with the proposed one, on:

- `full`: the last `days` calendar days to the latest completed session;
- `earlier` and `later`: the first and the second half of it, each started flat. This is a
  split of one window, NOT a walk-forward (nothing is fitted on one part and tested on the
  next): a change that helps on the earlier half and hurts on the later one is the shape of
  a value fitted to the past.

Comparison per window (`compare`): a run with no trades, or one the harness marks other
than `succeeded` (too few sessions, missing bars), is compared with nothing: the verdict
says the proposed value stops trading, or that the value in force does not trade, and such
a proposal is never labelled evidence. Otherwise the Sharpe difference is weighed against
one standard error of an annualised Sharpe over that many sessions, about sqrt(252 / N)
(Lo 2002, for small Sharpe ratios): smaller is "within noise". Over a year that margin is
about 1.0, so most single-window differences are noise; the verdict says so.

Every run happens inside a SAVEPOINT that is rolled back, so the evaluation writes
nothing that stays: no `backtests` row (which `sova paper promote` would then judge), no
audit row, no throwaway portfolio, and no instrument the harness would create for a gap.
Rolled-back rows still use sequence numbers, so ids in `backtests` / `audit_log` skip; that
is harmless. Bars come from the database only (`chain=None`): no vendor call, no quota.

What it cannot do, said in the method text: a 1d replay with next-open fills and no live
risk engine; one window and one regime; today's universe replayed into the past
(survivorship: names that left it are absent); a strategy whose decision is a model call is
not replayed at all (`review_policy.StrategyParams.no_backtest`). It informs the owner; it
is not a promotion gate.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sova.intelligence import review_policy

log = logging.getLogger(__name__)

FIGURES = ("total_return_pct", "sharpe", "max_drawdown_pct", "trades", "sessions")
DEFAULT_DAYS = 365
MAX_SECONDS = 600.0  # one proposal's six runs; past this the rest is reported as not run
LABELS = {"full": "whole window", "earlier": "earlier half", "later": "later half"}


def _figures(metrics: dict[str, Any], status: str) -> dict[str, Any]:
    out: dict[str, Any] = {k: metrics.get(k) for k in FIGURES}
    out["sharpe_vs_buy_hold"] = metrics.get("sharpe_vs_buy_hold")
    out["status"] = status
    out["gate_reasons"] = list(metrics.get("gate_reasons") or [])
    return out


def windows(end: date, days: int) -> list[tuple[str, date, date]]:
    start = end - timedelta(days=int(days))
    mid = start + (end - start) / 2
    return [
        ("full", start, end),
        ("earlier", start, mid),
        ("later", mid + timedelta(days=1), end),
    ]


def _one(session, strategy_key: str, start: date, end: date, overrides: dict, run_fn) -> dict:
    """One rolled-back harness run; its figures, or {"error": ...}."""
    savepoint = session.begin_nested()
    try:
        result = run_fn(
            session,
            strategy_key,
            start,
            end,
            chain=None,
            persist=False,
            config_overrides=overrides,
        )
        return _figures(result.metrics, result.status)
    except Exception as exc:  # noqa: BLE001 - one failed window is reported, not raised
        log.info("review evaluation %s %s..%s failed: %s", strategy_key, start, end, exc)
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
    finally:
        savepoint.rollback()


def sharpe_margin(sessions: int | None) -> float | None:
    """One standard error of an annualised Sharpe estimated over `sessions` daily returns,
    about sqrt(252 / sessions) for small Sharpe ratios (Lo 2002)."""
    if not sessions or sessions < 2:
        return None
    return round(math.sqrt(252 / sessions), 3)


def compare(current: dict | None, proposed: dict | None) -> str:
    """One window: error | stops | idle | idle_both | degraded | better | worse | noise."""
    if not current or not proposed or "error" in current or "error" in proposed:
        return "error"
    ct, pt = int(current.get("trades") or 0), int(proposed.get("trades") or 0)
    if ct == 0 and pt == 0:
        return "idle_both"
    if pt == 0:
        return "stops"
    if ct == 0:
        return "idle"
    if current.get("status") != "succeeded" or proposed.get("status") != "succeeded":
        return "degraded"
    a, b = current.get("sharpe"), proposed.get("sharpe")
    margin = sharpe_margin(current.get("sessions"))
    if a is None or b is None or margin is None:
        return "error"
    diff = float(b) - float(a)
    if abs(diff) <= margin:
        return "noise"
    return "better" if diff > 0 else "worse"


def _where(windows: list[dict], kinds: tuple[str, ...]) -> str:
    return ", ".join(
        LABELS.get(w["label"], w["label"]) for w in windows if w["comparison"] in kinds
    )


def verdict(result: dict[str, Any]) -> str:
    ws = result["windows"]
    for w in ws:
        w.setdefault("comparison", compare(w.get("current"), w.get("proposed")))
        w.setdefault("sharpe_margin", sharpe_margin((w.get("current") or {}).get("sessions")))
    by = {w["label"]: w["comparison"] for w in ws}
    kinds = set(by.values())
    if "error" in kinds:
        return "incomplete: a window did not run; no comparison is claimed"
    if kinds == {"idle_both"}:
        return "no trades in any window: the harness says nothing about this change"
    if "stops" in kinds:
        return f"the proposed value stops trading ({_where(ws, ('stops',))}): not evidence"
    if "idle" in kinds:
        return (
            f"the value in force does not trade in the {_where(ws, ('idle', 'idle_both'))}: "
            "no comparison"
        )
    if "degraded" in kinds or "idle_both" in kinds:
        reasons = sorted(
            {
                r
                for w in ws
                if w["comparison"] in ("degraded", "idle_both")
                for side in ("current", "proposed")
                for r in (w.get(side) or {}).get("gate_reasons") or []
            }
        )
        return (
            f"no comparison for the {_where(ws, ('degraded', 'idle_both'))} "
            f"({'; '.join(reasons) or 'not a succeeded run'}): not evidence"
        )
    margin = next((w["sharpe_margin"] for w in ws if w["label"] == "full"), None)
    m = f" (one standard error is about {margin:.2f} Sharpe over that window)" if margin else ""
    full, early, late = by.get("full"), by.get("earlier"), by.get("later")
    if full == early == late == "better":
        return "better on the whole window and on both halves, each beyond the noise margin" + m
    if early == "better" and late == "worse":
        return "better on the earlier half, worse on the later half: looks fitted to the past" + m
    if full == "worse":
        return "worse than the value in force on the whole window" + m
    if full == "better":
        return "better on the whole window, but the halves do not both agree: weak evidence" + m
    return "within noise: the backtest cannot tell the two values apart" + m


def is_evidence(text: str) -> bool:
    return text.startswith("better on the whole window and on both halves")


def evaluate_param(
    session,
    strategy_key: str,
    key: str,
    current: Any,
    proposed: Any,
    *,
    end: date | None = None,
    days: int = DEFAULT_DAYS,
    run_fn=None,
    max_seconds: float = MAX_SECONDS,
    clock=time.monotonic,
) -> dict[str, Any]:
    """{evaluated, reason, windows: [{label, start, end, current, proposed}], verdict,
    method}. `evaluated` is False, with the reason, for a strategy the harness cannot
    replay, and when nothing could be run."""
    spec = review_policy.PARAMS.get(strategy_key)
    if spec is None or not spec.backtest:
        return {
            "evaluated": False,
            "reason": (spec.no_backtest if spec else "no backtest support")
            or "no backtest support",
            "windows": [],
            "verdict": "not measured",
            "evidence": False,
        }
    if run_fn is None:
        from sova.execution.backtest import run_backtest as run_fn
    end = end or (datetime.now(UTC) - timedelta(days=1)).date()
    started = clock()
    out_windows = []
    for label, a, b in windows(end, days):
        row: dict[str, Any] = {"label": label, "start": a.isoformat(), "end": b.isoformat()}
        for side, value in (("current", current), ("proposed", proposed)):
            if clock() - started > max_seconds:
                row[side] = {"error": f"not run: the evaluation passed {int(max_seconds)} s"}
                continue
            row[side] = _one(session, strategy_key, a, b, {key: value}, run_fn)
        out_windows.append(row)
    result: dict[str, Any] = {
        "evaluated": True,
        "reason": "",
        "windows": out_windows,
        "method": (
            f"1d harness, next-open fills, 5 bps slippage, no risk engine, bars from the "
            f"database, today's universe replayed into the past (survivorship: names that "
            f"left it are absent); {days} days to {end.isoformat()} and its earlier and later "
            "halves, each started flat (a split, not a walk-forward); a Sharpe difference "
            "within one standard error, about sqrt(252 / sessions), is called noise"
        ),
    }
    result["verdict"] = verdict(result)
    result["evidence"] = is_evidence(result["verdict"])
    if result["verdict"].startswith("incomplete") and all(
        "error" in (w.get(s) or {}) for w in out_windows for s in ("current", "proposed")
    ):
        result["evaluated"] = False
        result["reason"] = "no backtest window could be run (see the windows' errors)"
    return result
