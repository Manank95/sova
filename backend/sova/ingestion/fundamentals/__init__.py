"""Company fundamentals (snapshot per day) for the long-term strategies.

`yfinance_fundamentals.fetch_fundamentals()` is the only entry point strategies
use; `models.FundamentalsSnapshot` (defined in `sova.models.fundamentals`) is the per-day DB
cache (migration 0005);
`universe.py` parses the niftyindices.com constituent CSVs (untrusted input)."""
