# 0036 — A hidden label can scroll the whole screen

**What happened (2026-12-25, P5 UI refresh).** The owner reported two bugs: a large blank area
below the Desk's news ticker, and the top bar scrolling out of view after a click on the
attention flag. Earlier passes had checked every page for overflow and found none, because they
looked at `<main>`, the box that is meant to scroll.

Both had one cause. `<main>` scrolled but had no `position`, so the screen-reader-only labels
inside it (absolutely placed, one pixel each) were laid out against the document instead. A
label 4,700 px down the Desk made the document 4,700 px taller than the screen. The flag is a
link to `#attention`: the browser scrolled that taller document as well as `<main>`.

**Rules.**
- A box that scrolls is `relative`. So is any nested scroll area in a page.
- The shell clips (`overflow-clip`, not `hidden`): hidden overflow still scrolls when a link or
  focus asks for it.
- The overflow check measures `document.documentElement.scrollHeight` against the window on
  every page, not only the box that is expected to scroll, and clicks every in-page link.
- When two reports sound different, measure once before fixing twice.
