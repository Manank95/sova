# ADR-0005: Live trading is hard-gated

**Status:** accepted (2026-08-15) — gate CLOSED

Paper trading and backtesting are the only execution modes. The gate is
structural, layered, and has no bypass flag:

1. `orders.mode` DB CHECK constraint permits only `'paper'`.
2. `assert_paper_mode()` raises `LiveTradingLockedError` in every broker
   adapter; no live adapter exists in the codebase.
3. The risk engine raises (does not score) on any non-paper proposal.
4. `FINCLAUDE_EXECUTION_MODE` is documentation, not a switch — changing it
   routes nothing to a live venue.

Opening the gate is a future phase requiring: explicit owner approval in that
session, a new migration relaxing the CHECK, reviewed live adapters, kill
switches, and runbooks. Until then, any code path that would trade real money
is a bug by definition.
