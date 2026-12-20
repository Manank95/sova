# 0027 — A feed read behind its cursor must count only what is ahead, and "shared" is not "unscoped"

**What happened (2026-12-20, P5 M0).** The activity feed (`/api/v1/activity`) re-reads ten
minutes behind the reader's cursor, because a long job commits rows stamped at its start after
the cursor has passed them (lessons/0013). The first version applied the page `limit` to the
whole read. With a busy overlap window the cut fell before the cursor: `next_cursor` came back
unchanged, which the contract defines as "nothing is newer", and 156 newer items were never
delivered. The dashboard's limit (200) happened to be above the densest window (59), so every
manual check passed; the fresh-context verifier found it with `limit=58`.

The same review found the feed unscoped: decisions, orders and fills were filtered by the
caller's *section* but not by the *portfolios* they may read, and a decision's free-text
`reason` ("1000 USD notional … buy 3.28 % of bucket") went to viewers whose amounts are hidden.
Events, themes and calls are deliberately global; trading rows are not.

**Rule.**
- When a read overlaps the cursor, the overlap is returned whole and the limit counts only
  items ahead of the cursor. Test paging with `limit=1` to the end: the cursor must move on
  every page that is not the last.
- A cursor value the API cannot parse is an error (400), never "no cursor". Emit cursors
  without characters that URL decoding changes (`Z`, not `+00:00`).
- "Latest N" reads order newest-first before limiting; "after a cursor" reads order oldest-first.
- Every query over decisions, orders, fills, lots or positions takes the caller's portfolio ids;
  an empty set returns nothing. Sections say what kind of thing a person may see, grants say whose.
- Free text written for the owner (reasons, notes, error details) is an amount channel. For a
  hide-amounts viewer send structured fields or nothing.
- Hide-amounts keeps numbers off the screen; it is not secrecy. Percentages plus one known
  absolute figure give the rest back. Say so where the switch is offered.
