"""Offline study: does TimesFM give a useful 12/24-month RANGE on long index/blue-chip history?

Write-up: docs/research/timesfm-long-horizon-2026-11.md. Research only: it reads public price
history and calls the local forecast sidecar's HTTP endpoint directly. It registers nothing in
Sova's database, runs no worker job, calls no LLM and reads no secret.

How to run (from the repo root; the `ml` sidecar must be up: `make ml-health`):

    cd backend
    uv run --with xlrd python ../scripts/research/timesfm_long_horizon.py --workdir /tmp/tfm_long

    --workdir DIR    cache + outputs (default /tmp/tfm_long): data/*.csv (daily closes),
                     timesfm_cache.json (every sidecar answer), results.json, report.txt
    --refresh        re-download prices from Yahoo (yfinance) instead of using data/*.csv
    --no-timesfm     baselines only (use when the sidecar is down)
    --url URL        sidecar address (default http://127.0.0.1:8100, loopback)
    --cape-xls PATH  Shiller's ie_data.xls (http://www.econ.yale.edu/~shiller/data/ie_data.xls)
                     for the single-series CAPE extra; skipped when the file or `xlrd` is
                     missing (`--with xlrd` is an ephemeral uv extra, not a project dependency)

Runtime: ~1 min of baselines; the first TimesFM pass is ~3,000 one-series requests
(~15-25 min on the 4-thread CPU sidecar); re-runs read the cache.

Design in one paragraph (details in the write-up). Series are month-end ADJUSTED closes
(Yahoo "Adj Close": splits and dividends reinvested), so returns are total returns except for
the two price indices (^NSEI, ^GSPC). At each quarterly origin the model and every baseline
see only data up to that month-end and state deciles of the price 12 and 24 months later; the
realised month-end price grades them. One series per sidecar request, because a mixed-length
batch changes the answer slightly (padding). Overlapping windows are dependent, so every
difference carries a circular block bootstrap over calendar time (blocks >= the horizon) and a
count on non-overlapping December origins.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import warnings
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ------------------------------------------------------------------ configuration
# symbol -> (what the series is, group)
SERIES: dict[str, tuple[str, str]] = {
    "SPY": ("SPDR S&P 500 ETF, adjusted (total return)", "primary"),
    "VTI": ("Vanguard Total US Market ETF, adjusted", "primary"),
    "VOO": ("Vanguard S&P 500 ETF, adjusted (short: 2010-)", "primary"),
    "QQQ": ("Invesco Nasdaq-100 ETF, adjusted", "primary"),
    "IWM": ("iShares Russell 2000 ETF, adjusted", "primary"),
    "EFA": ("iShares MSCI EAFE ETF, adjusted", "primary"),
    "VEA": ("Vanguard Developed ex-US ETF, adjusted", "primary"),
    "GLD": ("SPDR Gold Shares (no dividends)", "primary"),
    "TLT": ("iShares 20+ Year Treasury ETF, adjusted", "primary"),
    "^NSEI": ("Nifty 50 PRICE index (no dividends), INR", "primary"),
    "MSFT": ("Microsoft, adjusted", "primary"),
    "JNJ": ("Johnson & Johnson, adjusted", "primary"),
    "PG": ("Procter & Gamble, adjusted", "primary"),
    # long-history proxies, reported separately and never pooled with the primary set
    "VFINX": ("Vanguard 500 Index mutual fund, adjusted: VOO's older share class", "extra"),
    "VTSMX": ("Vanguard Total Stock Market mutual fund, adjusted: VTI's older share class", "extra"),
    "^SP500TR": ("S&P 500 Total Return INDEX (no fees; not investable)", "extra"),
    "^GSPC": ("S&P 500 PRICE index (no dividends; S&P 90 before 1957)", "extra"),
}
PRIMARY = [s for s, (_, g) in SERIES.items() if g == "primary"]
EXTRA = [s for s, (_, g) in SERIES.items() if g == "extra"]
US_BROAD = ["SPY", "VTI", "VOO", "VFINX", "VTSMX", "^SP500TR"]  # one asset, six wrappers
NON_EQUITY = {"GLD", "TLT"}

HORIZONS = (12, 24)  # months
WEEKLY_STEPS = {12: 52, 24: 104}
MIN_HISTORY = 60  # monthly returns required before an origin (model and baselines alike)
PRIMARY_FIRST_ORIGIN = pd.Period("1998-03", "M")  # SPY's first eligible quarter; common start
ORIGIN_MONTHS = (3, 6, 9, 12)
DECILES = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
SIDE_CONTEXT = 1024  # the sidecar's TIMESFM_MAX_CONTEXT (tail-first truncation)
BOOT_REPS = 4000
BOOT_BLOCK_Q = {12: 8, 24: 12}  # block length in quarters: 24 and 36 months
SEED = 20261121
Z = {q: NormalDist().inv_cdf(q) for q in DECILES + [0.25, 0.75]}
METHODS = ["timesfm_m", "timesfm_w", "rw_drift", "rw_zero", "empirical"]
LABEL = {
    "timesfm_m": "TimesFM 3.0, monthly closes",
    "timesfm_w": "TimesFM 3.0, weekly closes",
    "rw_drift": "Random walk + historical drift (lognormal)",
    "rw_zero": "Zero-drift persistence (lognormal)",
    "empirical": "Empirical past h-month returns",
    "cape": "CAPE regression (S&P 500 only)",
}


# ------------------------------------------------------------------ data
def _fname(sym: str) -> str:
    return sym.replace("^", "_") + ".csv"


def load_daily(sym: str, workdir: Path, refresh: bool) -> pd.DataFrame:
    """Daily close + adjusted close, cached as CSV. Source: Yahoo via yfinance."""
    path = workdir / "data" / _fname(sym)
    if path.exists() and not refresh:
        df = pd.read_csv(path, parse_dates=["date"]).set_index("date")
        return df
    import yfinance as yf

    raw = yf.Ticker(sym).history(period="max", interval="1d", auto_adjust=False)
    if raw.empty:
        raise RuntimeError(f"no data for {sym}")
    idx = raw.index.tz_localize(None).normalize()
    df = pd.DataFrame({"close": raw["Close"].values, "adj_close": raw["Adj Close"].values}, index=idx)
    df.index.name = "date"
    df = df.dropna()
    df = df[df["adj_close"] > 0]
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path)
    return df


def monthly_adj(daily: pd.DataFrame) -> pd.Series:
    """Last adjusted close of each COMPLETE calendar month (the running month is dropped)."""
    m = daily["adj_close"].groupby(daily.index.to_period("M")).last()
    last_day = daily.index[-1]
    if last_day < (last_day + pd.offsets.BMonthEnd(0)).normalize():
        m = m.iloc[:-1]
    return m


def weekly_context(daily: pd.DataFrame, origin: pd.Period) -> np.ndarray:
    """Friday closes (adjusted) up to the origin month-end; the last point is the month-end
    close itself (a partial week), so nothing after the origin is visible."""
    cut = daily.loc[: origin.end_time.normalize(), "adj_close"]
    w = cut.resample("W-FRI").last().dropna()
    return w.values[-SIDE_CONTEXT:]


# ------------------------------------------------------------------ forecasts
def baseline_quantiles(lp: np.ndarray, i: int, h: int) -> dict[str, dict[float, float]]:
    """Log-return quantiles at horizon h from information up to position i (inclusive)."""
    r = np.diff(lp[: i + 1])
    mu, sd = float(r.mean()), float(r.std(ddof=1))
    past_h = lp[h : i + 1] - lp[: i + 1 - h]  # every completed h-month return, overlapping
    levels = DECILES + [0.25, 0.75]
    emp = np.quantile(past_h, levels)
    return {
        "rw_drift": {q: h * mu + math.sqrt(h) * sd * Z[q] for q in levels},
        "rw_zero": {q: math.sqrt(h) * sd * Z[q] for q in levels},
        "empirical": {q: float(v) for q, v in zip(levels, emp)},
    }


def add_quartiles(q: dict[float, float]) -> dict[float, float]:
    """TimesFM returns deciles only: 0.25/0.75 are the midpoints of the neighbouring deciles
    in log-return space (linear interpolation)."""
    q = dict(q)
    q[0.25] = 0.5 * (q[0.2] + q[0.3])
    q[0.75] = 0.5 * (q[0.7] + q[0.8])
    return q


class Sidecar:
    def __init__(self, url: str, cache_path: Path):
        import httpx

        self.url = url.rstrip("/")
        self.client = httpx.Client(timeout=300.0)
        self.cache_path = cache_path
        self.cache: dict[str, dict] = json.loads(cache_path.read_text()) if cache_path.exists() else {}
        self.calls = 0
        self.health = self.client.get(f"{self.url}/health").json()
        if self.health.get("status") != "ok":
            raise RuntimeError(f"sidecar not ready: {self.health}")

    def save(self) -> None:
        self.cache_path.write_text(json.dumps(self.cache))

    def forecast(self, key: str, values: np.ndarray, steps: tuple[int, ...]) -> dict:
        """Deciles of price/last at the requested steps; one series per request (see header)."""
        if key in self.cache:
            return self.cache[key]
        vals = [float(v) for v in values[-SIDE_CONTEXT:]]
        resp = self.client.post(
            f"{self.url}/forecast",
            json={"series": [{"id": key[:80], "values": vals}], "horizon": max(steps), "quantiles": DECILES},
        )
        resp.raise_for_status()
        s = resp.json()["series"][0]
        out = {
            "context_used": s["context_used"],
            "steps": {
                str(st): {str(q): s["quantiles"][str(q)][st - 1] / vals[-1] for q in DECILES} for st in steps
            },
        }
        self.cache[key] = out
        self.calls += 1
        if self.calls % 100 == 0:
            self.save()
            print(f"  sidecar calls: {self.calls}", file=sys.stderr, flush=True)
        return out


def tfm_logq(out: dict, step: int) -> dict[float, float]:
    ratios = out["steps"][str(step)]
    vals = sorted(max(float(ratios[str(q)]), 1e-6) for q in DECILES)  # monotone, positive
    return add_quartiles({q: math.log(v) for q, v in zip(DECILES, vals)})


# ------------------------------------------------------------------ scoring
def score(q: dict[float, float], y: float) -> dict[str, float]:
    pin = np.mean([(y - q[a]) * a if y >= q[a] else (q[a] - y) * (1 - a) for a in DECILES])
    return {
        "crps": 200.0 * pin,  # 2 x mean decile pinball, log points x100 (~CRPS in % log return)
        "in80": float(q[0.1] <= y <= q[0.9]),
        "in50": float(q[0.25] <= y <= q[0.75]),
        "below10": float(y < q[0.1]),
        "above90": float(y > q[0.9]),
        "width80": 100.0 * (math.exp(q[0.9]) - math.exp(q[0.1])),  # % of the starting price
        "width50": 100.0 * (math.exp(q[0.75]) - math.exp(q[0.25])),
        "abs_err": 100.0 * abs(math.exp(q[0.5]) - math.exp(y)),  # % of the starting price
        "med": 100.0 * (math.exp(q[0.5]) - 1.0),
        "call_up": float(q[0.5] > 0) if abs(q[0.5]) > 1e-12 else float("nan"),
        "hit": (float((q[0.5] > 0) == (y > 0)) if abs(q[0.5]) > 1e-12 else float("nan")),
    }


def build_rows(data: dict[str, pd.DataFrame], side: Sidecar | None) -> pd.DataFrame:
    rows = []
    for sym, daily in data.items():
        m = monthly_adj(daily)
        lp = np.log(m.values)
        periods = m.index
        group = SERIES[sym][1]
        for i in range(MIN_HISTORY, len(m)):
            origin = periods[i]
            if origin.month not in ORIGIN_MONTHS:
                continue
            if group == "primary" and origin < PRIMARY_FIRST_ORIGIN:
                continue
            if i + min(HORIZONS) >= len(m):
                continue
            tfm_m = tfm_w = None
            if side is not None:
                tfm_m = side.forecast(f"m|{sym}|{origin}", m.values[: i + 1], HORIZONS)
                tfm_w = side.forecast(
                    f"w|{sym}|{origin}", weekly_context(daily, origin), tuple(WEEKLY_STEPS.values())
                )
            for h in HORIZONS:
                if i + h >= len(m):
                    continue
                y = float(lp[i + h] - lp[i])
                qs = baseline_quantiles(lp, i, h)
                if tfm_m is not None:
                    qs["timesfm_m"] = tfm_logq(tfm_m, h)
                    qs["timesfm_w"] = tfm_logq(tfm_w, WEEKLY_STEPS[h])
                for method, q in qs.items():
                    rows.append(
                        {"sym": sym, "group": group, "origin": origin, "h": h, "method": method, "y": y,
                         "up": float(y > 0), "hist": i, **score(q, y)}
                    )
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ CAPE extra
def cape_rows(xls: Path, vfinx: pd.DataFrame) -> pd.DataFrame | None:
    """S&P 500 only. Expanding OLS of the forward h-month nominal total log return (Shiller's
    monthly-average price + dividends) on log CAPE, fitted on pairs whose outcome was fully
    realised by the origin; the predictor at an origin is the PREVIOUS month's CAPE. Graded on
    VFINX's realised month-end total return, next to the three baselines on the same origins."""
    try:
        import xlrd
    except ImportError:
        return None
    if not xls.exists():
        return None
    sh = xlrd.open_workbook(str(xls)).sheet_by_name("Data")
    recs = []
    for r in range(8, sh.nrows):
        v = sh.row_values(r)
        if not isinstance(v[0], float) or not isinstance(v[1], float):
            continue
        year = int(v[0])
        month = int(round((v[0] - year) * 100))
        recs.append((pd.Period(f"{year}-{month:02d}", "M"), v[1], v[2] if isinstance(v[2], float) else np.nan,
                     v[12] if isinstance(v[12], float) else np.nan))
    sd = pd.DataFrame(recs, columns=["p", "P", "D", "cape"]).set_index("p")
    sd["D"] = sd["D"].ffill()
    tr = np.log(((sd["P"] + sd["D"] / 12.0) / sd["P"].shift(1)).fillna(1.0)).cumsum()
    lcape = np.log(sd["cape"])
    m = monthly_adj(vfinx)
    lp = np.log(m.values)
    pos = {p: k for k, p in enumerate(m.index)}
    rows = []
    for i in range(MIN_HISTORY, len(m)):
        origin = m.index[i]
        if origin.month not in ORIGIN_MONTHS or origin - 1 not in lcape.index or np.isnan(lcape.get(origin - 1, np.nan)):
            continue
        for h in HORIZONS:
            if i + h >= len(m):
                continue
            # training pairs: predictor month t-1, outcome t -> t+h, with t+h <= origin
            x = lcape.shift(1)
            fwd = tr.shift(-h) - tr
            train = pd.DataFrame({"x": x, "y": fwd}).loc[: origin - h].dropna()
            if len(train) < 240:
                continue
            b, a = np.polyfit(train["x"].values, train["y"].values, 1)
            resid = train["y"].values - (a + b * train["x"].values)
            s = float(resid.std(ddof=2))
            centre = a + b * float(lcape[origin - 1])
            q = {lv: centre + s * Z[lv] for lv in DECILES + [0.25, 0.75]}
            y = float(lp[i + h] - lp[i])
            rows.append({"sym": "VFINX", "group": "cape", "origin": origin, "h": h, "method": "cape", "y": y,
                         "up": float(y > 0), "hist": len(train), "slope": b, **score(q, y)})
            for method, bq in baseline_quantiles(lp, pos[origin], h).items():
                rows.append({"sym": "VFINX", "group": "cape", "origin": origin, "h": h, "method": method,
                             "y": y, "up": float(y > 0), "hist": i, **score(bq, y)})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ aggregation
def eff_windows(df: pd.DataFrame, h: int) -> int:
    """Non-overlapping h-month windows that fit in the calendar span of the origins. Series in
    a pool share the calendar, so the pool's count is the span's, not the sum over series."""
    o = df["origin"]
    if o.empty:
        return 0
    span = (o.max() - o.min()).n
    return span // h + 1


def summarise(df: pd.DataFrame) -> dict[str, float]:
    return {
        "n": len(df),
        "in80": 100 * df["in80"].mean(),
        "in50": 100 * df["in50"].mean(),
        "below10": 100 * df["below10"].mean(),
        "above90": 100 * df["above90"].mean(),
        "width80": df["width80"].median(),
        "width50": df["width50"].median(),
        "crps": df["crps"].mean(),
        "mdae": df["abs_err"].median(),
        "med": df["med"].median(),
        "hit": 100 * df["hit"].mean(),
        "call_up": 100 * df["call_up"].mean(),
        "base_up": 100 * df["up"].mean(),
    }


def boot_diff(df: pd.DataFrame, a: str, b: str, h: int, metric: str = "crps") -> dict[str, float]:
    """Mean(metric_a - metric_b) over matched (series, origin) rows, with a circular block
    bootstrap over calendar quarters (all series at a date move together, so dates - not
    rows - are resampled; block = BOOT_BLOCK_Q[h] quarters >= the horizon)."""
    wa = df[df["method"] == a].set_index(["sym", "origin"])[metric]
    wb = df[df["method"] == b].set_index(["sym", "origin"])[metric]
    d = (wa - wb).dropna().reset_index()
    if d.empty:
        return {"diff": float("nan"), "lo": float("nan"), "hi": float("nan"), "p_gt0": float("nan"), "n": 0}
    first, last = d["origin"].min(), d["origin"].max()
    nq = (last - first).n // 3 + 1
    qi = d["origin"].map(lambda p: (p - first).n // 3).values
    sums = np.bincount(qi, weights=d[metric].values, minlength=nq)
    cnts = np.bincount(qi, minlength=nq).astype(float)
    rng = np.random.default_rng(SEED)
    block = min(BOOT_BLOCK_Q[h], nq)
    nblocks = math.ceil(nq / block)
    starts = rng.integers(0, nq, size=(BOOT_REPS, nblocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % nq
    idx = idx.reshape(BOOT_REPS, -1)[:, :nq]
    stat = sums[idx].sum(axis=1) / np.maximum(cnts[idx].sum(axis=1), 1.0)
    return {"diff": float(d[metric].mean()), "lo": float(np.quantile(stat, 0.05)),
            "hi": float(np.quantile(stat, 0.95)), "p_gt0": float((stat > 0).mean()), "n": len(d)}


def nonoverlap_wl(df: pd.DataFrame, a: str, b: str, h: int) -> tuple[int, int]:
    """Non-overlapping origins only (December; every second December for 24 months): on how
    many dates did `a` have the lower pooled CRPS than `b`? Returns (a wins, a losses)."""
    d = df[(df["origin"].map(lambda p: p.month) == 12)]
    if h == 24:
        d = d[d["origin"].map(lambda p: p.year % 2 == 0)]
    pa = d[d["method"] == a].groupby("origin")["crps"].mean()
    pb = d[d["method"] == b].groupby("origin")["crps"].mean()
    j = pd.concat([pa, pb], axis=1, keys=["a", "b"]).dropna()
    return int((j["a"] < j["b"]).sum()), int((j["a"] > j["b"]).sum())


# ------------------------------------------------------------------ report
def fmt_summary(title: str, df: pd.DataFrame, methods: list[str], out: list[str]) -> dict:
    res = {}
    out.append(f"\n### {title}\n")
    out.append("| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | "
               "median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for h in HORIZONS:
        dh = df[df["h"] == h]
        for mth in methods:
            dm = dh[dh["method"] == mth]
            if dm.empty:
                continue
            s = summarise(dm)
            s["eff"] = eff_windows(dm, h)
            res[f"{h}|{mth}"] = s
            hit = "n/a" if math.isnan(s["hit"]) else f"{s['hit']:.0f}"
            cu = "n/a" if math.isnan(s["call_up"]) else f"{s['call_up']:.0f}"
            out.append(
                f"| {h}m | {LABEL[mth]} | {s['n']} | {s['eff']} | {s['in80']:.0f} | {s['in50']:.0f} | "
                f"{s['below10']:.0f} / {s['above90']:.0f} | {s['width80']:.0f} | {s['crps']:.2f} | "
                f"{s['mdae']:.1f} | {s['med']:+.1f} | {hit} | {cu} | {s['base_up']:.0f} |"
            )
    return res


def fmt_diffs(title: str, df: pd.DataFrame, pairs: list[tuple[str, str]], out: list[str]) -> dict:
    res = {}
    out.append(f"\n### {title}\n")
    out.append("| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | "
               "non-overlapping origins: A won / lost | eff. windows |")
    out.append("|---|---|---|---|---|---|")
    for h in HORIZONS:
        dh = df[df["h"] == h]
        for a, b in pairs:
            if not ((dh["method"] == a).any() and (dh["method"] == b).any()):
                continue
            bd = boot_diff(dh, a, b, h)
            w, l = nonoverlap_wl(dh, a, b, h)
            res[f"{h}|{a}|{b}"] = {**bd, "won": w, "lost": l}
            out.append(f"| {h}m | {LABEL[a]} − {LABEL[b]} | {bd['diff']:+.2f} | [{bd['lo']:+.2f}, {bd['hi']:+.2f}] | "
                       f"{w} / {l} | {eff_windows(dh[dh['method'] == a], h)} |")
    return res


def today_ranges(data: dict[str, pd.DataFrame], side: Sidecar | None, out: list[str]) -> dict:
    """10/25/50/75/90 % total-return ranges from the latest close for VTI and VOO."""
    res = {}
    out.append("\n### Ranges from the latest close (total return: dividends reinvested)\n")
    out.append("| fund | latest close | h | method (history used) | 10 % | 25 % | 50 % | 75 % | 90 % | 10-90 as % | 10-90 as price |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for sym, proxy in (("VTI", "VTSMX"), ("VOO", "VFINX")):
        daily = data[sym]
        last_close, last_date = float(daily["close"].iloc[-1]), daily.index[-1].date()
        cands: dict[str, dict[int, dict[float, float]]] = {}
        for src in (sym, proxy):
            m = monthly_adj(data[src])
            lp = np.log(m.values)
            i = len(lp) - 1
            tag = f"{src} {m.index[0]}..{m.index[-1]}"
            for h in HORIZONS:
                bq = baseline_quantiles(lp, i, h)
                cands.setdefault(f"RW + drift ({tag})", {})[h] = bq["rw_drift"]
                cands.setdefault(f"Zero drift ({tag})", {})[h] = bq["rw_zero"]
                cands.setdefault(f"Empirical ({tag})", {})[h] = bq["empirical"]
        if side is not None:
            m = monthly_adj(daily)
            vals = np.append(m.values, float(daily["adj_close"].iloc[-1]))
            o = side.forecast(f"today|m|{sym}|{last_date}", vals, HORIZONS)
            for h in HORIZONS:
                cands.setdefault(f"TimesFM monthly ({sym}, {o['context_used']} pts)", {})[h] = tfm_logq(o, h)
        for name, byh in cands.items():
            for h in HORIZONS:
                q = byh[h]
                pct = {a: 100 * (math.exp(q[a]) - 1) for a in (0.1, 0.25, 0.5, 0.75, 0.9)}
                res[f"{sym}|{h}|{name}"] = {"last_close": last_close, "last_date": str(last_date), "pct": pct,
                                           "price": {a: last_close * math.exp(q[a]) for a in pct}}
                out.append(
                    f"| {sym} | {last_close:.2f} ({last_date}) | {h}m | {name} | "
                    + " | ".join(f"{pct[a]:+.0f}%" for a in (0.1, 0.25, 0.5, 0.75, 0.9))
                    + f" | {pct[0.1]:+.0f}% .. {pct[0.9]:+.0f}% | "
                    f"{last_close * math.exp(q[0.1]):.0f} .. {last_close * math.exp(q[0.9]):.0f} |"
                )
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workdir", default="/tmp/tfm_long")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--no-timesfm", action="store_true")
    ap.add_argument("--url", default="http://127.0.0.1:8100")
    ap.add_argument("--cape-xls", default=None)
    args = ap.parse_args()
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    cape_xls = Path(args.cape_xls) if args.cape_xls else workdir / "dl" / "ie_data.xls"

    data = {sym: load_daily(sym, workdir, args.refresh) for sym in SERIES}
    out: list[str] = []
    out.append("### Data\n")
    out.append("| series | what it is | daily history | month-ends | first origin | last 12m / 24m origin | origins 12m / 24m |")
    out.append("|---|---|---|---|---|---|---|")

    side = None
    if not args.no_timesfm:
        side = Sidecar(args.url, workdir / "timesfm_cache.json")
        print(f"sidecar: {side.health.get('model')} max_context={side.health.get('max_context')} "
              f"max_horizon={side.health.get('max_horizon')} quantiles={side.health.get('quantiles')}", file=sys.stderr)
    t0 = time.time()
    rows = build_rows(data, side)
    if side is not None:
        side.save()
        print(f"sidecar calls this run: {side.calls} in {time.time() - t0:.0f}s", file=sys.stderr)
    rows.to_pickle(workdir / "rows.pkl")

    for sym, daily in data.items():
        m = monthly_adj(daily)
        d = rows[(rows["sym"] == sym) & (rows["method"] == "rw_drift")]
        d12, d24 = d[d["h"] == 12], d[d["h"] == 24]
        out.append(f"| {sym} | {SERIES[sym][0]} | {daily.index[0].date()}..{daily.index[-1].date()} | {len(m)} | "
                   f"{d12['origin'].min()} | {d12['origin'].max()} / {d24['origin'].max()} | {len(d12)} / {len(d24)} |")

    methods = [m for m in METHODS if (rows["method"] == m).any()]
    tfm = [m for m in methods if m.startswith("timesfm")]
    base = ["rw_drift", "rw_zero", "empirical"]
    pairs = [(t, b) for t in tfm for b in base] + [("rw_drift", "rw_zero"), ("rw_drift", "empirical")]
    if len(tfm) == 2:
        pairs.append(("timesfm_w", "timesfm_m"))
    results: dict = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "sidecar": side.health if side else None}

    prim = rows[rows["group"] == "primary"]
    results["pooled_primary"] = fmt_summary("Pooled, primary set (13 series, origins 1998-03 onward)", prim, methods, out)
    results["pooled_primary_diff"] = fmt_diffs("Pooled differences, primary set", prim, pairs, out)

    usb = rows[rows["sym"].isin(US_BROAD)]
    results["us_broad"] = fmt_summary("US broad-market wrappers only (SPY, VTI, VOO, VFINX, VTSMX, ^SP500TR; one asset)", usb, methods, out)
    results["us_broad_diff"] = fmt_diffs("Differences, US broad-market wrappers", usb, pairs, out)

    out.append("\n### Per series (CRPS, lower is better; coverage of the 10-90 % band; median band width in points)\n")
    out.append("| series | h | n | eff. windows | base up % | " + " | ".join(f"CRPS {m}" for m in methods) + " | "
               + " | ".join(f"in80 {m}" for m in methods) + " | " + " | ".join(f"w80 {m}" for m in methods)
               + " | MdAE timesfm_m / rw_drift / rw_zero | hit timesfm_m / rw_drift |")
    out.append("|" + "---|" * (7 + 3 * len(methods)))
    results["per_series"] = {}
    for sym in SERIES:
        for h in HORIZONS:
            d = rows[(rows["sym"] == sym) & (rows["h"] == h)]
            if d.empty:
                continue
            ss = {m: summarise(d[d["method"] == m]) for m in methods}
            results["per_series"][f"{sym}|{h}"] = ss
            first = ss[methods[0]]
            md = " / ".join(f"{ss[m]['mdae']:.1f}" for m in ("timesfm_m", "rw_drift", "rw_zero") if m in ss)
            ht = " / ".join(f"{ss[m]['hit']:.0f}" for m in ("timesfm_m", "rw_drift") if m in ss)
            out.append(f"| {sym} | {h}m | {first['n']} | {eff_windows(d, h)} | {first['base_up']:.0f} | "
                       + " | ".join(f"{ss[m]['crps']:.2f}" for m in methods) + " | "
                       + " | ".join(f"{ss[m]['in80']:.0f}" for m in methods) + " | "
                       + " | ".join(f"{ss[m]['width80']:.0f}" for m in methods) + f" | {md} | {ht} |")

    # ---- splits
    cut = pd.Period("2009-01", "M")
    for name, d in (("origins up to 2008-12", prim[prim["origin"] < cut]), ("origins from 2009-01", prim[prim["origin"] >= cut])):
        results[f"split|{name}"] = fmt_summary(f"Primary set, {name}", d, methods, out)
        results[f"split_diff|{name}"] = fmt_diffs(f"Differences, primary set, {name}", d, pairs[: 3 * len(tfm)] if tfm else pairs, out)
    ext = rows[rows["group"] == "extra"]
    for name, d in (("origins up to 2008-12", ext[ext["origin"] < cut]), ("origins from 2009-01", ext[ext["origin"] >= cut])):
        results[f"split_extra|{name}"] = fmt_summary(f"Long-history extras (VFINX, VTSMX, ^SP500TR, ^GSPC), {name}", d, methods, out)
    g = rows[rows["sym"] == "^GSPC"]
    results["gspc"] = fmt_summary("^GSPC price index alone, all origins (1933-)", g, methods, out)
    results["gspc_diff"] = fmt_diffs("Differences, ^GSPC price index alone", g, pairs, out)

    episodes = {"2000-02 (target date 2001-01..2002-12)": ("2001-01", "2002-12"),
                "2008 (target date 2008-09..2009-06)": ("2008-09", "2009-06"),
                "2022 (target date 2022-03..2022-12)": ("2022-03", "2022-12")}
    eq = rows[~rows["sym"].isin(NON_EQUITY)]
    for name, (a, b) in episodes.items():
        tgt = eq["origin"] + eq["h"].values
        d = eq[(tgt >= pd.Period(a, "M")) & (tgt <= pd.Period(b, "M"))]
        results[f"episode|{name}"] = fmt_summary(
            f"Drawdown {name}; equity series incl. extras ({', '.join(sorted(d['sym'].unique()))})", d, methods, out)

    # ---- CAPE extra
    cr = cape_rows(cape_xls, data["VFINX"])
    if cr is not None and not cr.empty:
        cm = ["cape", "rw_drift", "rw_zero", "empirical"]
        results["cape"] = fmt_summary("Single-series extra: CAPE regression vs baselines on VFINX (S&P 500 only)", cr, cm, out)
        results["cape_diff"] = fmt_diffs("Differences, CAPE extra", cr, [("cape", "rw_drift"), ("cape", "rw_zero"), ("cape", "empirical")], out)
        sl = cr[cr["method"] == "cape"].groupby("h")["slope"].agg(["min", "max"])
        out.append("\nCAPE slope (log forward return on log CAPE) across origins: "
                   + "; ".join(f"{h}m {sl.loc[h, 'min']:+.2f}..{sl.loc[h, 'max']:+.2f}" for h in sl.index))
        cr.to_pickle(workdir / "cape_rows.pkl")
    else:
        out.append("\nCAPE extra skipped (no xlrd or no ie_data.xls).")

    results["today"] = today_ranges(data, side, out)
    if side is not None:
        side.save()

    (workdir / "results.json").write_text(json.dumps(results, indent=1, default=str))
    (workdir / "report.txt").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
