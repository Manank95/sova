"""Fetch ~2y of SPY daily bars with yfinance into a CSV the spike can load offline.
Runs in the scratch venv on the host (no project DB touched)."""
import sys, time
import yfinance as yf

sym = sys.argv[1] if len(sys.argv) > 1 else "SPY"
out = sys.argv[2] if len(sys.argv) > 2 else f"/tmp/nt-spike/data/{sym}_1d.csv"
t0 = time.time()
df = yf.Ticker(sym).history(period="2y", interval="1d", auto_adjust=False, actions=False)
df.index.name = "ts"
df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
df.to_csv(out)
print(f"{sym}: {len(df)} bars {df.index[0].date()} -> {df.index[-1].date()} tz={df.index.tz} in {time.time()-t0:.1f}s -> {out}")
print(df.tail(3))
