# Can TimesFM give a useful 1–2 year range for VTI/VOO-type funds? (2026-11-21)

Offline research study. Nothing here trades, registers a prediction or changes Sova's code.

> **Removed 2026-12-05:** the forecast sidecar and `scripts/research/timesfm_long_horizon.py`
> are no longer in the repository; both are in git history at commit an earlier commit
> (docs/operations.md "Forecast sidecar (removed 2026-12-05)"). The results below stand.

Reproduce with `scripts/research/timesfm_long_horizon.py` (header says how). All numbers below
are from one run on 2026-11-21 against the running sidecar
(`google/timesfm-3.0-pytorch@43046b85ec22`, CPU, context cap 1,024, max horizon 128, deciles
0.1–0.9 only); the script's full output is the appendix.

## Answer

- **TimesFM adds nothing over "historical drift plus volatility" at 12 and 24 months, and for
  US broad-market funds it is measurably worse.** Its 10–90 % band is about 40 % narrower than
  the drift band and holds the outcome only 51–65 % of the time instead of 80 %.
- **The honest 10–90 % band for VTI/VOO is wide**: about −9 % to +35 % over 12 months and
  −7 % to +62 % over 24 months (total return). It is a statement about spread, not a forecast
  of where the price will be.
- **No method tested saw the 2000–02, 2008 or 2022 falls coming.** In those windows every
  drift-based band was broken on the downside 52–77 % of the time.
- **Recommendation: if Sova shows a long-horizon range, show the drift-plus-volatility band**
  fitted on the fund's longest share-class history, with the caveats in "What to show". Do not
  show TimesFM's range at these horizons.

## Ranges from the latest close (2026-11-20)

Total return (dividends reinvested); the price alone would be roughly one point a year lower.
Recommended method in bold: lognormal random walk, drift and volatility from the fund's older
mutual-fund share class (VTSMX 1992– for VTI, VFINX 1980– for VOO; about 10–11 %/yr log drift,
15 %/yr volatility).

| fund | close | horizon | method | 10–90 % | as price | 25–75 % | median |
|---|---|---|---|---|---|---|---|
| VTI | 340.02 | 12 m | **Drift + vol (VTSMX 1992–)** | −9 % .. +34 % | 310 .. 457 | −0 % .. +23 % | +11 % |
| VTI | 340.02 | 24 m | **Drift + vol (VTSMX 1992–)** | −7 % .. +61 % | 316 .. 548 | +6 % .. +41 % | +22 % |
| VOO | 635.54 | 12 m | **Drift + vol (VFINX 1980–)** | −9 % .. +35 % | 581 .. 861 | +0 % .. +23 % | +11 % |
| VOO | 635.54 | 24 m | **Drift + vol (VFINX 1980–)** | −6 % .. +63 % | 596 .. 1039 | +7 % .. +43 % | +24 % |
| VTI | 340.02 | 12 m | Zero drift (same volatility) | −18 % .. +21 % | 280 .. 413 | −10 % .. +11 % | 0 % |
| VTI | 340.02 | 24 m | Zero drift (same volatility) | −24 % .. +32 % | 258 .. 447 | −13 % .. +16 % | 0 % |
| VOO | 635.54 | 12 m | Zero drift (same volatility) | −18 % .. +22 % | 522 .. 774 | −10 % .. +11 % | 0 % |
| VOO | 635.54 | 24 m | Zero drift (same volatility) | −24 % .. +32 % | 481 .. 839 | −14 % .. +16 % | 0 % |
| VTI | 340.02 | 12 m | TimesFM 3.0 monthly (not recommended) | −8 % .. +30 % | 314 .. 440 | +3 % .. +22 % | +13 % |
| VTI | 340.02 | 24 m | TimesFM 3.0 monthly (not recommended) | −8 % .. +44 % | 313 .. 489 | +6 % .. +33 % | +21 % |
| VOO | 635.54 | 12 m | TimesFM 3.0 monthly (not recommended) | −6 % .. +29 % | 595 .. 819 | +4 % .. +22 % | +13 % |
| VOO | 635.54 | 24 m | TimesFM 3.0 monthly (not recommended) | −4 % .. +44 % | 608 .. 918 | +9 % .. +34 % | +22 % |

VOO's own history (2010–) gives −4 % .. +37 % and +2 % .. +69 %: a 16-year bull market with
13.5 %/yr drift and no bear market longer than a year. That band is not usable; it is the
reason the older share class is used.

How the recommended band did in the backtest, on the six US broad-market series (1985–2025,
41 independent 12-month windows, 20 independent 24-month windows):

- The 10–90 % band held 79 % of outcomes at 12 months and 77 % at 24 months (nominal 80 %).
- The misses are lopsided: 14 % fell below the lower edge, 7–9 % above the upper edge.
- When the lower edge broke, the median outcome was −18 % (12 m) and −20 % (24 m); the worst
  were −43 % and −45 %. Breaks cluster in 2000–02, 2007–08 and 2021–22.
- The drift itself is uncertain by about ±2.2 points a year (one standard error on 47 years),
  which moves the 24-month centre by ±4–5 points.

## Method

**Data.** Yahoo daily history via yfinance, cached as CSV. Every series is the adjusted close
(splits and dividends reinvested) sampled at the last trading day of each complete month, so
returns are total returns, with two exceptions that are price indices without dividends:
^NSEI and ^GSPC. Tiingo EOD adjusted closes were used as a cross-check only: 12-month log
returns agree with Yahoo to within 0.001 for SPY and VTI and 0.005 for VOO.

| series | what it is | daily history | first origin | origins 12 m / 24 m |
|---|---|---|---|---|
| SPY | S&P 500 ETF, adjusted | 1993-01.. | 1998-03 | 111 / 107 |
| VTI | Total US market ETF, adjusted | 2001-06.. | 2006-06 | 78 / 74 |
| VOO | S&P 500 ETF, adjusted; **short history** | 2010-09.. | 2015-09 | 41 / 37 |
| QQQ | Nasdaq-100 ETF, adjusted | 1999-03.. | 2004-03 | 87 / 83 |
| IWM | Russell 2000 ETF, adjusted | 2000-05.. | 2005-06 | 82 / 78 |
| EFA | MSCI EAFE ETF, adjusted | 2001-08.. | 2006-09 | 77 / 73 |
| VEA | Developed ex-US ETF, adjusted | 2007-07.. | 2012-09 | 53 / 49 |
| GLD | Gold ETF (no dividends) | 2004-11.. | 2009-12 | 64 / 60 |
| TLT | 20+ year Treasury ETF, adjusted | 2002-07.. | 2007-09 | 73 / 69 |
| ^NSEI | Nifty 50 **price** index, INR | 2007-09.. | 2012-09 | 53 / 49 |
| MSFT, JNJ, PG | adjusted; history from 1986 / 1962 / 1962 | | 1998-03 | 111 / 107 each |
| VFINX (extra) | Vanguard 500 mutual fund, adjusted: VOO's older share class | 1980-01.. | 1985-03 | 163 / 159 |
| VTSMX (extra) | Vanguard Total Stock Market mutual fund: VTI's older share class | 1992-04.. | 1997-06 | 114 / 110 |
| ^SP500TR (extra) | S&P 500 total-return **index** (no fees, not investable) | 1988-01.. | 1993-03 | 131 / 127 |
| ^GSPC (extra) | S&P 500 **price** index, no dividends (S&P 90 before 1957) | 1927-12.. | 1932-12 | 372 / 368 |

The 13 "primary" series are pooled with origins from 1998-03 (SPY's first eligible quarter).
The four extras are proxies to extend history and are reported separately, never pooled with
the primary set. ^GSPC is not SPY: it omits dividends (about 2–4 points a year historically),
so its drift is lower and its results are a robustness check, not a VOO backtest.

**Backtest.** Quarterly origins (March, June, September, December month-ends). At each origin
the model and every baseline see only data up to that month-end and at least 60 monthly
returns. Each states deciles of the price 12 and 24 months later; the realised month-end
adjusted close grades it.

**TimesFM.** Two input variants, both raw adjusted price levels as Sova feeds the model:

- monthly closes, all available (at most 1,024, never reached except ^GSPC), steps 12 and 24;
- weekly (Friday) closes up to the origin, last 1,024 (about 19.7 years), steps 52 and 104.
  The 104-step forecast spans two of the model's 64-step output patches.

The sidecar returns deciles only, so the 25–75 % band is the midpoint of the neighbouring
deciles in log-return space. One series per request: a mixed-length batch changed SPY's
24-month deciles by about one point (padding), so batching was avoided. 3,664 requests,
18 minutes.

**Baselines**, same origins, same information:

- (a) random walk with drift: mean and standard deviation of all monthly log returns up to
  the origin, lognormal band;
- (b) zero-drift persistence: same volatility, median = last price;
- (c) empirical: quantiles of the series' own completed, overlapping 12/24-month returns up
  to the origin;
- extra, S&P 500 only: expanding regression of forward total return on log CAPE (Shiller's
  `ie_data.xls`, 1881–2023-09), fitted only on outcomes realised by the origin, previous
  month's CAPE as predictor, graded on VFINX.

**Metrics.** Coverage of the 10–90 % and 25–75 % bands; median band width in points of the
starting price; CRPS approximated as twice the mean pinball loss over the nine deciles, in
log-return points ×100 (lower is better); median absolute error of the median in percent;
directional hit rate of the median against the base rate of "up".

**Dependence.** Overlapping windows are not independent, and series in a pool share the same
calendar. "Eff. windows" is the number of non-overlapping horizon-length windows in the
calendar span, not the row count. Differences carry a 90 % circular block bootstrap over
calendar quarters (blocks of 24 months for the 12-month horizon, 36 for 24) and a won/lost
count on non-overlapping December origins.

## Results

### Pooled, primary set (13 series, origins 1998-03 to 2025-09)

Independent windows: 28 at 12 months, 14 at 24 months.

| h | method | rows | in 10–90 % | in 25–75 % | below / above band % | median 10–90 width (pts) | CRPS | median abs err % | dir hit % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|
| 12 m | TimesFM monthly | 1052 | 65 | 38 | 9 / 26 | 37 | 12.22 | 13.3 | 61 | 73 |
| 12 m | TimesFM weekly | 1052 | 65 | 37 | 9 / 25 | 35 | 11.62 | 12.5 | 66 | 73 |
| 12 m | Random walk + drift | 1052 | 85 | 59 | 9 / 6 | 55 | 11.54 | 12.0 | 71 | 73 |
| 12 m | Zero-drift persistence | 1052 | 80 | 49 | 5 / 15 | 50 | 12.30 | 14.4 | n/a | 73 |
| 12 m | Empirical past returns | 1052 | 82 | 54 | 10 / 8 | 50 | 11.51 | 11.7 | 73 | 73 |
| 24 m | TimesFM monthly | 1000 | 59 | 33 | 6 / 34 | 54 | 18.31 | 21.9 | 65 | 79 |
| 24 m | TimesFM weekly | 1000 | 61 | 35 | 7 / 32 | 50 | 16.98 | 20.2 | 71 | 79 |
| 24 m | Random walk + drift | 1000 | 85 | 55 | 10 / 6 | 87 | 17.13 | 20.1 | 77 | 79 |
| 24 m | Zero-drift persistence | 1000 | 76 | 45 | 3 / 20 | 72 | 18.27 | 23.2 | n/a | 79 |
| 24 m | Empirical past returns | 1000 | 78 | 51 | 12 / 10 | 83 | 17.63 | 20.1 | 78 | 79 |

CRPS differences (negative = first method better), 90 % block-bootstrap interval, and
non-overlapping December origins won / lost:

| h | comparison | mean diff | 90 % CI | won / lost |
|---|---|---|---|---|
| 12 m | TimesFM monthly − drift | +0.68 | [−0.27, +1.48] | 12 / 15 |
| 12 m | TimesFM monthly − zero drift | −0.08 | [−0.62, +0.50] | 16 / 11 |
| 12 m | TimesFM weekly − drift | +0.08 | [−0.86, +0.84] | 12 / 15 |
| 12 m | TimesFM weekly − zero drift | −0.68 | [−1.33, −0.03] | 19 / 8 |
| 12 m | drift − zero drift | −0.76 | [−1.78, +0.45] | 19 / 8 |
| 24 m | TimesFM monthly − drift | +1.18 | [−1.91, +3.43] | 8 / 5 |
| 24 m | TimesFM monthly − zero drift | +0.04 | [−1.08, +1.36] | 7 / 6 |
| 24 m | TimesFM weekly − drift | −0.15 | [−3.37, +2.14] | 8 / 5 |
| 24 m | TimesFM weekly − zero drift | −1.29 | [−2.35, −0.03] | 8 / 5 |
| 24 m | drift − zero drift | −1.15 | [−3.95, +2.73] | 6 / 7 |

Reading: on the mixed pool TimesFM is statistically indistinguishable from the drift baseline
on CRPS, but its band is badly calibrated. The median width ratio TimesFM / drift is 0.65 at
12 months and 0.59 at 24. Its median call is +2 % (12 m) and +4.5 % (24 m): it behaves like
a narrow band around a small drift. Its directional hit rate is below the base rate, so
"always up" beats it.

### US broad-market funds (SPY, VTI, VOO, VFINX, VTSMX, ^SP500TR), 1985–2025

One asset in six wrappers. Independent windows: 41 at 12 months, 20 at 24 months.

| h | method | rows | in 10–90 % | in 25–75 % | below / above band % | median width (pts) | CRPS | median abs err % | dir hit % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|
| 12 m | TimesFM monthly | 638 | 57 | 29 | 14 / 29 | 31 | 11.61 | 13.7 | 72 | 81 |
| 12 m | TimesFM weekly | 638 | 57 | 31 | 13 / 30 | 32 | 11.28 | 12.9 | 78 | 81 |
| 12 m | Random walk + drift | 638 | 79 | 55 | 14 / 7 | 42 | 10.15 | 9.8 | 81 | 81 |
| 12 m | Zero-drift persistence | 638 | 64 | 25 | 8 / 28 | 39 | 12.52 | 17.0 | n/a | 81 |
| 12 m | Empirical past returns | 638 | 76 | 48 | 14 / 10 | 42 | 10.07 | 9.1 | 81 | 81 |
| 24 m | TimesFM monthly | 614 | 51 | 27 | 10 / 39 | 48 | 18.84 | 24.9 | 76 | 86 |
| 24 m | TimesFM weekly | 614 | 55 | 29 | 9 / 36 | 50 | 18.15 | 23.8 | 81 | 86 |
| 24 m | Random walk + drift | 614 | 77 | 47 | 14 / 9 | 66 | 15.06 | 18.4 | 85 | 86 |
| 24 m | Zero-drift persistence | 614 | 52 | 22 | 6 / 42 | 55 | 20.46 | 27.3 | n/a | 86 |
| 24 m | Empirical past returns | 614 | 73 | 47 | 15 / 13 | 70 | 15.43 | 16.7 | 86 | 86 |

| h | comparison | mean diff | 90 % CI | won / lost |
|---|---|---|---|---|
| 12 m | TimesFM monthly − drift | +1.46 | [+0.54, +2.40] | 17 / 23 |
| 12 m | TimesFM weekly − drift | +1.13 | [+0.14, +2.05] | 15 / 25 |
| 12 m | drift − zero drift | −2.37 | [−4.09, −0.51] | 28 / 12 |
| 12 m | drift − empirical | +0.08 | [−0.26, +0.39] | 19 / 21 |
| 24 m | TimesFM monthly − drift | +3.78 | [+1.19, +6.29] | 7 / 12 |
| 24 m | TimesFM weekly − drift | +3.09 | [+0.57, +5.49] | 9 / 10 |
| 24 m | drift − zero drift | −5.40 | [−9.92, −0.47] | 14 / 5 |
| 24 m | drift − empirical | −0.37 | [−1.35, +0.45] | 10 / 9 |

Reading: for the funds the owner asked about, TimesFM is worse than the drift baseline with
the interval excluding zero at both horizons. The drift and empirical baselines are
equivalent. ^GSPC alone over 1933–2025 (93 and 46 independent windows) says the same:
TimesFM monthly − drift is +0.59 [+0.06, +1.17] at 12 months and +2.31 [+0.89, +3.88] at 24,
and its 10–90 % band holds 76 % and 73 % against the drift band's 92 % and 90 %.

### Before and after 2009 (primary set, by origin date)

| period | h | eff. windows | CRPS TimesFM m / w | CRPS drift | CRPS zero drift | in 10–90 %: TimesFM m / drift / zero | TimesFM m − drift, 90 % CI |
|---|---|---|---|---|---|---|---|
| to 2008-12 | 12 m | 11 | 14.94 / 14.38 | 16.62 | 14.05 | 72 / 77 / 76 | −1.68 [−3.50, −0.20] |
| to 2008-12 | 24 m | 6 | 19.66 / 18.29 | 27.18 | 17.01 | 78 / 71 / 82 | −7.52 [−13.35, −2.94] |
| from 2009-01 | 12 m | 17 | 11.42 / 10.81 | 10.05 | 11.79 | 63 / 88 / 82 | +1.37 [+0.62, +2.10] |
| from 2009-01 | 24 m | 8 | 17.89 / 16.57 | 13.99 | 18.67 | 54 / 89 / 75 | +3.90 [+2.35, +5.21] |

The ranking flips. Up to 2008 (two bear markets in eleven years) zero drift was best, TimesFM
second and the drift baseline worst; from 2009 drift was best and TimesFM barely ahead of
zero drift. TimesFM's apparent pre-2009 edge over drift is the edge of any low-drift forecast
in a flat decade, and plain zero drift beat TimesFM in that period (24 m: +2.65
[+1.67, +3.51]). The pre-2009 slice has 11 and 6 independent windows.

### Drawdowns (equity series including the extras; windows whose target date fell in the episode)

Each episode is one or two independent windows; this is description, not inference.

| episode | h | below the 10 % edge: TimesFM m / drift / zero drift | CRPS: TimesFM m / drift / zero drift | median call: TimesFM m / drift |
|---|---|---|---|---|
| 2000–02 | 12 m | 34 % / 59 % / 34 % | 19.3 / 23.9 / 14.9 | +6 % / +15 % |
| 2000–02 | 24 m | 52 % / 75 % / 30 % | 31.7 / 48.0 / 21.2 | +17 % / +37 % |
| 2008 | 12 m | 77 % / 77 % / 71 % | 32.5 / 35.8 / 27.3 | +6 % / +11 % |
| 2008 | 24 m | 60 % / 69 % / 50 % | 33.3 / 42.2 / 25.9 | +6 % / +24 % |
| 2022 | 12 m | 53 % / 52 % / 22 % | 14.5 / 16.2 / 11.5 | +5 % / +10 % |
| 2022 | 24 m | 0 % / 0 % / 0 % | 13.6 / 15.3 / 19.4 | +10 % / +20 % |

Nothing anticipated a fall: every median call was positive going into each one. TimesFM lost
less than the drift baseline only because its centre sits lower; zero drift lost least.

### Per series

Full table in the appendix. Points worth knowing:

- TimesFM's 10–90 % band under-covers on every one of the 17 series at both horizons
  (32–82 %).
- TimesFM monthly has the lowest CRPS of all methods only on TLT (both horizons); the weekly
  variant is lowest on MSFT, JNJ and PG. These are the series whose realised drift fell short
  of their history, which is where a low-drift forecast wins.
- VOO: 11 and 5 independent windows, 100 % of 24-month windows up. Its results say almost
  nothing on their own; use VFINX.
- Weekly input beat monthly input on the primary pool (−0.60 [−0.90, −0.33] at 12 m, −1.33
  [−1.86, −0.90] at 24 m) but not on ^GSPC or the US broad group. Not a robust improvement.

### CAPE extra (S&P 500 only, VFINX origins 1985-03 to 2023-09; 39 and 20 independent windows)

| h | method | in 10–90 % | below / above % | CRPS | median call |
|---|---|---|---|---|---|
| 12 m | CAPE regression | 81 | 5 / 15 | 11.09 | +1.9 % |
| 12 m | Random walk + drift | 82 | 14 / 5 | 9.80 | +11.5 % |
| 24 m | CAPE regression | 74 | 4 / 23 | 16.99 | +4.4 % |
| 24 m | Random walk + drift | 81 | 12 / 7 | 14.06 | +24.3 % |

CAPE − drift: +1.29 [−0.51, +3.07] at 12 months, +2.93 [−1.76, +7.47] at 24. A valuation-aware
centre was too pessimistic through 1985–2023 and did not beat plain drift at these horizons;
it had fewer downside breaks (4–5 % against 12–14 %). Not adopted. Caveats: Shiller prices are
monthly averages, the file ends 2023-09, and recent earnings in CAPE are published with a lag
of a few months, a small look-ahead on a ten-year average.

## What can and cannot be said

Can be said:

- Over 12 months a broad US fund has landed between roughly −9 % and +35 % about four times in
  five; over 24 months between roughly −7 % and +62 %.
- It finished higher in 81 % of 12-month and 86 % of 24-month windows since 1985 (70 % and
  78 % for the price index since 1933).
- The spread of outcomes is predictable from history; the drift baseline's band was close to
  its nominal coverage over 40 and over 93 years.

Cannot be said:

- A price point. The median absolute error of the best central estimate was 9–10 % of the
  price at 12 months and 17–18 % at 24 months for US broad funds.
- Which side of the band the next window lands on. No method beat "always up" on direction.
- That the next two years will not be one of the bad ones. About one window in seven broke
  the lower edge, by a median of ten points below it.
- That the drift continues. From 1998 to 2008 a zero-drift band was the better forecast, and
  the drift estimate carries a standard error of about two points a year.

## What to show in Sova, if anything

- **Method:** lognormal random walk with drift and volatility from all monthly total returns
  of the longest same-asset history (VFINX for VOO, VTSMX for VTI, the fund itself otherwise,
  with at least 20 years or a stated proxy). It needs no sidecar and no model.
- **Display:** the 10–90 % and 25–75 % bands as percent and as price, labelled "range of
  outcomes if the next 1–2 years resemble the last 30–45", never "forecast" or "target".
  No single number without the band.
- **Beside it:** the zero-drift band as the "no growth assumed" case, and the worst realised
  12- and 24-month outcomes (−43 % and −45 % for the S&P 500 fund since 1980).
- **Caveats on the page:** total return, not price; held four times in five historically and
  the misses were mostly on the downside; says nothing about timing or direction; funds with
  less than about 20 years of history (VOO, VEA, ^NSEI on Yahoo) need a proxy or no band.
- **Not TimesFM** at these horizons. Its range is narrower than the evidence supports, and
  showing it would overstate confidence.

## Limits of this study

- Independent evidence is thin where it matters: 14 independent 24-month windows for the
  primary pool, 20 for US broad funds, one or two per drawdown. The 93-year ^GSPC series has
  more, but it is a price index and includes a different market regime.
- The series were chosen in 2026: three surviving mega-caps and funds that still exist. That
  flatters every upward-drift method, the recommended one included.
- The six US broad series are one asset; pooling them adds rows, not information.
- TimesFM saw raw price levels with at most 1,024 points, the sidecar's settings. Log prices,
  returns as input, the model's 15,360-point context or fine-tuning were not tested.
- TimesFM 3.0's training corpus is not documented to exclude financial history up to its
  release, so the backtest cannot rule out that the model had seen these series. That would
  bias in the model's favour; it lost anyway.
- Lognormal bands understate fat tails and volatility clustering; the lopsided misses show it.
- The 25–75 % band for TimesFM is interpolated between deciles.
- Yahoo adjusted closes are restated when dividends are paid; re-running later shifts early
  values slightly without changing returns.

## Appendix: full script output (2026-11-21)

### Data

| series | what it is | daily history | month-ends | first origin | last 12m / 24m origin | origins 12m / 24m |
|---|---|---|---|---|---|---|
| SPY | SPDR S&P 500 ETF, adjusted (total return) | 1993-01-29..2026-11-20 | 406 | 1998-03 | 2025-09 / 2024-09 | 111 / 107 |
| VTI | Vanguard Total US Market ETF, adjusted | 2001-06-15..2026-11-20 | 305 | 2006-06 | 2025-09 / 2024-09 | 78 / 74 |
| VOO | Vanguard S&P 500 ETF, adjusted (short: 2010-) | 2010-09-09..2026-11-20 | 194 | 2015-09 | 2025-09 / 2024-09 | 41 / 37 |
| QQQ | Invesco Nasdaq-100 ETF, adjusted | 1999-03-10..2026-11-20 | 332 | 2004-03 | 2025-09 / 2024-09 | 87 / 83 |
| IWM | iShares Russell 2000 ETF, adjusted | 2000-05-26..2026-11-20 | 318 | 2005-06 | 2025-09 / 2024-09 | 82 / 78 |
| EFA | iShares MSCI EAFE ETF, adjusted | 2001-08-27..2026-11-20 | 303 | 2006-09 | 2025-09 / 2024-09 | 77 / 73 |
| VEA | Vanguard Developed ex-US ETF, adjusted | 2007-07-26..2026-11-20 | 232 | 2012-09 | 2025-09 / 2024-09 | 53 / 49 |
| GLD | SPDR Gold Shares (no dividends) | 2004-11-18..2026-11-20 | 264 | 2009-12 | 2025-09 / 2024-09 | 64 / 60 |
| TLT | iShares 20+ Year Treasury ETF, adjusted | 2002-07-30..2026-11-20 | 292 | 2007-09 | 2025-09 / 2024-09 | 73 / 69 |
| ^NSEI | Nifty 50 PRICE index (no dividends), INR | 2007-09-17..2026-11-20 | 230 | 2012-09 | 2025-09 / 2024-09 | 53 / 49 |
| MSFT | Microsoft, adjusted | 1986-03-13..2026-11-20 | 488 | 1998-03 | 2025-09 / 2024-09 | 111 / 107 |
| JNJ | Johnson & Johnson, adjusted | 1962-01-02..2026-11-20 | 778 | 1998-03 | 2025-09 / 2024-09 | 111 / 107 |
| PG | Procter & Gamble, adjusted | 1962-01-02..2026-11-20 | 778 | 1998-03 | 2025-09 / 2024-09 | 111 / 107 |
| VFINX | Vanguard 500 Index mutual fund, adjusted: VOO's older share class | 1980-01-02..2026-11-20 | 562 | 1985-03 | 2025-09 / 2024-09 | 163 / 159 |
| VTSMX | Vanguard Total Stock Market mutual fund, adjusted: VTI's older share class | 1992-04-27..2026-11-20 | 415 | 1997-06 | 2025-09 / 2024-09 | 114 / 110 |
| ^SP500TR | S&P 500 Total Return INDEX (no fees; not investable) | 1988-01-04..2026-11-20 | 466 | 1993-03 | 2025-09 / 2024-09 | 131 / 127 |
| ^GSPC | S&P 500 PRICE index (no dividends; S&P 90 before 1957) | 1927-12-30..2026-11-20 | 1187 | 1932-12 | 2025-09 / 2024-09 | 372 / 368 |

### Pooled, primary set (13 series, origins 1998-03 onward)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 1052 | 28 | 65 | 38 | 9 / 26 | 37 | 12.22 | 13.3 | +2.2 | 61 | 72 | 73 |
| 12m | TimesFM 3.0, weekly closes | 1052 | 28 | 65 | 37 | 9 / 25 | 35 | 11.62 | 12.5 | +3.9 | 66 | 80 | 73 |
| 12m | Random walk + historical drift (lognormal) | 1052 | 28 | 85 | 59 | 9 / 6 | 55 | 11.54 | 12.0 | +9.1 | 71 | 96 | 73 |
| 12m | Zero-drift persistence (lognormal) | 1052 | 28 | 80 | 49 | 5 / 15 | 50 | 12.30 | 14.4 | +0.0 | n/a | n/a | 73 |
| 12m | Empirical past h-month returns | 1052 | 28 | 82 | 54 | 10 / 8 | 50 | 11.51 | 11.7 | +12.5 | 73 | 99 | 73 |
| 24m | TimesFM 3.0, monthly closes | 1000 | 14 | 59 | 33 | 6 / 34 | 54 | 18.31 | 21.9 | +4.5 | 65 | 75 | 79 |
| 24m | TimesFM 3.0, weekly closes | 1000 | 14 | 61 | 35 | 7 / 32 | 50 | 16.98 | 20.2 | +7.1 | 71 | 82 | 79 |
| 24m | Random walk + historical drift (lognormal) | 1000 | 14 | 85 | 55 | 10 / 6 | 87 | 17.13 | 20.1 | +18.8 | 77 | 96 | 79 |
| 24m | Zero-drift persistence (lognormal) | 1000 | 14 | 76 | 45 | 3 / 20 | 72 | 18.27 | 23.2 | +0.0 | n/a | n/a | 79 |
| 24m | Empirical past h-month returns | 1000 | 14 | 78 | 51 | 12 / 10 | 83 | 17.63 | 20.1 | +24.2 | 78 | 99 | 79 |

### Pooled differences, primary set

| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | non-overlapping origins: A won / lost | eff. windows |
|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +0.68 | [-0.27, +1.48] | 12 / 15 | 28 |
| 12m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | -0.08 | [-0.62, +0.50] | 16 / 11 | 28 |
| 12m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +0.71 | [-0.40, +1.65] | 10 / 17 | 28 |
| 12m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +0.08 | [-0.86, +0.84] | 12 / 15 | 28 |
| 12m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | -0.68 | [-1.33, -0.03] | 19 / 8 | 28 |
| 12m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +0.11 | [-0.99, +1.03] | 11 / 16 | 28 |
| 12m | Random walk + historical drift (lognormal) − Zero-drift persistence (lognormal) | -0.76 | [-1.78, +0.45] | 19 / 8 | 28 |
| 12m | Random walk + historical drift (lognormal) − Empirical past h-month returns | +0.03 | [-0.20, +0.24] | 13 / 14 | 28 |
| 12m | TimesFM 3.0, weekly closes − TimesFM 3.0, monthly closes | -0.60 | [-0.90, -0.33] | 18 / 9 | 28 |
| 24m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +1.18 | [-1.91, +3.43] | 8 / 5 | 14 |
| 24m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | +0.04 | [-1.08, +1.36] | 7 / 6 | 14 |
| 24m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +0.69 | [-2.94, +3.27] | 7 / 6 | 14 |
| 24m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | -0.15 | [-3.37, +2.14] | 8 / 5 | 14 |
| 24m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | -1.29 | [-2.35, -0.03] | 8 / 5 | 14 |
| 24m | TimesFM 3.0, weekly closes − Empirical past h-month returns | -0.65 | [-4.43, +2.00] | 7 / 6 | 14 |
| 24m | Random walk + historical drift (lognormal) − Zero-drift persistence (lognormal) | -1.15 | [-3.95, +2.73] | 6 / 7 | 14 |
| 24m | Random walk + historical drift (lognormal) − Empirical past h-month returns | -0.50 | [-1.29, +0.06] | 10 / 3 | 14 |
| 24m | TimesFM 3.0, weekly closes − TimesFM 3.0, monthly closes | -1.33 | [-1.86, -0.90] | 10 / 3 | 14 |

### US broad-market wrappers only (SPY, VTI, VOO, VFINX, VTSMX, ^SP500TR; one asset)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 638 | 41 | 57 | 29 | 14 / 29 | 31 | 11.61 | 13.7 | +5.8 | 72 | 91 | 81 |
| 12m | TimesFM 3.0, weekly closes | 638 | 41 | 57 | 31 | 13 / 30 | 32 | 11.28 | 12.9 | +5.8 | 78 | 95 | 81 |
| 12m | Random walk + historical drift (lognormal) | 638 | 41 | 79 | 55 | 14 / 7 | 42 | 10.15 | 9.8 | +10.5 | 81 | 100 | 81 |
| 12m | Zero-drift persistence (lognormal) | 638 | 41 | 64 | 25 | 8 / 28 | 39 | 12.52 | 17.0 | +0.0 | n/a | n/a | 81 |
| 12m | Empirical past h-month returns | 638 | 41 | 76 | 48 | 14 / 10 | 42 | 10.07 | 9.1 | +13.7 | 81 | 100 | 81 |
| 24m | TimesFM 3.0, monthly closes | 614 | 20 | 51 | 27 | 10 / 39 | 48 | 18.84 | 24.9 | +10.4 | 76 | 90 | 86 |
| 24m | TimesFM 3.0, weekly closes | 614 | 20 | 55 | 29 | 9 / 36 | 50 | 18.15 | 23.8 | +10.7 | 81 | 95 | 86 |
| 24m | Random walk + historical drift (lognormal) | 614 | 20 | 77 | 47 | 14 / 9 | 66 | 15.06 | 18.4 | +22.0 | 85 | 100 | 86 |
| 24m | Zero-drift persistence (lognormal) | 614 | 20 | 52 | 22 | 6 / 42 | 55 | 20.46 | 27.3 | +0.0 | n/a | n/a | 86 |
| 24m | Empirical past h-month returns | 614 | 20 | 73 | 47 | 15 / 13 | 70 | 15.43 | 16.7 | +25.6 | 86 | 100 | 86 |

### Differences, US broad-market wrappers

| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | non-overlapping origins: A won / lost | eff. windows |
|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +1.46 | [+0.54, +2.40] | 17 / 23 | 41 |
| 12m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | -0.92 | [-2.13, +0.31] | 28 / 12 | 41 |
| 12m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +1.54 | [+0.33, +2.74] | 15 / 25 | 41 |
| 12m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +1.13 | [+0.14, +2.05] | 15 / 25 | 41 |
| 12m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | -1.24 | [-2.42, -0.01] | 32 / 8 | 41 |
| 12m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +1.21 | [-0.07, +2.37] | 15 / 25 | 41 |
| 12m | Random walk + historical drift (lognormal) − Zero-drift persistence (lognormal) | -2.37 | [-4.09, -0.51] | 28 / 12 | 41 |
| 12m | Random walk + historical drift (lognormal) − Empirical past h-month returns | +0.08 | [-0.26, +0.39] | 19 / 21 | 41 |
| 12m | TimesFM 3.0, weekly closes − TimesFM 3.0, monthly closes | -0.33 | [-0.74, +0.10] | 20 / 20 | 41 |
| 24m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +3.78 | [+1.19, +6.29] | 7 / 12 | 20 |
| 24m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | -1.61 | [-4.33, +1.23] | 14 / 5 | 20 |
| 24m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +3.41 | [+0.19, +6.45] | 8 / 11 | 20 |
| 24m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +3.09 | [+0.57, +5.49] | 9 / 10 | 20 |
| 24m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | -2.31 | [-4.94, +0.49] | 14 / 5 | 20 |
| 24m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +2.72 | [-0.46, +5.62] | 9 / 10 | 20 |
| 24m | Random walk + historical drift (lognormal) − Zero-drift persistence (lognormal) | -5.40 | [-9.92, -0.47] | 14 / 5 | 20 |
| 24m | Random walk + historical drift (lognormal) − Empirical past h-month returns | -0.37 | [-1.35, +0.45] | 10 / 9 | 20 |
| 24m | TimesFM 3.0, weekly closes − TimesFM 3.0, monthly closes | -0.69 | [-1.46, +0.14] | 10 / 9 | 20 |

### Per series (CRPS, lower is better; coverage of the 10-90 % band; median band width in points)

| series | h | n | eff. windows | base up % | CRPS timesfm_m | CRPS timesfm_w | CRPS rw_drift | CRPS rw_zero | CRPS empirical | in80 timesfm_m | in80 timesfm_w | in80 rw_drift | in80 rw_zero | in80 empirical | w80 timesfm_m | w80 timesfm_w | w80 rw_drift | w80 rw_zero | w80 empirical | MdAE timesfm_m / rw_drift / rw_zero | hit timesfm_m / rw_drift |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SPY | 12m | 111 | 28 | 78 | 12.79 | 11.39 | 10.66 | 12.19 | 10.73 | 62 | 63 | 77 | 64 | 78 | 35 | 34 | 42 | 38 | 45 | 14.6 / 9.5 / 15.8 | 57 / 78 |
| SPY | 24m | 107 | 14 | 82 | 21.81 | 18.45 | 16.56 | 19.17 | 18.04 | 50 | 62 | 76 | 55 | 81 | 55 | 58 | 65 | 54 | 86 | 30.6 / 18.4 / 25.9 | 56 / 82 |
| VTI | 12m | 78 | 20 | 81 | 11.60 | 12.18 | 10.92 | 12.69 | 10.29 | 51 | 49 | 77 | 68 | 76 | 31 | 32 | 43 | 40 | 43 | 13.9 / 12.6 / 17.4 | 76 / 77 |
| VTI | 24m | 74 | 10 | 86 | 17.53 | 18.64 | 15.72 | 20.15 | 14.79 | 51 | 47 | 72 | 51 | 68 | 44 | 47 | 64 | 56 | 63 | 25.3 / 21.5 / 26.3 | 85 / 82 |
| VOO | 12m | 41 | 11 | 85 | 9.87 | 9.62 | 8.12 | 12.79 | 8.02 | 39 | 37 | 76 | 51 | 68 | 24 | 23 | 39 | 34 | 24 | 12.6 / 6.6 / 17.7 | 80 / 85 |
| VOO | 24m | 37 | 5 | 100 | 12.38 | 12.99 | 9.97 | 21.92 | 9.44 | 32 | 32 | 84 | 35 | 59 | 24 | 22 | 57 | 46 | 36 | 14.6 / 14.8 / 35.0 | 100 / 100 |
| QQQ | 12m | 87 | 22 | 87 | 14.03 | 13.77 | 13.69 | 15.05 | 13.40 | 74 | 69 | 89 | 86 | 90 | 56 | 50 | 73 | 70 | 79 | 18.8 / 18.2 / 20.5 | 77 / 70 |
| QQQ | 24m | 83 | 11 | 89 | 21.90 | 21.33 | 20.42 | 23.72 | 21.26 | 60 | 69 | 88 | 83 | 70 | 85 | 80 | 110 | 102 | 99 | 28.0 / 30.9 / 32.0 | 82 / 73 |
| IWM | 12m | 82 | 21 | 68 | 12.41 | 12.12 | 12.25 | 12.88 | 12.19 | 62 | 65 | 83 | 83 | 82 | 35 | 35 | 56 | 52 | 51 | 12.9 / 12.9 / 15.3 | 56 / 67 |
| IWM | 24m | 78 | 10 | 76 | 16.02 | 16.04 | 16.24 | 17.97 | 15.80 | 56 | 59 | 87 | 79 | 82 | 45 | 48 | 86 | 75 | 74 | 21.8 / 20.9 / 21.9 | 71 / 74 |
| EFA | 12m | 77 | 20 | 66 | 11.82 | 12.18 | 11.57 | 11.53 | 11.89 | 66 | 66 | 84 | 81 | 84 | 35 | 35 | 47 | 45 | 44 | 14.1 / 13.5 / 14.0 | 61 / 66 |
| EFA | 24m | 73 | 10 | 68 | 16.66 | 17.86 | 15.67 | 14.85 | 17.52 | 67 | 62 | 85 | 82 | 85 | 48 | 48 | 71 | 64 | 76 | 17.4 / 16.5 / 17.6 | 66 / 68 |
| VEA | 12m | 53 | 14 | 70 | 10.72 | 10.60 | 10.30 | 10.48 | 10.06 | 53 | 55 | 92 | 89 | 79 | 31 | 30 | 50 | 49 | 42 | 12.3 / 13.5 / 15.0 | 60 / 57 |
| VEA | 24m | 49 | 7 | 73 | 13.23 | 13.11 | 12.89 | 13.52 | 10.90 | 57 | 53 | 94 | 90 | 86 | 42 | 41 | 74 | 70 | 57 | 15.5 / 17.2 / 16.5 | 61 / 55 |
| GLD | 12m | 64 | 16 | 67 | 13.62 | 12.91 | 10.84 | 11.20 | 11.73 | 61 | 64 | 84 | 78 | 81 | 39 | 40 | 51 | 47 | 44 | 17.6 / 11.7 / 11.5 | 45 / 67 |
| GLD | 24m | 60 | 8 | 70 | 24.12 | 21.68 | 19.44 | 17.95 | 23.02 | 50 | 57 | 75 | 75 | 65 | 57 | 59 | 80 | 67 | 78 | 27.8 / 24.6 / 18.0 | 27 / 70 |
| TLT | 12m | 73 | 19 | 58 | 8.73 | 8.88 | 9.14 | 8.95 | 9.41 | 62 | 68 | 73 | 74 | 60 | 20 | 27 | 36 | 34 | 27 | 8.3 / 11.0 / 9.1 | 66 / 58 |
| TLT | 24m | 69 | 9 | 61 | 11.50 | 11.93 | 13.40 | 12.93 | 13.96 | 52 | 62 | 78 | 71 | 45 | 21 | 32 | 55 | 49 | 34 | 11.6 / 14.7 / 12.8 | 74 / 61 |
| ^NSEI | 12m | 53 | 14 | 75 | 10.82 | 10.79 | 10.29 | 11.34 | 9.69 | 60 | 68 | 92 | 92 | 91 | 26 | 35 | 64 | 60 | 53 | 11.4 / 9.6 / 11.7 | 57 / 75 |
| ^NSEI | 24m | 49 | 7 | 90 | 17.05 | 16.92 | 13.26 | 17.28 | 11.06 | 35 | 49 | 98 | 90 | 84 | 33 | 46 | 101 | 86 | 55 | 21.9 / 16.0 / 26.9 | 61 / 90 |
| MSFT | 12m | 111 | 28 | 68 | 19.00 | 16.51 | 19.21 | 18.03 | 19.10 | 68 | 72 | 87 | 87 | 86 | 65 | 65 | 120 | 95 | 117 | 21.9 / 25.8 / 20.9 | 44 / 68 |
| MSFT | 24m | 107 | 14 | 79 | 29.57 | 24.12 | 32.83 | 26.08 | 33.95 | 65 | 71 | 82 | 85 | 84 | 95 | 97 | 223 | 140 | 244 | 36.3 / 48.3 / 31.7 | 46 / 79 |
| JNJ | 12m | 111 | 28 | 74 | 9.66 | 9.26 | 9.36 | 10.17 | 9.59 | 82 | 73 | 95 | 92 | 95 | 36 | 29 | 63 | 55 | 62 | 9.8 / 10.8 / 10.5 | 68 / 74 |
| JNJ | 24m | 107 | 14 | 82 | 13.58 | 12.28 | 13.28 | 14.66 | 14.31 | 82 | 72 | 96 | 90 | 97 | 54 | 39 | 104 | 80 | 109 | 15.0 / 18.3 / 18.1 | 75 / 82 |
| PG | 12m | 111 | 28 | 77 | 10.31 | 9.14 | 9.57 | 10.44 | 9.34 | 77 | 76 | 91 | 86 | 86 | 38 | 28 | 57 | 51 | 50 | 11.2 / 7.7 / 12.0 | 56 / 77 |
| PG | 24m | 107 | 14 | 79 | 14.94 | 12.43 | 13.21 | 15.22 | 13.00 | 73 | 68 | 90 | 86 | 87 | 57 | 39 | 91 | 73 | 88 | 18.7 / 12.4 / 20.7 | 62 / 79 |
| VFINX | 12m | 163 | 41 | 83 | 10.77 | 10.82 | 9.57 | 12.26 | 9.47 | 59 | 60 | 83 | 68 | 79 | 30 | 31 | 45 | 40 | 41 | 11.9 / 9.0 / 16.2 | 79 / 83 |
| VFINX | 24m | 159 | 20 | 88 | 17.07 | 17.72 | 13.92 | 20.39 | 13.97 | 60 | 55 | 82 | 55 | 71 | 46 | 45 | 71 | 57 | 61 | 20.0 / 17.4 / 27.2 | 86 / 88 |
| VTSMX | 12m | 114 | 29 | 79 | 12.25 | 11.80 | 10.70 | 12.52 | 10.65 | 61 | 61 | 77 | 64 | 77 | 34 | 35 | 42 | 39 | 44 | 13.9 / 9.4 / 16.9 | 69 / 79 |
| VTSMX | 24m | 110 | 14 | 82 | 20.27 | 18.49 | 15.93 | 19.55 | 16.48 | 50 | 62 | 76 | 55 | 79 | 54 | 57 | 66 | 55 | 78 | 27.5 / 19.6 / 26.1 | 64 / 82 |
| ^SP500TR | 12m | 131 | 33 | 82 | 11.64 | 11.29 | 10.15 | 12.96 | 10.25 | 54 | 55 | 79 | 60 | 73 | 29 | 32 | 41 | 37 | 42 | 13.5 / 10.8 / 17.6 | 76 / 82 |
| ^SP500TR | 24m | 127 | 16 | 85 | 19.97 | 19.36 | 15.57 | 22.16 | 16.28 | 49 | 54 | 73 | 46 | 69 | 46 | 50 | 65 | 52 | 76 | 26.1 / 18.9 / 30.2 | 77 / 85 |
| ^GSPC | 12m | 372 | 93 | 70 | 11.90 | 12.06 | 11.31 | 11.78 | 11.24 | 76 | 69 | 92 | 89 | 90 | 42 | 38 | 57 | 55 | 51 | 13.2 / 12.1 / 13.9 | 64 / 67 |
| ^GSPC | 24m | 368 | 46 | 78 | 18.20 | 18.33 | 15.89 | 17.20 | 16.00 | 73 | 67 | 90 | 86 | 85 | 63 | 55 | 84 | 79 | 74 | 19.1 / 16.9 / 20.4 | 68 / 73 |

### Primary set, origins up to 2008-12

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 238 | 11 | 72 | 45 | 18 / 10 | 52 | 14.94 | 13.8 | +1.6 | 49 | 71 | 62 |
| 12m | TimesFM 3.0, weekly closes | 238 | 11 | 71 | 45 | 20 / 9 | 45 | 14.38 | 13.6 | +4.9 | 56 | 82 | 62 |
| 12m | Random walk + historical drift (lognormal) | 238 | 11 | 77 | 54 | 21 / 2 | 60 | 16.62 | 15.6 | +12.3 | 58 | 91 | 62 |
| 12m | Zero-drift persistence (lognormal) | 238 | 11 | 76 | 53 | 13 / 11 | 54 | 14.05 | 13.3 | +0.0 | n/a | n/a | 62 |
| 12m | Empirical past h-month returns | 238 | 11 | 76 | 52 | 21 / 3 | 53 | 17.23 | 17.0 | +16.7 | 61 | 98 | 62 |
| 24m | TimesFM 3.0, monthly closes | 238 | 6 | 78 | 46 | 14 / 8 | 79 | 19.66 | 22.5 | +3.3 | 50 | 72 | 58 |
| 24m | TimesFM 3.0, weekly closes | 238 | 6 | 76 | 47 | 18 / 5 | 72 | 18.29 | 19.1 | +9.7 | 52 | 83 | 58 |
| 24m | Random walk + historical drift (lognormal) | 238 | 6 | 71 | 39 | 28 / 1 | 97 | 27.18 | 31.0 | +26.0 | 55 | 91 | 58 |
| 24m | Zero-drift persistence (lognormal) | 238 | 6 | 82 | 56 | 11 / 8 | 77 | 17.01 | 19.3 | +0.0 | n/a | n/a | 58 |
| 24m | Empirical past h-month returns | 238 | 6 | 68 | 41 | 29 / 3 | 93 | 29.95 | 38.8 | +36.8 | 55 | 95 | 58 |

### Differences, primary set, origins up to 2008-12

| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | non-overlapping origins: A won / lost | eff. windows |
|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | -1.68 | [-3.50, -0.20] | 6 / 5 | 11 |
| 12m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | +0.89 | [-0.12, +1.85] | 4 / 7 | 11 |
| 12m | TimesFM 3.0, monthly closes − Empirical past h-month returns | -2.30 | [-4.27, -0.63] | 5 / 6 | 11 |
| 12m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | -2.24 | [-4.42, -0.54] | 6 / 5 | 11 |
| 12m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | +0.34 | [-1.03, +1.72] | 7 / 4 | 11 |
| 12m | TimesFM 3.0, weekly closes − Empirical past h-month returns | -2.85 | [-5.15, -1.03] | 5 / 6 | 11 |
| 24m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | -7.52 | [-13.35, -2.94] | 5 / 1 | 6 |
| 24m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | +2.65 | [+1.67, +3.51] | 2 / 4 | 6 |
| 24m | TimesFM 3.0, monthly closes − Empirical past h-month returns | -10.29 | [-15.93, -6.07] | 4 / 2 | 6 |
| 24m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | -8.88 | [-14.72, -5.19] | 5 / 1 | 6 |
| 24m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | +1.28 | [-1.08, +3.21] | 2 / 4 | 6 |
| 24m | TimesFM 3.0, weekly closes − Empirical past h-month returns | -11.65 | [-17.40, -8.08] | 4 / 2 | 6 |

### Primary set, origins from 2009-01

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 814 | 17 | 63 | 36 | 6 / 31 | 35 | 11.42 | 13.2 | +2.4 | 64 | 72 | 77 |
| 12m | TimesFM 3.0, weekly closes | 814 | 17 | 64 | 35 | 6 / 30 | 33 | 10.81 | 12.4 | +3.5 | 69 | 80 | 77 |
| 12m | Random walk + historical drift (lognormal) | 814 | 17 | 88 | 60 | 5 / 7 | 54 | 10.05 | 11.6 | +8.1 | 75 | 98 | 77 |
| 12m | Zero-drift persistence (lognormal) | 814 | 17 | 82 | 47 | 2 / 16 | 50 | 11.79 | 14.9 | +0.0 | n/a | n/a | 77 |
| 12m | Empirical past h-month returns | 814 | 17 | 84 | 54 | 7 / 9 | 49 | 9.84 | 11.2 | +11.6 | 77 | 100 | 77 |
| 24m | TimesFM 3.0, monthly closes | 762 | 8 | 54 | 29 | 4 / 42 | 50 | 17.89 | 21.8 | +4.9 | 70 | 76 | 86 |
| 24m | TimesFM 3.0, weekly closes | 762 | 8 | 57 | 31 | 3 / 40 | 46 | 16.57 | 20.5 | +6.5 | 77 | 82 | 86 |
| 24m | Random walk + historical drift (lognormal) | 762 | 8 | 89 | 60 | 4 / 7 | 84 | 13.99 | 18.2 | +16.7 | 83 | 98 | 86 |
| 24m | Zero-drift persistence (lognormal) | 762 | 8 | 75 | 42 | 1 / 24 | 71 | 18.67 | 25.2 | +0.0 | n/a | n/a | 86 |
| 24m | Empirical past h-month returns | 762 | 8 | 81 | 54 | 7 / 12 | 79 | 13.78 | 16.5 | +23.3 | 86 | 100 | 86 |

### Differences, primary set, origins from 2009-01

| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | non-overlapping origins: A won / lost | eff. windows |
|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +1.37 | [+0.62, +2.10] | 6 / 10 | 17 |
| 12m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | -0.36 | [-0.94, +0.28] | 12 / 4 | 17 |
| 12m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +1.59 | [+0.67, +2.45] | 5 / 11 | 17 |
| 12m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +0.76 | [+0.11, +1.41] | 6 / 10 | 17 |
| 12m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | -0.98 | [-1.66, -0.31] | 12 / 4 | 17 |
| 12m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +0.97 | [+0.16, +1.78] | 6 / 10 | 17 |
| 24m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +3.90 | [+2.35, +5.21] | 3 / 4 | 8 |
| 24m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | -0.78 | [-1.87, +0.50] | 5 / 2 | 8 |
| 24m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +4.11 | [+2.52, +5.49] | 3 / 4 | 8 |
| 24m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +2.58 | [+1.05, +3.90] | 3 / 4 | 8 |
| 24m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | -2.10 | [-3.12, -0.92] | 6 / 1 | 8 |
| 24m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +2.79 | [+1.23, +4.20] | 3 / 4 | 8 |

### Long-history extras (VFINX, VTSMX, ^SP500TR, ^GSPC), origins up to 2008-12

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 512 | 77 | 69 | 41 | 13 / 18 | 39 | 12.53 | 13.2 | +3.8 | 64 | 86 | 70 |
| 12m | TimesFM 3.0, weekly closes | 512 | 77 | 67 | 39 | 13 / 20 | 38 | 12.69 | 13.7 | +4.4 | 59 | 81 | 70 |
| 12m | Random walk + historical drift (lognormal) | 512 | 77 | 84 | 56 | 12 / 4 | 54 | 11.97 | 12.6 | +5.3 | 68 | 87 | 70 |
| 12m | Zero-drift persistence (lognormal) | 512 | 77 | 76 | 47 | 8 / 16 | 51 | 12.57 | 15.0 | +0.0 | n/a | n/a | 70 |
| 12m | Empirical past h-month returns | 512 | 77 | 81 | 55 | 12 / 7 | 49 | 12.16 | 12.6 | +7.7 | 68 | 88 | 70 |
| 24m | TimesFM 3.0, monthly closes | 512 | 39 | 69 | 44 | 11 / 20 | 59 | 19.44 | 20.7 | +6.5 | 65 | 86 | 74 |
| 24m | TimesFM 3.0, weekly closes | 512 | 39 | 65 | 36 | 13 / 22 | 56 | 19.88 | 21.4 | +9.2 | 58 | 81 | 74 |
| 24m | Random walk + historical drift (lognormal) | 512 | 39 | 79 | 54 | 14 / 7 | 82 | 17.71 | 19.6 | +11.0 | 70 | 87 | 74 |
| 24m | Zero-drift persistence (lognormal) | 512 | 39 | 74 | 45 | 6 / 19 | 73 | 18.78 | 22.4 | +0.0 | n/a | n/a | 74 |
| 24m | Empirical past h-month returns | 512 | 39 | 72 | 51 | 15 / 13 | 73 | 18.46 | 18.9 | +15.2 | 70 | 92 | 74 |

### Long-history extras (VFINX, VTSMX, ^SP500TR, ^GSPC), origins from 2009-01

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 268 | 17 | 62 | 29 | 5 / 32 | 33 | 10.03 | 13.2 | +4.4 | 80 | 93 | 88 |
| 12m | TimesFM 3.0, weekly closes | 268 | 17 | 57 | 31 | 8 / 35 | 31 | 9.61 | 12.3 | +5.4 | 85 | 98 | 88 |
| 12m | Random walk + historical drift (lognormal) | 268 | 17 | 89 | 65 | 5 / 6 | 44 | 8.16 | 9.1 | +9.7 | 88 | 100 | 88 |
| 12m | Zero-drift persistence (lognormal) | 268 | 17 | 75 | 31 | 1 / 24 | 40 | 11.45 | 15.7 | +0.0 | n/a | n/a | 88 |
| 12m | Empirical past h-month returns | 268 | 17 | 87 | 58 | 4 / 9 | 44 | 7.68 | 7.6 | +13.4 | 88 | 100 | 88 |
| 24m | TimesFM 3.0, monthly closes | 252 | 8 | 51 | 28 | 0 / 49 | 50 | 16.77 | 24.1 | +6.4 | 87 | 89 | 98 |
| 24m | TimesFM 3.0, weekly closes | 252 | 8 | 56 | 32 | 0 / 44 | 50 | 15.39 | 22.9 | +8.9 | 96 | 98 | 98 |
| 24m | Random walk + historical drift (lognormal) | 252 | 8 | 93 | 59 | 0 / 7 | 68 | 10.81 | 16.3 | +20.2 | 98 | 100 | 98 |
| 24m | Zero-drift persistence (lognormal) | 252 | 8 | 56 | 25 | 0 / 44 | 56 | 19.54 | 28.3 | +0.0 | n/a | n/a | 98 |
| 24m | Empirical past h-month returns | 252 | 8 | 91 | 57 | 0 / 9 | 73 | 10.08 | 13.7 | +25.0 | 98 | 100 | 98 |

### ^GSPC price index alone, all origins (1933-)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 372 | 93 | 76 | 43 | 6 / 18 | 42 | 11.90 | 13.2 | +2.3 | 64 | 82 | 70 |
| 12m | TimesFM 3.0, weekly closes | 372 | 93 | 69 | 41 | 9 / 22 | 38 | 12.06 | 13.2 | +3.3 | 57 | 78 | 70 |
| 12m | Random walk + historical drift (lognormal) | 372 | 93 | 92 | 64 | 5 / 4 | 57 | 11.31 | 12.1 | +4.1 | 67 | 82 | 70 |
| 12m | Zero-drift persistence (lognormal) | 372 | 93 | 89 | 58 | 3 / 8 | 55 | 11.78 | 13.9 | +0.0 | n/a | n/a | 70 |
| 12m | Empirical past h-month returns | 372 | 93 | 90 | 63 | 5 / 6 | 51 | 11.24 | 11.3 | +6.5 | 68 | 84 | 70 |
| 24m | TimesFM 3.0, monthly closes | 368 | 46 | 73 | 49 | 5 / 22 | 63 | 18.20 | 19.1 | +3.9 | 68 | 82 | 78 |
| 24m | TimesFM 3.0, weekly closes | 368 | 46 | 67 | 40 | 8 / 25 | 55 | 18.33 | 20.1 | +6.3 | 59 | 77 | 78 |
| 24m | Random walk + historical drift (lognormal) | 368 | 46 | 90 | 64 | 4 / 6 | 84 | 15.89 | 16.9 | +8.4 | 73 | 82 | 78 |
| 24m | Zero-drift persistence (lognormal) | 368 | 46 | 86 | 56 | 2 / 12 | 79 | 17.20 | 20.4 | +0.0 | n/a | n/a | 78 |
| 24m | Empirical past h-month returns | 368 | 46 | 85 | 59 | 4 / 11 | 74 | 16.00 | 17.0 | +13.5 | 73 | 89 | 78 |

### Differences, ^GSPC price index alone

| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | non-overlapping origins: A won / lost | eff. windows |
|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +0.59 | [+0.06, +1.17] | 47 / 46 | 93 |
| 12m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | +0.12 | [-0.42, +0.74] | 58 / 35 | 93 |
| 12m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +0.66 | [+0.07, +1.28] | 48 / 45 | 93 |
| 12m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +0.75 | [+0.05, +1.52] | 47 / 46 | 93 |
| 12m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | +0.29 | [-0.48, +1.18] | 54 / 39 | 93 |
| 12m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +0.82 | [+0.10, +1.58] | 46 / 47 | 93 |
| 12m | Random walk + historical drift (lognormal) − Zero-drift persistence (lognormal) | -0.47 | [-0.87, -0.03] | 58 / 35 | 93 |
| 12m | Random walk + historical drift (lognormal) − Empirical past h-month returns | +0.07 | [-0.13, +0.25] | 36 / 57 | 93 |
| 12m | TimesFM 3.0, weekly closes − TimesFM 3.0, monthly closes | +0.16 | [-0.26, +0.60] | 44 / 49 | 93 |
| 24m | TimesFM 3.0, monthly closes − Random walk + historical drift (lognormal) | +2.31 | [+0.89, +3.88] | 21 / 25 | 46 |
| 24m | TimesFM 3.0, monthly closes − Zero-drift persistence (lognormal) | +1.00 | [-0.54, +2.88] | 30 / 16 | 46 |
| 24m | TimesFM 3.0, monthly closes − Empirical past h-month returns | +2.20 | [+0.86, +3.58] | 18 / 28 | 46 |
| 24m | TimesFM 3.0, weekly closes − Random walk + historical drift (lognormal) | +2.43 | [+0.87, +4.16] | 24 / 22 | 46 |
| 24m | TimesFM 3.0, weekly closes − Zero-drift persistence (lognormal) | +1.13 | [-0.59, +3.07] | 26 / 20 | 46 |
| 24m | TimesFM 3.0, weekly closes − Empirical past h-month returns | +2.33 | [+0.62, +4.11] | 24 / 22 | 46 |
| 24m | Random walk + historical drift (lognormal) − Zero-drift persistence (lognormal) | -1.31 | [-2.43, -0.14] | 32 / 14 | 46 |
| 24m | Random walk + historical drift (lognormal) − Empirical past h-month returns | -0.11 | [-1.02, +0.61] | 17 / 29 | 46 |
| 24m | TimesFM 3.0, weekly closes − TimesFM 3.0, monthly closes | +0.12 | [-1.02, +1.28] | 24 / 22 | 46 |

### Drawdown 2000-02 (target date 2001-01..2002-12); equity series incl. extras (JNJ, MSFT, PG, SPY, VFINX, VTSMX, ^GSPC, ^SP500TR)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 64 | 2 | 64 | 38 | 34 / 2 | 63 | 19.27 | 24.7 | +6.4 | 34 | 81 | 28 |
| 12m | TimesFM 3.0, weekly closes | 64 | 2 | 70 | 36 | 28 / 2 | 52 | 17.64 | 21.1 | +6.9 | 38 | 81 | 28 |
| 12m | Random walk + historical drift (lognormal) | 64 | 2 | 39 | 19 | 59 / 2 | 50 | 23.94 | 31.2 | +15.0 | 28 | 100 | 28 |
| 12m | Zero-drift persistence (lognormal) | 64 | 2 | 61 | 31 | 34 / 5 | 46 | 14.92 | 18.1 | +0.0 | n/a | n/a | 28 |
| 12m | Empirical past h-month returns | 64 | 2 | 31 | 19 | 66 / 3 | 46 | 25.65 | 32.9 | +17.7 | 28 | 100 | 28 |
| 24m | TimesFM 3.0, monthly closes | 64 | 1 | 47 | 23 | 52 / 2 | 72 | 31.73 | 38.5 | +17.3 | 25 | 88 | 19 |
| 24m | TimesFM 3.0, weekly closes | 64 | 1 | 47 | 20 | 52 / 2 | 72 | 31.39 | 41.4 | +19.1 | 23 | 89 | 19 |
| 24m | Random walk + historical drift (lognormal) | 64 | 1 | 25 | 8 | 75 / 0 | 79 | 47.98 | 55.0 | +37.4 | 19 | 100 | 19 |
| 24m | Zero-drift persistence (lognormal) | 64 | 1 | 66 | 30 | 30 / 5 | 64 | 21.21 | 22.3 | +0.0 | n/a | n/a | 19 |
| 24m | Empirical past h-month returns | 64 | 1 | 23 | 8 | 77 / 0 | 62 | 50.84 | 56.8 | +40.6 | 19 | 100 | 19 |

### Drawdown 2008 (target date 2008-09..2009-06); equity series incl. extras (EFA, IWM, JNJ, MSFT, PG, QQQ, SPY, VFINX, VTI, VTSMX, ^GSPC, ^SP500TR)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 48 | 1 | 23 | 10 | 77 / 0 | 36 | 32.47 | 36.4 | +6.3 | 12 | 88 | 4 |
| 12m | TimesFM 3.0, weekly closes | 48 | 1 | 10 | 6 | 90 / 0 | 34 | 34.79 | 36.4 | +7.9 | 6 | 98 | 4 |
| 12m | Random walk + historical drift (lognormal) | 48 | 1 | 23 | 6 | 77 / 0 | 47 | 35.77 | 38.2 | +10.6 | 12 | 92 | 4 |
| 12m | Zero-drift persistence (lognormal) | 48 | 1 | 29 | 12 | 71 / 0 | 43 | 27.28 | 27.2 | +0.0 | n/a | n/a | 4 |
| 12m | Empirical past h-month returns | 48 | 1 | 23 | 8 | 77 / 0 | 47 | 37.27 | 39.4 | +13.0 | 4 | 100 | 4 |
| 24m | TimesFM 3.0, monthly closes | 48 | 1 | 40 | 23 | 60 / 0 | 50 | 33.25 | 39.4 | +5.6 | 12 | 88 | 8 |
| 24m | TimesFM 3.0, weekly closes | 48 | 1 | 25 | 10 | 75 / 0 | 38 | 34.65 | 36.7 | +10.9 | 10 | 98 | 8 |
| 24m | Random walk + historical drift (lognormal) | 48 | 1 | 31 | 8 | 69 / 0 | 75 | 42.17 | 52.0 | +23.6 | 17 | 92 | 8 |
| 24m | Zero-drift persistence (lognormal) | 48 | 1 | 50 | 40 | 50 / 0 | 62 | 25.87 | 33.2 | +0.0 | n/a | n/a | 8 |
| 24m | Empirical past h-month returns | 48 | 1 | 35 | 12 | 65 / 0 | 80 | 44.74 | 59.4 | +27.2 | 10 | 98 | 8 |

### Drawdown 2022 (target date 2022-03..2022-12); equity series incl. extras (EFA, IWM, JNJ, MSFT, PG, QQQ, SPY, VEA, VFINX, VOO, VTI, VTSMX, ^GSPC, ^NSEI, ^SP500TR)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | TimesFM 3.0, monthly closes | 60 | 1 | 45 | 27 | 53 / 2 | 32 | 14.46 | 19.5 | +4.7 | 35 | 95 | 33 |
| 12m | TimesFM 3.0, weekly closes | 60 | 1 | 47 | 20 | 53 / 0 | 30 | 15.15 | 18.3 | +4.9 | 42 | 82 | 33 |
| 12m | Random walk + historical drift (lognormal) | 60 | 1 | 48 | 35 | 52 / 0 | 50 | 16.21 | 21.8 | +10.3 | 33 | 100 | 33 |
| 12m | Zero-drift persistence (lognormal) | 60 | 1 | 78 | 27 | 22 / 0 | 48 | 11.47 | 15.5 | +0.0 | n/a | n/a | 33 |
| 12m | Empirical past h-month returns | 60 | 1 | 48 | 32 | 52 / 0 | 43 | 16.93 | 24.8 | +13.5 | 33 | 100 | 33 |
| 24m | TimesFM 3.0, monthly closes | 60 | 1 | 70 | 52 | 0 / 30 | 54 | 13.57 | 11.1 | +10.3 | 85 | 98 | 87 |
| 24m | TimesFM 3.0, weekly closes | 60 | 1 | 67 | 50 | 0 / 33 | 40 | 11.78 | 11.6 | +9.7 | 90 | 93 | 87 |
| 24m | Random walk + historical drift (lognormal) | 60 | 1 | 82 | 58 | 0 / 18 | 72 | 15.30 | 16.2 | +19.5 | 87 | 100 | 87 |
| 24m | Zero-drift persistence (lognormal) | 60 | 1 | 75 | 55 | 0 / 25 | 69 | 19.35 | 16.8 | +0.0 | n/a | n/a | 87 |
| 24m | Empirical past h-month returns | 60 | 1 | 75 | 40 | 3 / 22 | 70 | 14.90 | 17.5 | +24.8 | 87 | 100 | 87 |

### Single-series extra: CAPE regression vs baselines on VFINX (S&P 500 only)

| h | method | n | eff. windows | in 10-90 % | in 25-75 % | below q10 / above q90 % | median 10-90 width (pts) | CRPS | median abs err % | median call % | dir hit % | up calls % | base rate up % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 12m | CAPE regression (S&P 500 only) | 155 | 39 | 81 | 46 | 5 / 15 | 47 | 11.09 | 13.4 | +1.9 | 77 | 81 | 82 |
| 12m | Random walk + historical drift (lognormal) | 155 | 39 | 82 | 57 | 14 / 5 | 45 | 9.80 | 9.3 | +11.5 | 82 | 100 | 82 |
| 12m | Zero-drift persistence (lognormal) | 155 | 39 | 68 | 30 | 6 / 26 | 40 | 12.34 | 15.8 | +0.0 | n/a | n/a | 82 |
| 12m | Empirical past h-month returns | 155 | 39 | 77 | 50 | 13 / 10 | 42 | 9.75 | 9.9 | +14.1 | 82 | 100 | 82 |
| 24m | CAPE regression (S&P 500 only) | 155 | 20 | 74 | 42 | 4 / 23 | 65 | 16.99 | 21.9 | +4.4 | 84 | 83 | 88 |
| 24m | Random walk + historical drift (lognormal) | 155 | 20 | 81 | 53 | 12 / 7 | 71 | 14.06 | 17.8 | +24.3 | 88 | 100 | 88 |
| 24m | Zero-drift persistence (lognormal) | 155 | 20 | 56 | 25 | 5 / 39 | 57 | 20.32 | 26.8 | +0.0 | n/a | n/a | 88 |
| 24m | Empirical past h-month returns | 155 | 20 | 70 | 47 | 14 / 15 | 62 | 14.15 | 15.8 | +25.6 | 88 | 100 | 88 |

### Differences, CAPE extra

| h | A minus B (CRPS; negative = A better) | mean diff | 90 % block-bootstrap CI | non-overlapping origins: A won / lost | eff. windows |
|---|---|---|---|---|---|
| 12m | CAPE regression (S&P 500 only) − Random walk + historical drift (lognormal) | +1.29 | [-0.51, +3.07] | 13 / 25 | 39 |
| 12m | CAPE regression (S&P 500 only) − Zero-drift persistence (lognormal) | -1.25 | [-1.87, -0.63] | 25 / 13 | 39 |
| 12m | CAPE regression (S&P 500 only) − Empirical past h-month returns | +1.34 | [-0.59, +3.22] | 14 / 24 | 39 |
| 24m | CAPE regression (S&P 500 only) − Random walk + historical drift (lognormal) | +2.93 | [-1.76, +7.47] | 5 / 14 | 20 |
| 24m | CAPE regression (S&P 500 only) − Zero-drift persistence (lognormal) | -3.33 | [-4.63, -1.92] | 15 / 4 | 20 |
| 24m | CAPE regression (S&P 500 only) − Empirical past h-month returns | +2.84 | [-2.09, +7.33] | 5 / 14 | 20 |

CAPE slope (log forward return on log CAPE) across origins: 12m -0.18..-0.10; 24m -0.34..-0.20

### Ranges from the latest close (total return: dividends reinvested)

| fund | latest close | h | method (history used) | 10 % | 25 % | 50 % | 75 % | 90 % | 10-90 as % | 10-90 as price |
|---|---|---|---|---|---|---|---|---|---|---|
| VTI | 340.02 (2026-11-20) | 12m | RW + drift (VTI 2001-06..2026-10) | -10% | -1% | +10% | +22% | +33% | -10% .. +33% | 306 .. 454 |
| VTI | 340.02 (2026-11-20) | 24m | RW + drift (VTI 2001-06..2026-10) | -9% | +4% | +20% | +39% | +59% | -9% .. +59% | 309 .. 540 |
| VTI | 340.02 (2026-11-20) | 12m | Zero drift (VTI 2001-06..2026-10) | -18% | -10% | +0% | +11% | +22% | -18% .. +22% | 279 .. 414 |
| VTI | 340.02 (2026-11-20) | 24m | Zero drift (VTI 2001-06..2026-10) | -24% | -14% | +0% | +16% | +32% | -24% .. +32% | 257 .. 449 |
| VTI | 340.02 (2026-11-20) | 12m | Empirical (VTI 2001-06..2026-10) | -11% | +4% | +14% | +20% | +29% | -11% .. +29% | 303 .. 438 |
| VTI | 340.02 (2026-11-20) | 24m | Empirical (VTI 2001-06..2026-10) | -2% | +12% | +25% | +40% | +52% | -2% .. +52% | 333 .. 515 |
| VTI | 340.02 (2026-11-20) | 12m | RW + drift (VTSMX 1992-04..2026-10) | -9% | -0% | +11% | +23% | +34% | -9% .. +34% | 310 .. 457 |
| VTI | 340.02 (2026-11-20) | 24m | RW + drift (VTSMX 1992-04..2026-10) | -7% | +6% | +22% | +41% | +61% | -7% .. +61% | 316 .. 548 |
| VTI | 340.02 (2026-11-20) | 12m | Zero drift (VTSMX 1992-04..2026-10) | -18% | -10% | +0% | +11% | +21% | -18% .. +21% | 280 .. 413 |
| VTI | 340.02 (2026-11-20) | 24m | Zero drift (VTSMX 1992-04..2026-10) | -24% | -13% | +0% | +16% | +32% | -24% .. +32% | 258 .. 447 |
| VTI | 340.02 (2026-11-20) | 12m | Empirical (VTSMX 1992-04..2026-10) | -11% | +4% | +14% | +21% | +30% | -11% .. +30% | 303 .. 442 |
| VTI | 340.02 (2026-11-20) | 24m | Empirical (VTSMX 1992-04..2026-10) | -15% | +11% | +27% | +44% | +55% | -15% .. +55% | 291 .. 526 |
| VTI | 340.02 (2026-11-20) | 12m | TimesFM monthly (VTI, 306 pts) | -8% | +3% | +13% | +22% | +30% | -8% .. +30% | 314 .. 440 |
| VTI | 340.02 (2026-11-20) | 24m | TimesFM monthly (VTI, 306 pts) | -8% | +6% | +21% | +33% | +44% | -8% .. +44% | 313 .. 489 |
| VOO | 635.54 (2026-11-20) | 12m | RW + drift (VOO 2010-09..2026-10) | -4% | +4% | +14% | +26% | +37% | -4% .. +37% | 608 .. 870 |
| VOO | 635.54 (2026-11-20) | 24m | RW + drift (VOO 2010-09..2026-10) | +2% | +15% | +31% | +50% | +69% | +2% .. +69% | 647 .. 1073 |
| VOO | 635.54 (2026-11-20) | 12m | Zero drift (VOO 2010-09..2026-10) | -16% | -9% | +0% | +10% | +20% | -16% .. +20% | 531 .. 760 |
| VOO | 635.54 (2026-11-20) | 24m | Zero drift (VOO 2010-09..2026-10) | -22% | -12% | +0% | +14% | +29% | -22% .. +29% | 493 .. 819 |
| VOO | 635.54 (2026-11-20) | 12m | Empirical (VOO 2010-09..2026-10) | -0% | +7% | +16% | +22% | +30% | -0% .. +30% | 635 .. 826 |
| VOO | 635.54 (2026-11-20) | 24m | Empirical (VOO 2010-09..2026-10) | +11% | +19% | +32% | +45% | +52% | +11% .. +52% | 704 .. 969 |
| VOO | 635.54 (2026-11-20) | 12m | RW + drift (VFINX 1980-01..2026-10) | -9% | +0% | +11% | +23% | +35% | -9% .. +35% | 581 .. 861 |
| VOO | 635.54 (2026-11-20) | 24m | RW + drift (VFINX 1980-01..2026-10) | -6% | +7% | +24% | +43% | +63% | -6% .. +63% | 596 .. 1039 |
| VOO | 635.54 (2026-11-20) | 12m | Zero drift (VFINX 1980-01..2026-10) | -18% | -10% | +0% | +11% | +22% | -18% .. +22% | 522 .. 774 |
| VOO | 635.54 (2026-11-20) | 24m | Zero drift (VFINX 1980-01..2026-10) | -24% | -14% | +0% | +16% | +32% | -24% .. +32% | 481 .. 839 |
| VOO | 635.54 (2026-11-20) | 12m | Empirical (VFINX 1980-01..2026-10) | -9% | +5% | +14% | +22% | +30% | -9% .. +30% | 576 .. 829 |
| VOO | 635.54 (2026-11-20) | 24m | Empirical (VFINX 1980-01..2026-10) | -5% | +14% | +26% | +42% | +54% | -5% .. +54% | 605 .. 981 |
| VOO | 635.54 (2026-11-20) | 12m | TimesFM monthly (VOO, 195 pts) | -6% | +4% | +13% | +22% | +29% | -6% .. +29% | 595 .. 819 |
| VOO | 635.54 (2026-11-20) | 24m | TimesFM monthly (VOO, 195 pts) | -4% | +9% | +22% | +34% | +44% | -4% .. +44% | 608 .. 918 |
