**Swarm scope must be a deliberate instrument universe, not a side effect of entity links — the first live swarms on a Fed hike, a BoJ hike and a sanctions bill all abstained with "no instruments in scope".**

- Context: first live Bedrock swarms (2026-09-19). Triage correctly queued the
  week's real macro events (importance 0.6–0.75), but every chain-of-events
  role returned zero candidates. Its reasoning was sound: the pack listed only
  instruments linked to entities on the event, and macro headlines link to
  "Federal Reserve"/"United States", which own no instruments.
- Lesson: an agent that follows its skill literally will (rightly) refuse to
  target symbols it was not offered. Empty output from a well-behaved agent
  is usually a context problem, not a model problem — read the role's
  `weakest_link`/notes before touching prompts. Also: analysts wrote edges to
  "JPY", "DXY", "Emerging Markets" that the resolver dropped as unresolved,
  so the graph silently lost the most useful macro links.
- Apply: `_scope_instruments` = entity-linked ∪ triage `affected_symbols` ∪ the
  macro proxy universe (ETF/index/future/forex/crypto, always), capped at 60;
  the pack lists a graph vocabulary and `resolve()` honours seed aliases. Grow
  the universe from the "triage suggested symbols outside the universe" note,
  not ad hoc. Run `make swarm-smoke` after any change to the pack.
