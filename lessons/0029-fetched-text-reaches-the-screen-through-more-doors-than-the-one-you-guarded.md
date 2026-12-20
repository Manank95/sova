# 0029 — Fetched text reaches the screen through more doors than the one you guarded

**What happened (2026-12-20, P5 M2).** The intelligence views put headlines, model-written
titles and report bodies on screen. The builders guarded the obvious door (no raw HTML, a
visible flag on the news row). The fresh-context reviews found the others:

1. *A safety flag tied to state.* `needs_human_review` was computed as "flagged AND triaged".
   Duplicate copies and events seen under a plan delay are "not triaged", so 3 of 19 stored
   flagged copies were shown bare, and search hits had no flag field at all.
2. *Autolinks.* The Markdown viewer dropped raw HTML and `javascript:` links, but a bare
   `www.…` inside a quoted headline became a live third-party link.
3. *Direction marks.* A right-to-left override character in a theme title reversed our own
   sentence beside it.
4. *Unbroken strings.* One 900-character headline made a whole page scroll sideways.
5. *A merge that moved money out of a cap.* Merging theme A into B left A's open calls under
   A's id; their exposure then counted toward no theme, and the button's result did not say so.
6. *A list that moved under the reader.* The news stream refetched on window focus, replacing
   rows with no notice.

Also: an index built for a filter was never used because the parameter was bound as a float
against a numeric column; a "paired" interval was printed for n = 1.

**Rule.**
- A flag that says "do not trust this text" is a property of the text. Compute it from the
  stored fact alone and attach it to every payload that carries that text, including search,
  tickers, chains and feeds. Put it in the accessible name of the control that opens the text.
- Treat every renderer as a door: links (render live only for same-site paths), autolinks,
  images, direction (`<bdi>` around untrusted inline text), length (`overflow-wrap: anywhere`),
  size (do not parse megabytes). Test with hostile strings through canned responses.
- Before exposing a CLI action as a button, ask what it leaves behind and whether that changes
  a risk number. Refuse or say so; "same as the CLI" is not a safety argument.
- A list someone is reading changes only when they ask. Announce new rows; do not swap them in.
- When adding an index for a query, assert the plan uses it with the query's real parameters.
- Do not print an interval for a sample too small to have one.
