# 0037 — A library that hides errors makes an outage look like an answer

**What happened (2026-12-30, manual account).** The first version of live quotes had a backup source
and tests for it, and the backup could never run. yfinance swallows a connection error and returns an
empty result, the same one it gives for a ticker that does not exist, so an outage was read as "check
the ticker symbol". The tests missed it because their stand-in raised an error, which the real library
does not. A review that cut the network found it.

The same review found a second trade hiding in a retry. The order route asked for a price before it
looked up the Idempotency-Key. If the first answer was lost and the price source then failed, the
retry was refused as "nothing was traded", the page dropped the key, and the next press bought again.

**Rules.**
- Before writing a stand-in for a library, make the real one fail (no network, a bad answer, a wrong
  name) and copy what it does. Ask it to raise if it can (`raise_errors=True`).
- A handler that needs an outside source looks up the key first (`controls.replayed`).
- The client drops a key only on a success or on a refusal given after that lookup. No answer, a 5xx
  or an expired login says nothing about the request before it.
- A name with no stored bars cannot go in the main book: `daily_pnl` fails closed on it, and that
  check guards every strategy. That is why the manual account is a separate portfolio.
