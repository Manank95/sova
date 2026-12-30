"""Deterministic features from stored 1d bars, shared by the research packs.

Pure functions, no DB and no model: `bar_stats` (last close, change, ADV ratio, ATR %, SMA
distances, 20-day breakout, trailing high), `scan_flags` (why the tape flags a symbol),
`forward_move_rates` / `universe_base_rate` (how often a random name moved X % within N sessions
- the base rate every pick has to beat). Shared since 2026-11-08: the macro-event SOP needs the
same features as a strategy, and an SOP must not import a strategy. Callers pass their own
config; `FEATURE_DEFAULTS` are the values used when they do not.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

FEATURE_DEFAULTS: dict[str, Any] = {
    "adv_days": 20,
    "atr_days": 14,
    "range_days": 20,
    "high_52w_pct": 3.0,  # within this % of the trailing high
    "mover_pct": 3.0,  # previous-session |close-to-close| that flags a symbol
    "volume_spike_x": 2.0,  # last volume vs the 20-day ADV
}
MIN_BARS_52W = 200  # fewer stored bars than this and the trailing high is an "N-day high"


@dataclass
class BarStats:
    n: int
    last_date: str
    last_close: float
    prev_close: float
    change_pct: float
    volume: float | None = None
    adv: float | None = None
    volume_ratio: float | None = None
    atr_pct: float | None = None
    sma20_dist_pct: float | None = None
    sma50_dist_pct: float | None = None
    range_high: float | None = None
    range_low: float | None = None
    breakout: str | None = None  # 'above' | 'below' | None
    high_52w: float | None = None  # the trailing high (252 bars, or all bars when fewer)
    dist_52w_pct: float | None = None
    high_label: str = "52-week high"  # "N-day high" when fewer than 200 bars are known

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def pct_change(a: float, b: float) -> float:
    return (a / b - 1) * 100 if b else 0.0


def bar_stats(bars: list[Any], cfg: dict[str, Any] | None = None) -> BarStats | None:
    """Deterministic features from 1d bars (Bar rows or BarData, oldest first)."""
    cfg = {**FEATURE_DEFAULTS, **(cfg or {})}
    if len(bars) < 2:
        return None
    closes = [float(b.close) for b in bars]
    highs = [float(b.high) for b in bars]
    lows = [float(b.low) for b in bars]
    vols = [float(b.volume) if b.volume is not None else None for b in bars]
    last, prev = closes[-1], closes[-2]
    st = BarStats(
        n=len(bars),
        last_date=bars[-1].ts.date().isoformat(),
        last_close=round(last, 4),
        prev_close=round(prev, 4),
        change_pct=round(pct_change(last, prev), 3),
        volume=vols[-1],
    )
    adv_days = int(cfg["adv_days"])
    window = [v for v in vols[-adv_days - 1 : -1] if v is not None]
    st.adv = round(mean(window), 2) if window else None
    if st.adv and vols[-1] is not None:
        st.volume_ratio = round(vols[-1] / st.adv, 3)
    atr_days = int(cfg["atr_days"])
    trs = []
    for i in range(max(1, len(bars) - atr_days), len(bars)):
        trs.append(
            max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        )
    if trs and last:
        st.atr_pct = round(mean(trs) / last * 100, 3)
    if len(closes) >= 20:
        st.sma20_dist_pct = round(pct_change(last, mean(closes[-20:])), 3)
    if len(closes) >= 50:
        st.sma50_dist_pct = round(pct_change(last, mean(closes[-50:])), 3)
    range_days = int(cfg["range_days"])
    if len(bars) > range_days:
        st.range_high = round(max(highs[-range_days - 1 : -1]), 4)
        st.range_low = round(min(lows[-range_days - 1 : -1]), 4)
        if last > st.range_high:
            st.breakout = "above"
        elif last < st.range_low:
            st.breakout = "below"
    # "52-week high" only when about a year of bars is known (>= 200); a shorter history
    # is labelled for what it is so the model never reads a 60-day high as a yearly one
    window = highs[-252:]
    st.high_52w = round(max(window), 4)
    st.dist_52w_pct = round(pct_change(last, st.high_52w), 3)
    if len(bars) < MIN_BARS_52W:
        st.high_label = f"{len(window)}-day high"
    return st


def scan_flags(st: BarStats | None, cfg: dict[str, Any] | None = None) -> list[str]:
    """Why the bar scan flags a symbol (empty = not flagged)."""
    cfg = {**FEATURE_DEFAULTS, **(cfg or {})}
    if st is None:
        return []
    flags: list[str] = []
    if abs(st.change_pct) >= float(cfg["mover_pct"]):
        flags.append(f"previous-session move {st.change_pct:+.1f}%")
    if st.volume_ratio is not None and st.volume_ratio >= float(cfg["volume_spike_x"]):
        flags.append(f"volume {st.volume_ratio:.1f}x the {int(cfg['adv_days'])}-day ADV")
    if st.breakout == "above":
        flags.append(f"closed above the prior {int(cfg['range_days'])}-day range")
    elif st.breakout == "below":
        flags.append(f"closed below the prior {int(cfg['range_days'])}-day range")
    if st.dist_52w_pct is not None and st.dist_52w_pct >= -float(cfg["high_52w_pct"]):
        flags.append(f"within {abs(st.dist_52w_pct):.1f}% of the {st.high_label}")
    return flags


def forward_move_rates(
    closes: list[float], sessions: int, move_pct: float, max_hold: int
) -> tuple[int, int, int]:
    """(start days, up hits, down hits): over the last `sessions` start days, how often
    some close within the next `max_hold` sessions was >= move_pct above (up) or
    <= -move_pct below (down) the start close. Late starts have a truncated horizon."""
    n = len(closes)
    pairs = up = down = 0
    for t in range(max(0, n - 1 - sessions), n - 1):
        c0 = closes[t]
        fwd = closes[t + 1 : t + 1 + max_hold]
        if not fwd or not c0:
            continue
        pairs += 1
        best = max(pct_change(x, c0) for x in fwd)
        worst = min(pct_change(x, c0) for x in fwd)
        up += 1 if best >= move_pct else 0
        down += 1 if worst <= -move_pct else 0
    return pairs, up, down


def universe_base_rate(
    closes_by_symbol: dict[str, list[float]], sessions: int, move_pct: float, max_hold: int
) -> dict[str, Any]:
    pairs = up = down = 0
    symbols = 0
    for closes in closes_by_symbol.values():
        p, u, d = forward_move_rates(closes, sessions, move_pct, max_hold)
        if p:
            symbols += 1
        pairs += p
        up += u
        down += d
    return {
        "symbols": symbols,
        "start_days": pairs,
        "sessions": sessions,
        "move_pct": move_pct,
        "max_hold_sessions": max_hold,
        "up_rate": round(up / pairs, 4) if pairs else None,
        "down_rate": round(down / pairs, 4) if pairs else None,
        "either_rate": round((up + down) / pairs, 4) if pairs else None,
    }
