**A market-data provider's defaults are decisions you made without noticing: Alpaca's `adjustment=raw` printed SOXX's 3-for-1 split as a −71 % day, and its venue-only crypto volume made the ADV check refuse every exit for 25 days.**

- Context (splits): `sova bars-audit` on 2026-11-06 found four unadjusted splits in the 1d
  bars — SOXX −71 % and ITA −68 % (2026-11-05), KLAC −89 % (06-12), CRWD −75 % (07-02).
  Every feature a strategy reads for SOXX (ATR, SMA distance, breakout) was broken on
  the day after the split, and any scorer or momentum lookback crossing a split date saw a
  crash that never happened.
- Context (volume): `crypto_momentum` tried to close ETH-USD and SOL-USD every four hours
  from 2026-10-12 to 2026-11-06 (66 decisions) and the risk engine rejected each one on
  `liquidity`: Alpaca reports its own venue's crypto volume (13–28 ETH a day), so a 1.09 ETH
  sell was "6 % of ADV" against a 5 % cap. A safety check meant to keep an *entry* from
  being larger than the market absorbs trapped an *exit* — the opposite of risk reduction.
- Lesson: read the adapter's request parameters and the meaning of each returned field
  before building a check or a feature on it. "Volume" is not one thing across venues;
  "close" is not one thing across adjustment modes. And a risk check that can block a
  closing trade needs an explicit reason to exist on the exit side; most do not.
- Apply: Alpaca stock bars use `adjustment=split` (closes stay unadjusted for dividends,
  on purpose); re-pull history with `sova bars <symbol> --days 400` after any split and run
  `sova bars-audit` (close-to-close jumps > 35 %) after bar backfills — volatility indices and
  3x ETFs will show up for real, which is fine. `_check_liquidity` passes closing trades with
  the note "ADV limit applies to entries only". Open: crypto entries still size against venue
  volume (ledger B47) — use a notional cap or an exchange-wide volume source.
