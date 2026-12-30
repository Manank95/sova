# P5 dashboard: UI refresh (2026-12-25)

The owner's review of the finished P5 dashboard: it does not feel professional or intuitive.
This file is the contract for the refresh. It replaces the visual parts of
`p5-dashboard-plan.md` §3 (weight budget), §6.1, §6.7 and §7; the API, the access rules and the
safety rules (untrusted text, guarded actions, hide-amounts) are unchanged.

## Direction

- **Product.** One person's paper-trading desk: what the book did, why, and what needs a decision.
- **Character.** Exact, quiet, squared. An instrument, not a marketing page.
- **Look.** Square corners and hairlines (after ui-sdk.dev), neutral greys, white as the primary
  button, one blue for data, amber only for "look here". Green and red only for gain and loss.
- **Where the richness goes.** Into the data: the equity chart, the globe, the graph, the
  allocation picture. The chrome stays quiet.
- **Signature.** The accuracy bar: every forecaster is drawn against a coin flip.

## Rules for every page

1. **Say less at once.** The first screen answers the page's one question. Second-order facts go
   behind a row expander, a tab, `Disclosure`, `Help` or the drawer. A table has at most 6-7
   columns; a cell has at most two lines. Nothing is lost: what leaves the first view must be
   reachable in one click.
2. **Plain words.** No Brier, effective, null, triage, swarm, ledger numbers (B52), table names
   or file names in the first view. `glossary.ts` holds the wording and `Term` / column `help`
   explains it. Exact figures live in tooltips and details. Names such as `call_follower` are
   shown as the strategy's readable name first, with the key as a quiet second line.
3. **One header.** `PageHeader` (title, one-sentence lead, crumbs, meta, actions). Sections are
   `Panel`s with sentence-case titles. Table headers are plain words, aligned with their column.
4. **Kit only.** No native select, date, checkbox, radio, range or `<details>`. Use
   `SelectField`, `DateField`, `Checkbox`, `OptionCards`, `RangeField`, `Disclosure`, `Segmented`.
   No page draws its own tag, card or bar if the kit has one. The kit (`src/ui`) is shared: extend
   it only by adding a file or an optional prop.
5. **Fill the width.** No half-empty rows. Tiles share a row (`TileRow`), panels sit on a
   12-column grid. Text keeps a readable measure inside a full-width layout.
6. **Spacing.** `gap-gap` between panels, `p-pad` inside. Multiples of 4. Between groups at least
   twice the space inside a group.
7. **Tags** are `Badge` / `Count` (text centred, padding follows the corner setting). At most
   two tags per row.
8. **Charts.** Pick by the shape of the data: trend = line or area, comparison = `BarList`, share
   = `StackedBar` or `Donut` (up to six parts), one goal = a meter. One accent; other series in
   grey unless colour tells them apart. Few grid lines, few labels, a title that says what it
   shows. Every chart has an accessible label and a hover readout.
9. **Motion.** Only `--animate-*` tokens, named transitions and `ui/motion.tsx`, under 300 ms,
   ease-out; leaving is quicker than arriving. `ui/motion.tsx` holds the four that answer a
   change: `Glide` (the highlight of a segmented control, tabs or a menu), `Rolling` (headline
   figures only), `Live` (a table cell's tint, 700 ms, `live` on a column), `useLeaving` (a decided
   item folds away). A button that waits uses `state`, keeps its size and keeps the focus. Page
   content rises in once (`animate-rise-in`). Nothing loops except live status and nothing
   animates from the keyboard. `prefers-reduced-motion` is already handled globally.
10. **States.** Loading (skeleton in the final shape), empty (what will appear and when), error
    (what failed and how to retry) exist for every panel.
11. **Scrolling.** Only `<main>` scrolls. A nested scroll area needs a reason and `relative`, so a
    visually hidden label inside it cannot stretch the document.
12. **Phone** (390 px) and keyboard keep working; focus is visible.

## Sources used

Method from `heydamir/unslop` (audit, passes), `jakubkrehel/skills` (layout, grouping),
`emilkowalski/skills` (motion), `addyosmani/agent-skills` (frontend), `lieflat-charts` (chart
choice), looks from ui-sdk.dev, Once UI and OpenBB. Ideas only, no code copied:
`lieflat-charts` is PolyForm Noncommercial. None of the skills is installed.

## Weight

The owner: "we could be generous". First load of the Desk may reach 350 KB of JavaScript (gzip)
and 120 KB of fonts; heavy screens stay in their own chunks.
