# P5 — dashboard, chat, memory, self-improvement: detailed plan

*Look and layout since 2026-12-25: docs/design/p5-ui-refresh.md; where the two differ, that one wins.*

*Written 2026-12-13, revised 2026-12-20 after the owner's review (§13 lists what changed). Not started; P5 still needs the owner's go (standing pause
point). Expands the high-level P5 plan; obeys the seams in `docs/design/deployment-shapes.md`.*

## 1. What P5 is for

Sova today is a paper multi-strategy fund run from a CLI: eight strategies on a 100k USD book,
an intelligence pass three times a day, 1,013 registered predictions, 50 themes, 28 worker jobs.
Every judgment the owner has to make in the next two months (does the research swarm have an
edge, does each strategy, per-agent P&L) is currently a CLI command and a Markdown file.

P5 turns that into one screen a fund manager opens each morning and answers, in this order and
without clicking: **is anything broken or halted → what did the book do and why → where is the
risk → what is the intelligence saying → are the sources of calls any good → what is waiting on
me.** Then it adds the three things that make the system improve: a conversational agent over
the ledger, owner memory, and the staged self-improvement loop.

End state after P5: the owner runs Sova from the dashboard and chat; the CLI stays for setup,
promotion and anything hard-gated. Family members exist as users with per-person section
toggles, previewable by the owner; their actual logins arrive in P6 with hosting.

## 2. Owner decisions (2026-12-13)

| Topic | Decision |
|---|---|
| Family access | Roles and the identity-scoped API are built in P5; real logins and hosting in P6. Loopback and $0 stay. |
| Visibility | Per-person section toggles plus a "hide amounts, show % only" switch. 2026-12-20: the long-term restriction is on what costs money — chat, agents / skills, intelligence — so those are plan entitlements with quotas (§4); controls, operations, review and access admin stay admin-only. |
| UI actions | Review actions (memories, skill versions, theme merges) and fund controls (pause / resume, flatten, allocation target within bounds), each with a confirm dialog and a recorded reason. 2026-12-20: risk limits and allocation min/max bounds are also editable through the API by an admin (§5, guarded). Promotion and order entry are never in the API. |
| Device | Desktop first, dense; phone gets a stacked monitoring digest of the same pages. |
| Theme | Dark "night desk" default, light "day" variant on the same tokens. |
| World map | Heat map plus flows **only where the data is accurate**; see §9 for what the stored data supports. |
| Chat | Does everything (read, propose, launch research) and answers general questions too. 2026-12-20: ACP skipped; native chat is the default and an MCP server exposes the same tools (§8). |
| Look | 2026-12-20: IBM Plex and the night-desk tokens approved; a switcher for font and colour sets (Geist, Once UI-style and others) stays in the product; a theme change such as rounder corners must be a few CSS variables (§7.4). |
| Weight | 2026-12-20: the UI must be fast and light; budgets in §3. |
| Time and money | Local browser time, USD base, native currency per position; §7.3 shows how NSE / BSE paper trades read. |

## 3. Tech stack

Existing and kept: React 19, Vite 7, TypeScript 5.9, Tailwind 4, pnpm; FastAPI, SQLAlchemy 2,
Postgres 17 + pgvector; `sova gateway` serves API and static bundle on one loopback port.
Everything added is open source, bundled, and makes no third-party network request at runtime
(no font CDN, no map tiles, no analytics). Versions are pinned from the registry at install.

| Concern | Choice | Why, and what was not chosen |
|---|---|---|
| Routing | TanStack Router | Typed routes and typed search params: every filter, tab and open drawer lives in the URL, so any view is a link. Not React Router: weaker search-param typing. |
| Server state | TanStack Query | Polling with per-query intervals, cache, background refetch, request dedup. No global store; UI state is URL + component state. |
| Live updates | One activity cursor: an SSE stream that says which topics changed, so the affected queries refetch within a second or two; the same cursor polled every 15 s when the stream is unavailable (§5.1) | The dashboard updates itself after a fill or an agent run; nothing holds server state, so it still runs on a function platform. |
| API types | `openapi-typescript` generated from FastAPI's schema | One source of truth; a backend field rename fails `tsc`. |
| Components | **Both**: a headless behaviour library under our own styled components in `dashboard/src/ui/`; pages import only from `ui/`. Radix primitives to start; UI SDK re-checked at its general release (§3.1) | Accessibility and focus handling are the part worth not writing; the look is the part worth owning, and owning it is what makes a theme change a CSS change. Not shadcn/MUI/Mantine/Ant/Once UI: their look and weight come with them. |
| Tables | TanStack Table + TanStack Virtual | Headless; sorting, grouping, column pinning, virtual rows for the ledger and audit log. Not AG Grid: licence tiers and its own look. |
| Time-series charts | TradingView lightweight-charts (attribution on, as the plan says) | Equity curves, price with fill markers, drawdown. |
| Other charts | Own SVG components on `d3-scale`, `d3-shape`, `d3-hierarchy` | Sparkline, allocation bar, exposure bars, reliability diagram, treemap, countdown. About eight small components; a chart library would be restyled anyway. |
| Graph explorer | sigma.js 4 + graphology (MIT), ForceAtlas2 in a web worker, Louvain communities for colour | The Obsidian-style look out of the box: WebGL, smooth zoom, labels that appear by importance, hover highlights the neighbourhood. graphology also gives the metrics. Not Cytoscape: dated default look. Not cosmos.gl: built for 100k+ points, weak labels and no per-type edge styling; our views are labelled neighbourhoods and theme clusters of hundreds to a few thousand nodes. |
| Map | `d3-geo` + bundled Natural Earth 110m TopoJSON (~100 KB), SVG | Country choropleth and links need no tile server and no external request. Not MapLibre / Leaflet: tiles from a third party. |
| Reports | `react-markdown` + `remark-gfm` + `rehype-sanitize` | Reports quote untrusted headlines (lessons/0002): no raw HTML, links `rel=noopener`, never `dangerouslySetInnerHTML`. |
| Fonts | Self-hosted via `@fontsource`, default set IBM Plex Sans (interface), IBM Plex Sans Condensed (tables), Source Serif 4 (long reports); alternative sets loaded only when chosen (§7.4) | Condensed width buys columns in dense grids; tabular figures from the same family instead of a monospace face; a reading serif for the 20 KB reports. All OFL. |
| Tests | Vitest + Testing Library; Playwright smoke and screenshots | Host is glibc 2.26, so Playwright's Chromium runs in its Docker image, not on the host. |
| Backend additions | Routers per concern under `sova/api/v1/`, Pydantic response models, cursor pagination, one `Principal` dependency, one tool registry shared by REST, chat and MCP | See §5, §8. |

**Weight budget** (checked in CI by a bundle report): first load of the Desk ≤ 180 KB gzipped
JavaScript and ≤ 66 KB of fonts (60 in the first draft; measured at M0: 162 KB and 65.1 KB, the
fonts being the three latin faces the design needs, so the font target was raised once); graph (sigma), map (d3-geo + TopoJSON), charts and the Markdown
viewer are separate chunks loaded with their routes; alternative font sets load on selection; no
animation library; tables virtualised past 100 rows. Targets, to be measured at M0 and adjusted
once with a recorded reason.

### 3.1 The three libraries the owner asked about (checked 2026-12-20)

| | What it is | Verdict |
|---|---|---|
| **UI SDK** (`ui-sdk.dev`, `vercel-labs/ui-sdk`) | Headless behaviours (popup, selection, typeahead, drag and drop, focus, ARIA) with adapters for React and five other frameworks; Apache-2.0; no runtime dependencies; React ≥ 19. No styles and no colour tokens. `0.1.0-beta.26`, no tagged release, README says APIs may change before general availability | The right kind of library and the most likely long-term base, but beta. Start on Radix behind `ui/`; in M0 spike UI SDK for the pieces Radix lacks (command palette, tree, resizable panels, token input, segmented control). Use it there if the spike is clean; move the rest when it reaches a stable release. The wrapper folder makes that a contained change. |
| **Geist** (`vercel.com/geist`) | Vercel's design system. The component package named in the docs (`@vercel/geistcn`) is not on the public npm registry; the fonts are (`geist`, OFL-1.1) | Not installable as components. Use as a reference: Geist Sans / Mono as one font set in the switcher, and its colour scale as one palette. |
| **Once UI** (`once-ui.com`, `@once-ui-system/core` 3.7.1, MIT) | ~100 styled components. Peer dependencies include `next >= 15.5`, `three`, `maplibre-gl`, TipTap | Not adopted: tied to Next.js and heavy, against the light-UI requirement. Its theming idea is adopted: the whole look is switched by attributes on the root element (§7.4). |

The session-start "design system rules" do not apply: Sova is
independent of employer technology by hard constraint 2.

## 4. Access model (built in P5, logins in P6)

- **Principal on every request.** `get_principal()` resolves the caller: `SOVA_API_AUTH=none`
  on loopback → the owner row; `token` → the owner; P6 adds `oidc` behind the same interface.
  No handler reads "the" portfolio; queries are scoped by the principal's grants.
- **Sections** are the unit of permission, enforced on the server by `require(section)` on each
  router, never by hiding things in the browser.

| Section key | Contains | Grantable to family |
|---|---|---|
| `performance` | Desk KPIs, strategy board, equity curves, strategy stats | yes |
| `portfolio` | Allocation, exposure, treemap | yes |
| `positions` | Positions, orders, fills, decisions, audit drawer | yes |
| `calls` | Predictions ledger, scoreboard, calibration | yes |
| `themes` | Themes, watch lists, graph, map | yes |
| `news` | Event stream, ticker, sources | yes |
| `reports` | The strategies' reports, macro-event, weekly review | yes, per report kind |
| `review`, `ops`, `controls`, `access` | Skill and proposal review, jobs / cost / audit log, pause / flatten / allocation / limits, user admin | **no — admin only, not representable in a grant** |

- **Plans: restrictions follow cost** (owner, 2026-12-20). Sections above decide what a person
  may *see*; a plan decides what they may *spend*. The three things that cost money per user or
  per run are the metered capabilities, and subscription tiers are built from them later:

| Capability | Entitlement fields | What it meters |
|---|---|---|
| `chat` | on / off, monthly allowance (USD or tokens), bring-your-own-key allowed, model tier | every chat turn and tool call |
| `agents` | memory on / off, own skills and skill versions, research launches per month | on-demand swarms, macro-event runs, self-improvement reviews |
| `intelligence` | themes / calls / news: live, delayed by N hours, or off; semantic search on / off | read access to the shared engine's output; embedding calls for search |

  `plans` (key, entitlements JSON) and `user_access.plan_key` with per-user overrides;
  `entitled(capability)` and `within_quota(capability)` are API dependencies beside
  `require(section)`; every model call writes a usage record with the user (rule 5). Seeded
  plans: `owner` (everything, unlimited), `family` (no chat, no agents, intelligence live) —
  the owner can switch chat on for one person with an allowance. Paid tiers are not defined in
  P5; the mechanism is.

- **Hide amounts.** A per-user flag. Money fields are a typed `Money` value in response models;
  the serializer drops amounts, quantities and capital for that principal and keeps percentages
  and weights. Redaction happens before the response leaves the server.
- **View as.** The owner can send `X-Sova-View-As: <user_id>`; the API then answers exactly as
  it would for that user (sections, redaction, portfolio grants). The UI shows a persistent
  banner while previewing. This is both the owner's preview and the permission layer's test.
- **Storage.** Existing `users`, `portfolio_grants` (scope `view`). New table `user_access`
  (`user_id`, `sections text[]`, `report_kinds text[]`, `hide_amounts`, `updated_by`,
  `plan_key`, `overrides`, `updated_at`) with a CHECK that admin-only keys cannot appear; new table `plans`. Every change writes `audit_log`.
- **Admin** is the `owner` role today; the name is separate so a second admin is possible in P6.
- **Not in P5:** passwords, sessions, OIDC, invitations, billing, any non-loopback bind.

## 5. API surface (`/api/v1`, JSON, all require a principal)

`/api/v0/*` keeps working until the new dashboard replaces the placeholder, then is removed.
Lists take `limit`, `cursor`, and filters as query params. Mutations (marked ✎) are owner-only,
require `reason` and an `Idempotency-Key`, write `audit_log`, and return the audit row id.
Handlers open a DB session per request and never hold it across a model call.

**Identity and access**
- `GET /me` — principal, sections, `hide_amounts`, view-as state
- `GET /users` · ✎ `POST /users` · ✎ `PATCH /users/{id}/access` — family rows and their toggles

**Desk**
- `GET /desk/summary` — equity, day and total P&L, vs benchmark, deployed %, reserve, counts
- `GET /desk/attention` — repeated risk rejections, stale orders, failed jobs, positions past
  horizon, budget, key expiry, calendar coverage (the doctor's WARN/FAIL set, as data)
- `GET /desk/timeline?date=` — decisions, orders, fills, calls across markets, chronological
- `GET /markets/sessions` — open / closed, next open and close per exchange, armed strategies
- `GET /search?q=&kinds=&mode=text|semantic` — the top search bar (§6.8)
- `GET /activity?after=` · `GET /activity/stream` — live actions (§5.1)

**Strategies**
- `GET /strategies` — the board: status, allocation target / used, P&L, sparkline, last
  decision, next run, agent Brier, flags
- `GET /strategies/{key}` · `/performance?range=` (curve, benchmark, null, drawdown, Sharpe,
  hit rate, turnover, fees) · `/positions` · `/decisions` (with `risk_checks`) · `/orders` ·
  `/calls` · `/config` (current + change history) · `/backtests` · `/spec` (strategy doc)
- ✎ `POST /strategies/{key}/pause` · `/resume` · `/flatten`

**Portfolio**
- `GET /portfolios` · `/portfolios/{id}/summary` · `/equity?range=` · `/positions?group=` ·
  `/exposure?by=strategy|market|currency|theme|instrument` · `/orders` · `/fills` · `/lots`
- `GET /portfolios/{id}/allocations` (target, min, max, tilt, effective) · `/allocations/history`
- ✎ `PUT /portfolios/{id}/allocations/{strategy}` — `target_pct` inside the stored bounds
- ✎✎ `PUT /portfolios/{id}/allocations/{strategy}/bounds` — `min_pct`, `max_pct`, loss / profit limits
- `GET /risk-limits` (global and per portfolio, with change history) · ✎✎ `PUT /risk-limits/{key}`
- `GET /instruments/{symbol}` · `/instruments/{symbol}/bars?interval=&range=` (with fill markers)
- `GET /audit-chain/{kind}/{id}` — document → claim → event → prediction → signal → decision →
  order → fill → lot, from any link in the chain

**Intelligence**
- `GET /events?since=&min_importance=&theme=&symbol=&country=` · `/events/{id}` · `/events/ticker`
- `GET /themes?status=` · `/themes/{id}` (chain, outliers, history links, exposure) ·
  `/themes/{id}/events` · `/themes/{id}/watch` (hit / open / miss) · `/themes/duplicates`
- ✎ `POST /themes/merge`
- `GET /predictions?status=&agent=&symbol=` · `/predictions/{id}`
- `GET /scoreboard?by=agent|strategy&since=` — n, hit rate, Brier, null baselines, net P&L of
  followed calls · `GET /calibration?agent=` — reliability bins
- `GET /graph/neighborhood?type=&id=&hops=&relations=&since=` · `/graph/search?q=`
- `GET /map/events?window=` · `/map/markets?window=` · `/map/links?theme=` (§9)
- `GET /sources` — reliability, last run, last skip, rate budget

**Reports**
- `GET /reports?kind=` (index with dates, sizes) · `GET /reports/{kind}/{date}` — through a
  storage interface (local disk today, object storage later)

**Review (owner)**
- `GET /review/inbox` — everything awaiting a decision, with counts
- `GET /memories` · ✎ `POST /memories` · ✎ `POST /memories/{id}/accept` · `/delete`
- `GET /skills` · `/skills/{key}/versions` · `/skill-versions/{id}` (diff vs active + evidence)
- ✎ `POST /skill-versions/{id}/activate` · `/reject`
- `GET /proposals?kind=param|allocation|action` · ✎ `POST /proposals/{id}/accept` · `/reject`

**Operations (owner)**
- `GET /ops/health` · `/ops/jobs` (last run, status, duration, next fire) · `/ops/jobs/{key}/runs`
- `GET /ops/doctor` · `/ops/cost?range=&by=agent|model|user` · `/ops/budget` · `/ops/agents`
- `GET /ops/data-quality` (bars audit, splits, calendar coverage) · `/ops/audit-log?actor=&action=`

**Chat and research (owner)**
- `GET /chat/sessions` · `POST /chat/sessions` · `GET /chat/sessions/{id}` · `DELETE …`
- `POST /chat/sessions/{id}/messages` — server-sent events: `text`, `tool_call`, `tool_result`,
  `citation`, `proposal`, `usage`, `done` · `POST /chat/sessions/{id}/cancel`
- ✎ `POST /research/runs` (`swarm` on an event, or `macro_event` with text) — enqueues on the
  DB message bus; the worker runs it; the API never imports the scheduler ·
  `GET /research/runs/{id}`

**Admin-guarded (✎✎):** risk limits and allocation bounds. On top of the ✎ rules: the principal
must be a human admin (never an agent, never chat, not in the tool registry or the MCP server),
the request carries the value it expects to replace (so a stale screen cannot overwrite a newer
change), the UI asks for the strategy or limit name to be typed, the response and the audit row
hold old → new, and the Desk shows "limits changed" for 24 h. The `paper_mode` check and the
`orders.mode` DB CHECK (ADR-0005) are not limits and are not editable anywhere.

**Never exposed:** promotion to paper or live, orders for the fund, the owner reserve, credentials,
raw `.env`-derived settings. Amended 2026-12-30 on the owner's request: the owner's own manual
account takes orders (`/api/v1/manual`, docs/operations.md "Manual account"). It is a separate paper
portfolio, owner only, and in no tool registry.

**New tables (one migration):** `user_access`, `plans`, `chat_sessions`, `chat_messages` (each turn also
an `agent_runs` row, as the plan requires), `memories` (kind preference / decision / correction
/ fact; status proposed / active / deleted; provenance), `proposals` (kind, payload, evidence,
status, decided_by), and a `user_id` column on the per-call cost record (metering, rule 5).

### 5.1 Live actions

Both questions have the same answer: one activity feed, and the screen refreshes itself from it.

- **`GET /activity?after=<cursor>&kinds=`** — one ordered stream assembled from rows the worker
  already writes: agent runs (started, step, finished, failed, with cost), swarm roles as child
  runs, messages queued and claimed, predictions registered and scored, decisions (approved or
  rejected with the failing check), orders, fills, order expiry, splits applied, allocation and
  config changes, memory and skill proposals. Each item has a kind, a one-line text, the ids
  that open the audit drawer, and a topic list.
- **`GET /activity/stream`** (SSE) — pushes the same items as they are written. As built in
  M0 the handler re-reads the feed every 2 s in a short session and holds nothing in between
  (no triggers on the trading tables, and it runs unchanged on a function platform); a
  Postgres `NOTIFY` is the later optimisation if 2 s ever matters. Rows a long job commits
  late are caught by re-reading 10 minutes behind the cursor and dropping ids already sent.
  The browser
  invalidates the queries whose topics changed (`portfolio`, `strategy:<key>`, `calls`,
  `themes`, `jobs`, `review`), so positions, P&L and the board update one to two seconds after
  a paper fill with no reload. If the stream drops or the host cannot hold one, the client
  polls the cursor every 15 s; nothing else changes.
- **On screen:** a "Now running" strip on the Desk (the job or swarm in flight, its current
  step, elapsed time, spend so far), the Today timeline fed live, a pulse on a strategy row when
  it decides, and an Activity panel in Operations with filters. Family members receive only the
  kinds their sections allow.
- The stream is read-only and carries no model output beyond the one-line summary; untrusted
  headline text in it is escaped like everywhere else.

## 6. Information architecture

One shell, nine destinations, one universal drawer. Anything on the Desk is at most one click
from its full detail; detail opens in a drawer over the current page instead of navigating away.

```
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│ sova  PAPER │ NYSE closed 6h12 · NSE open 2h40 · Crypto 24/7 │ ⌘K search │ ●worker  $0.21/3 │ 3 ⚑ │ ☾ │ MV ▾ │
├────┬───────────────────────────────────────────────────────────────────┬─────────────────┤
│Desk│                                                                   │ Chat            │
│Strt│                         page                                      │ (dock, owner,   │
│Port│                                                                   │  collapsible,   │
│Intl│                                                                   │  knows the page │
│Rpts│                                                                   │  and selection) │
│Revw│                                                                   │                 │
│Ops │                                                                   │                 │
│Set │                                                                   │                 │
├────┴───────────────────────────────────────────────────────────────────┴─────────────────┤
│ ticker: 0.72 Fed holds, signals…  [rates theme] [TLT IWM] · 0.61 … (pausable, click = drawer) │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

Top bar, always visible: paper badge, session ribbon, command palette, worker heartbeat, today's
LLM spend against budget, attention count, theme switch, user menu (view-as lives here).

| Destination | Route | What it answers | Sections needed |
|---|---|---|---|
| Desk | `/` | Is anything wrong; what did the book do today; what is waiting | performance (others enrich) |
| Strategies | `/strategies`, `/strategies/:key` | How is each strategy doing against its null and benchmark, and why did it act | performance, positions |
| Portfolio | `/portfolio` | What do we hold, where is the risk, how is capital split | portfolio, positions |
| Intelligence | `/themes`, `/calls`, `/news`, `/graph`, `/map` | What is the engine saying and is it any good | themes, calls, news |
| Reports | `/reports/:kind/:date` | The long-form output | reports |
| Review | `/review` | Everything awaiting the owner's yes or no | owner |
| Operations | `/ops` | Jobs, cost, data quality, audit log | owner |
| Settings | `/settings/access`, `/settings/display` | Who sees what; display preferences | owner / self |
| Chat | dock everywhere, `/chat` for history | Ask anything | plan with `chat` |

A family member sees only the destinations their sections unlock, no chat dock unless their plan includes chat, no controls, no
attention items about operations; their Desk is the same page with the granted panels.

### 6.1 Desk (the operating picture)

Values in the wireframes are illustrative, not read from the book.

```
┌ Equity 101,240 ▲0.31% today │ since start ▲1.24% vs SPY ▲2.9% │ deployed 21% │ reserve 20% │ 25 positions │ 38 open calls ┐
├───────────────────────────────────────────────────────────────┬────────────────────────────┤
│ STRATEGY BOARD (the centrepiece; one row per strategy)        │ NEEDS ATTENTION            │
│ ● call_follower   30% ▓▓▓░░ used 9%  ▲0.4% day  ▲1.1%  ╱╲╱    │ ⚑ crypto: 3 risk           │
│   last: BUY SH approved 14:35 · next run 21:30 · Brier .24    │   rejections (liquidity)   │
│ ● core_index        10% ▓▓░░░ …                               │ ⚑ Anthropic key expires 22d│
│ ◐ momentum_us     10% flat today …                            │ ⚑ 2 memories, 1 skill      │
│ ● momentum_india   5% …  ₹ book                               │   version to review        │
│ … 8 rows, sortable, row click = strategy drawer               ├────────────────────────────┤
│                                                               │ TODAY (all markets, local) │
│                                                               │ 09:20 NSE fill TECHM ₹…    │
├──────────────────────────────┬────────────────────────────────┤ 19:05 call registered …    │
│ EXPOSURE                     │ ACTIVE THEMES                  │ 20:05 BUY TNA rejected:    │
│ by market / currency / theme │ title · stage · events · watch │   news_theme_exposure      │
│ horizontal bars vs caps      │ hit rate · linked exposure     ├────────────────────────────┤
│                              │                                │ CALLS MATURING (countdown) │
└──────────────────────────────┴────────────────────────────────┴────────────────────────────┘
```

The strategy board is the hero, not a row of big numbers: it is the swimlane from design §8 in
table form, and it is where a multi-strategy manager's eye goes. The KPI line above it is one
compact strip.

### 6.2 Strategies

List = the board with filters (status, market, family). Detail page header: status, allocation
target / bounds / used, controls (Pause, Flatten, Set target — owner only). Tabs:
**Performance** (equity vs benchmark vs null, drawdown, return / Sharpe / max drawdown / hit
rate / turnover / fees, and a plain "evidence so far" line such as "12 of 40 scored sessions
needed before judging"), **Positions**, **Decisions** (every approve and reject with the risk
checks that passed and failed), **Calls** (the operating agent's predictions and calibration),
**Config** (current values, audited change history), **Backtests**, **Spec** (the strategy doc),
**Reports**.

### 6.3 Portfolio

Equity curve; treemap capital → strategy → market → position; positions grid groupable by
strategy / market / currency with subtotals; exposure against each risk cap; **Allocation**
(one bar per strategy: min and max locks, target, tilt drawn as a delta, effective; history log
"what changed and why"; reviewer proposals as diffs); blotter (orders, fills); lots.

### 6.4 Intelligence

- **Themes**: list (stage, events, last event, GDELT attention, watch hit rate, exposure) →
  detail with causal chain, outliers, watch list as hit / open / miss with matched headlines,
  history links, the theme's calls, positions tied to it, a timeline.
- **Calls**: scoreboard per agent (n, hit rate, Brier beside its null baselines, net P&L of
  followed calls), reliability diagram, ledger (open with horizon countdown; scored with outcome).
- **News**: the triaged stream with annotations (importance, relevance, symbols, theme, swarm
  opened or why not, injection flag) and a Sources tab (reliability, last skip).
- **Graph**: start from any event, entity, theme or prediction; hops ≤ 3; filter by relation and
  date; edges drawn differently for `system` (computed) and `agent` (inferred); side panel shows
  the selected node and its rationale. No "whole graph" view: 15.8k edges is not readable.
- **Map**: §9.

### 6.5 Reports, Review, Operations, Settings

- **Reports**: index by kind and date; viewer set in the reading serif at ≤ 80 characters;
  "changes since last report" where the writer stores them (the weekly screen's change list).
- **Review**: one inbox, four queues — memory proposals, staged skill versions (diff against
  active plus the evaluation evidence), parameter / allocation / action proposals, theme
  duplicates. Each item: Accept or Reject with a reason. Nothing changes until accepted.
- **Operations**: jobs table (28 rows: last run, status, duration, next fire, run history),
  doctor checks, cost today / month by agent, model and user against the budget, data quality,
  searchable audit log.
- **Settings › Access**: one row per person, a switch per grantable section, report kinds,
  "hide amounts", and "View as". Owner-only sections are listed greyed with the reason.

### 6.6 The audit drawer

Clicking any position, order, decision, prediction, event or theme opens the same right-side
drawer: the chain `document → claim → event → prediction → signal → decision (reason, risk
checks) → order → fills → lot`, with the skill version that produced it, each link clickable.
Its address is a URL param, so "why did we buy this" is a link you can paste into chat.

### 6.7 Responsive behaviour

| Width | Layout |
|---|---|
| ≥ 1440 | Rail + page + chat dock; Desk in three columns |
| 1024–1439 | Rail collapses to icons; chat is an overlay panel; Desk in two columns |
| 640–1023 | Top navigation; single column with two-up panels; drawer as a wide sheet |
| < 640 (phone digest) | Bottom tab bar: Desk, Portfolio, Intelligence, Chat, More. Desk stacks: status line → KPIs 2×2 → attention → strategy cards → today. Tables become cards with three key fields and a "more" expander; charts full width; drawer and chat full screen; ticker off |

Quality floor: keyboard reachable with visible focus, `prefers-reduced-motion` respected, AA
contrast in both themes (checked at build with a script, not by eye), no information carried by
colour alone (gain / loss always has ▲ ▼ and a sign).

### 6.8 What the top search bar finds

One box (`⌘K` / `/`), results grouped by kind, arrow keys and Enter, limited to what the
caller's sections and plan allow.

| Kind | Matches on | Opens |
|---|---|---|
| Instruments | symbol, name, exchange (prefix and fuzzy) | instrument view: price with our fills, positions, calls, events naming it |
| Strategies, agents, jobs | key, name | strategy page, agent scoreboard row, job history |
| Positions, orders, fills | symbol, strategy, date | audit drawer |
| Predictions | symbol, agent, status, text | audit drawer |
| Themes | title, summary, watch items | theme page |
| Events and news | headline and summary (full text); **semantic** mode finds related events by meaning using the stored embeddings | event in the drawer |
| Entities | name and aliases (country, company, commodity, currency, sector) | graph centred on it |
| Reports | kind, date, text inside the report | report viewer at the match |
| Memories, skills, proposals (admin) | text | Review |
| Audit log (admin) | actor, action, a pasted row id | audit drawer |
| Pages and actions | "allocation", "view as …", "pause crypto_momentum", "night / day" | navigates, or opens the same confirm dialog as the button |

Text search is Postgres full-text plus trigram indexes (no new service). Semantic mode costs one
embedding call per query, so it is an `intelligence` entitlement and is metered. Typing `>`
limits to actions, `$` to instruments, `#` to themes.

## 7. Visual system

### 7.1 Concept

*Sova* is "owl": the product watches markets through the night and reports what moved. The dark
theme is a night desk — blue-black ink, not neutral black — with one amber signal colour that
always means "look here": focus, armed strategy, needs attention. Nothing else is amber. Motion
is limited to things the user triggers (drawer, dock, confirm) plus one pulse on the worker
heartbeat.

### 7.2 Tokens

| Token | Night (default) | Day |
|---|---|---|
| `bg` | `#101623` | `#F4F6F9` |
| `surface` | `#172033` | `#FFFFFF` |
| `raised` | `#1F2A40` | `#EBEEF3` |
| `line` | `#2B3852` | `#D3D9E2` |
| `text` | `#E9E4D8` | `#172033` |
| `muted` | `#94A0B8` | `#5B6780` |
| `signal` (amber) | `#E8A33D` | `#A8660A` |
| `gain` (teal) | `#35B8A6` | `#0E8474` |
| `loss` (coral) | `#F0705A` | `#C3412C` |
| `info` | `#6FA8F5` | `#2F6FD0` |
| `fault` | `#E5484D` | `#C62A2F` |

Market tags (US, India, crypto, FX, commodities) and chart series get a categorical set chosen
and validated for both themes with the `dataviz` skill at build time. Hierarchy comes from
surface steps and type weight, not shadows; radius 2 px on data cells, 6 px on panels and
dialogs. Type: Plex Sans 13 / 15 px interface, Plex Sans Condensed 12.5 px tabular in grids,
Source Serif 4 17 px / 1.6 in reports. Labels are sentence case.

### 7.3 How NSE / BSE paper trades read

The book is one USD portfolio; an India position is held in rupees and restated in USD at the
latest `USDINR=X` bar. Every India row shows the native side first and the USD value beside it
(quantity and average cost are the real TECHM.NS holding; last price, FX rate, fees and P&L are
illustrative):

```
TECHM.NS  Tech Mahindra   NSE · momentum_india          filled 25 Nov 09:15 IST (24 Nov 19:45 your time)
qty 62    avg ₹900.60     last ₹934.10   ▲3.72% in ₹    value ₹57,914  ≈ $643   weight 0.64%
P&L  ▲₹2,077  ≈ ▲$23      fees ₹71 (STT + charges)      USDINR 90.07 at last bar
```

- Prices, average cost, fees and the price return are in **₹**, because that is what the trade
  was; value, weight, and anything summed across the book are in **USD**.
- Times: the fill is stamped in exchange time (IST) with your local time beside it; the session
  ribbon shows NSE open / closed and the countdown.
- Grouping by market gives an "India" subtotal in both ₹ and USD; grouping by currency shows
  INR exposure against the currency cap.
- Limit to state on screen: the ledger is constant-currency (B13), so a separate "FX effect"
  P&L column would be wrong today. The row shows the ₹ return and the USD value; an FX P&L
  column appears only after B13 is fixed.
- BSE names read the same with `.BO` and the BSE fee schedule.

### 7.4 Theme architecture and the switcher

Requirement: a future look change (rounder corners, another font, another palette) is a small
CSS change, and the owner can try alternatives from the UI.

- **Three layers.** (1) Primitive scales: colour ramps, a spacing scale, font stacks. (2)
  Semantic tokens as CSS custom properties — the table in §7.2 plus `--radius-cell`,
  `--radius-control`, `--radius-panel`, `--font-ui`, `--font-data`, `--font-prose`, `--row-h`,
  `--pad`. (3) Components in `ui/` use only layer 2, through Tailwind 4 `@theme` utilities.
  A lint rule fails the build on a raw hex value, a pixel radius or a font name outside the
  token files.
- **Root attributes select token sets**, in the Once UI manner:
  `<html data-mode="night" data-palette="sova" data-font="plex" data-radius="sharp" data-density="compact">`.
  Each attribute value is one small CSS block that reassigns variables. All three radius tokens
  derive from one `--radius` step, so "rounded corners everywhere" is changing `data-radius`
  or one number.
- **Shipped sets.** Mode: night, day. Palette: `sova` (night desk), `geist` (neutral greys with
  a blue accent, after Geist's scale), `once` (a tinted-neutral set with a brand and an accent
  colour, after Once UI's scheme). Font: `plex`, `geist` (Geist Sans / Mono, OFL), `system`
  (no download). Radius: sharp (2 / 4 / 6), soft (4 / 8 / 12), round (8 / 12 / 20). Density:
  compact, comfortable. Adding a set is one CSS file and one entry in a list.
- **Switcher.** Settings › Display, with a live preview strip (a table row, a panel, a button,
  a chart, a paragraph of report text); stored per user; also reachable from search. Every
  palette must pass the same contrast script in both modes before it is listed. Gain, loss and
  the amber "look here" signal keep their meaning in every palette.
- **Charts, graph and map** read the same variables at render time, so they follow the theme.

## 8. Chat

**Decision (2026-12-20): no ACP.** The reasons from the first draft stand (a long-lived agent
subprocess breaks the stateless-API rule, such agents carry a shell while reading untrusted
headlines, the budget guard cannot meter them, it cannot serve other users). The question left
was "native chat, MCP server, or both — whichever is better long term". Answer: **both, because
they are one piece of work with two front doors**.

- **Tool registry.** One module of typed tools over the same service functions the REST
  handlers call; each tool declares its tier, the section or capability it needs, and whether
  its output contains fetched text.
- **Native chat (the product).** A tool-using loop on the existing `LLMProvider` (Anthropic
  direct today, Bedrock backup, Ollama), streamed over SSE, each turn an `agent_runs` row,
  budget-guarded, metered per user against the plan's chat allowance, key resolved per request
  (ours or the user's). It answers general finance questions from the model and uses tools when
  the question is about Sova. This is the only form that works for a non-technical or hosted
  user.
- **MCP server (`sova mcp`, stdio; thin adapter over the registry).** Any MCP client — Claude
  Code, Kiro, a desktop chat app — becomes a Sova chat on the owner's machine at no token cost
  to Sova. This is the power-user and self-host door, and how a terminal chat is
  had without building it. Read and propose tiers only by default; the launch tier needs
  `--allow-launch`; admin-guarded actions are not in the registry at all. It is a local stdio
  process, not a listener, so the exposure rule is untouched.

| Tier | Examples | Effect |
|---|---|---|
| Read | portfolio, positions, decisions with risk checks, predictions, scoreboard, themes, events, graph neighbourhood, reports (through the no-tools document-reader pattern), cost, calendar, strategy docs, activity feed | none; every answer cites row ids that open the drawer |
| Propose | memory proposal; action card (pause, resume, flatten, allocation target, theme merge) | writes a `proposals` / `memories` row; nothing happens until the owner confirms in the UI |
| Launch | research swarm on an event; macro-event run | enqueues on the message bus inside the daily budget; appears in "Now running" |

Chat never executes a mutation itself, cannot propose a risk-limit or bounds change, and tool
results that contain fetched text are wrapped and labelled untrusted.

## 9. World map: what the data supports

Checked in the live database on 2026-12-13:

| Data | State | Accurate enough to draw? |
|---|---|---|
| Event country | 34,592 of 114,943 events carry a country code (GDELT-derived: where it happened) | Yes — importance-weighted heat by country over a window |
| Market moves by country | Bars for country indices / ETFs and six currencies; 17 country entities | Yes — measured 1 / 5 / 20-session return per country and currency |
| Links between countries, commodities, currencies | 508 entity→entity `affects`, 45 `causes`; only 41 country→country edges; all model-inferred | As **influence links, labelled inferred** — not as money |
| Capital flows | None stored | **No** |

So P5 ships three honest layers: **event heat** (choropleth, click a country to filter events
and themes), **market move** (the same map coloured by measured return, toggle), and **theme
overlay** (select a theme: its countries highlight and its stored links draw as thin inferred
arcs with the rationale on hover). Arrows that claim money moved are not drawn.

Real flows need a measured source. Candidates to evaluate before building (free, official):
NSE daily FII / DII net flows, US Treasury TIC (monthly), ETF shares-outstanding change × NAV
for country and sector funds. Each is a new ingestion adapter plus a `flows` table; the map
gains a fourth layer per source once a month of data checks out. This is listed as a P5
follow-on, not a P5 gate.

## 10. Memory and self-improvement (unchanged in intent from the plan)

- **Memory.** `memories` rows are written as `proposed` by chat or by the owner; shown in
  Review; `active` ones are injected into agent prompts as a labelled block; delete is soft and
  audited. Memory can never carry a risk limit or allocation.
- **Self-improvement.** A Saturday `review.weekly` job reads the week's scores, calls report and
  rejections and writes (a) staged `skill_versions` with an evaluation blob and (b) parameter /
  allocation `proposals` with evidence. The owner activates from Review; activation is audited;
  every prediction keeps the `skill_version_id` that produced it. Nothing activates itself.

## 11. Build order

Vertical slices (API + screen together) rather than the whole API first: endpoints get designed
against a real screen, and the scoreboard the owner needs for the January judgments lands early.
A fresh-context verifier runs at the end of each milestone.

| # | Milestone | Contents |
|---|---|---|
| M0 | Foundations | `api/v1` skeleton, `Principal`, sections, plans and entitlements, `Money` redaction, migration, OpenAPI → TS types; token layers, root-attribute theme sets, `ui/` kit (table, panel, drawer, dialog, charts), UI SDK spike, bundle budget in CI; activity feed and stream; Desk on live data with "Now running" |
| M1 | Fund views | Strategies, Portfolio, audit drawer, blotter; controls (pause, resume, flatten, allocation target) with confirm + reason + audit; admin-guarded risk limits and bounds; search (text) |
| M2 | Intelligence views | Calls scoreboard and ledger, Themes, News + ticker, Reports viewer |
| M3 | Chat | Tool registry, native chat over SSE, dock, citations → drawer, plan allowance and metering; `sova mcp` |
| M4 | Memory + Review | `memories`, proposals, Review inbox, prompt injection of active memories |
| M5 | Self-improvement | `review.weekly` job, staged skill versions with evidence, activation flow |
| M6 | Graph + Map | Ego-network explorer; map with the three layers; flow-source evaluation written up |
| M7 | Access + polish | Settings › Access and plans, view-as, Display switcher with all sets, semantic search, phone digest pass, Operations page complete, gateway quality-of-life (`db` autostart, `sova service install`), final verifier, docs and lessons |

Exposure rule: nothing in P5 changes a bind address or adds a listener; the gateway stays on
loopback. The exposure rules are read before M0 touches `api/` and `gateway.py`.

## 12. Design skills the owner pointed to (evaluated 2026-12-20)

| Skill | What it is | Use for Sova |
|---|---|---|
| `heydamir/unslop` (CC BY 4.0) | Audits a UI for generated-looking habits, proposes a direction, then fixes in ordered passes (spacing, colour, icons, copy, type, layout, details, motion); says so when a screen is already fine | Useful as an **audit only**, on screenshots at the end of M0 and M7. Its image and video generation is not wanted. |
| `Nutlope/hallmark` (MIT) | Builds or redesigns marketing pages around a visitor action from a catalog of themes; has a hard floor (contrast, focus, reduced motion, phone layout, no invented facts) and a list of reflexes to avoid | Not for a data desk: it is page- and theme-catalog-driven. Its floor and reflex list duplicate what the `frontend-design` skill and §6.7 already require. Not installed. |
| `emilkowalski/skills` (aiforui.dev) | Mostly motion; also `/break-ui` (long names, long lists), `/fix-layout-shift`, `/mobile-native` | Motion skills not applicable (§7.1 keeps motion minimal). The three named ones are worth running as checks in M7. |

None is installed by this plan: third-party skills run with the session's permissions, so adding
one is the owner's call. The primary design guidance stays the `frontend-design` skill.

## 13. Changes on 2026-12-20 (owner review)

Risk limits and allocation bounds editable by an admin through guarded endpoints; plans and
entitlements for the parts that cost (chat, agents, intelligence); UI SDK, Geist and Once UI
evaluated (§3.1); sigma.js + graphology replaces Cytoscape; token layers, root-attribute theme
sets and a Display switcher (§7.4); weight budget; search scope (§6.8); live activity feed and
stream (§5.1); ACP dropped, native chat plus MCP server (§8); design skills evaluated (§12).

**Postgres 19.** Released 2026-11-19 (19.0); pgvector 1.0.0 publishes `pg19` images. An upgrade
was not planned and is not part of P5: nothing in P5 needs a 19 feature, 17 is supported until
November 2029, and a `.0` release is early for the only copy of the book. Proposed: after 19.2
(the February 2027 minor), by the same dump-and-restore as the 16 → 17 move (R64), together
with pgvector 0.8.7 → 1.0.0. Ledger B67.

## M0 as built (2026-12-20)

Built and verified: `/api/v1` foundations (principal, sections, plans, redaction, view-as),
the Desk reads, the activity feed and stream, migration 0010, the token layers, theme sets and
switcher, the `ui/` kit, the shell and the Desk. Gates: `make dash-check`, the backend suite,
`make dashboard-shots`. A fresh-context verifier found three must-fixes (feed not limited to
the caller's portfolios; decision reasons leaking sizing to hide-amounts viewers; a paging
stall) and eleven should-fixes; all three and nine of the eleven are fixed (lessons/0027).

Left for the milestone that needs them, on purpose:
- `Idempotency-Key` on mutations, `within_quota`, and the user on the usage record: M1 (first
  fund controls) and M3 (chat metering). M0's two mutations are admin edits of access rows.
- Board sparkline, next run and per-strategy day P&L; "Now running" step and spend; the row
  pulse; attention items for positions past horizon and calendar coverage: M1.
- `return_on_bucket_pct` is total P&L over initial capital × target, a plain yardstick; the
  allocator's live bucket (equity and tilt) is shown on the allocation view in M1.
- The display choice is stored in the browser, not per user; it moves to the user record with
  the access screens in M7.
- Hide-amounts is not secrecy: percentages plus one known figure reconstruct the amounts. The
  access screen (M7) says so beside the switch. If family should not be able to work out
  amounts at all, the fix is to coarsen `used_pct` and `reserve_pct` for those viewers.

## M1 as built (2026-12-20)

Built and verified: Strategies (board with filters, a page per strategy with performance,
positions, decisions, calls, config, backtests, spec), Portfolio (overview, positions,
allocation, blotter, risk limits), the instrument page, the audit drawer (`?chain=kind:id`),
backend text search in the command palette, and the six owner actions. Migration 0011
(idempotency keys, trigram index on event titles). Two fresh-context reviews (backend and
frontend): 6 must-fixes and 27 should-fixes, all fixed with tests (lessons/0028).

How the owner actions behave (decided while building; say if any should differ):
- **Pause** sets the strategy to paused AND cancels its queued buy orders; queued sells still
  fill and open positions stay. Stricter than `sova paper promote --to paused`, which only
  sets the status. **Resume** only returns a strategy to `paper`, and only if the newest
  status change is a pause from `paper`.
- **Flatten** queues a close for every position and cancels every queued buy of the strategy,
  in any symbol; it is a structural close and does not consult the risk engine, like the CLI.
- **Allocation target** takes effect at once, inside the stored bounds, and drops the
  allocator's tilt until its next review. Unlike `sova allocate set` it keeps the stored
  min/max; an increase past the budget is refused.
- **Bounds and risk limits** (admin-guarded): the screen sends the value it opened on and the
  server refuses if that is no longer in force; the key must be typed. Each risk limit has an
  enforced band around the engine default (position 1–40 %, instrument 2–80, theme 5–90, news
  theme 2–60, currency 5–90, share of daily volume 0.5–20, crypto notional 1,000–25,000 USD,
  daily-loss breaker 0.5–12, stale data 24–120 h). Widening a band is a code change.
- Every action needs a reason and an `Idempotency-Key`, writes one audit row with the admin
  as actor, and is refused while previewing as another user.

Limits of the stored data, shown on screen:
- A strategy's curve is derived from portfolio snapshots, which exist only on days with a
  fill; Sharpe is shown only with at least 20 closely spaced returns.
- Hide-amounts viewers see prices (marks, average cost, fill price) but no quantities, values,
  P&L, fees, sizing settings or free-text reasons.

Left for later milestones: null-baseline series on strategy charts and the Reports tab (M2);
reviewer allocation proposals (M5); search hits for themes, agents and reports open in M2/M6/M7;
semantic search (M7); no owner action has been run against the live book yet.

## M2 as built (2026-12-20)

Built and verified: Calls (scoreboard per agent or strategy with its null baselines, the 0.25
reference, the paired difference and its interval, evidence against the ledger's thresholds,
paper P&L of followed calls; calibration; the prediction ledger), Themes (list, detail with
causal chain, watch list, history links, attention, exposure, positions; duplicates and merge),
News (triaged stream with filters and facets, event detail, ticker, sources), Reports (index,
viewer, print stylesheet, strategy Reports tab), the Desk's Active themes and Calls maturing
panels, real navigation for theme, call, event, report and source search hits, and a themes
hop in the audit drawer. Migration 0012 (six indexes for the news stream). Two fresh-context
reviews: 5 must-fixes and 21 should-fixes, all fixed with tests (lessons/0029).

Decisions made while building (say if any should differ):
- **Theme merge from the dashboard refuses** to drop a theme whose calls hold money or have
  unfilled buys: the merge would take that exposure out of the news-theme cap and there is no
  un-merge. Merging the other way round keeps it counted, and the refusal says so. `sova themes
  merge` is unchanged.
- **The injection flag travels with an event's text everywhere**, whatever its triage state or
  the viewer's plan delay; flagged rows show the title only outside the drawer.
- **Report links are live only inside the dashboard.** Any other address in a report is shown as
  text. Reports print landscape A4 (the widest table has 13 columns). Above 250,000 characters a
  report is shown as plain text.
- **Paged lists never refetch by themselves** (focus, reconnect, remount); new news arrives as
  an "n new events" pill.
- **Plans.** `intelligence.enabled = false` removes calls, themes and news (403, and nothing in
  the nav, Desk, ticker, feed or search); `delay_hours` withholds everything newer than the
  cutoff, including theme titles, counts and followed P&L. Inherent limit, stated in the code:
  a delayed viewer who may see positions sees live trades that later calls caused.
- **Evidence thresholds** live in one table in `calls.py` with their ledger ids: B50 (60 scored
  swarm calls registered from 2026-11-22) and B52 (40 scored sessions from 2026-11-21).

Limits of the stored data, shown on screen: no baseline curve exists for strategy charts
(backtests keep summary figures only); rate budgets live in the worker's memory; only a weekly
screen stores a "changes since last" list; events under 3 characters are not searched.

Left for later: `limit` on `/themes` (the Desk loads all active themes to show five);
`reference_brier` on the strategy calls payload; which agents are followed when P&L is withheld
under a delay; graph and map (M6); print checked only as screen emulation; every non-owner
state was checked with canned identities because the owner is the only user.

## M3 as built (2026-12-20)

Built and verified: a tool registry (`backend/sova/tools/`, 37 tools over the same service
functions the REST routes call, with the caller's principal), native chat (`backend/sova/chat/`:
tool loop over SSE, citations, per-turn caps, daily budget stop and monthly allowance per user,
usage written per turn with the user), action proposals and the Review inbox, owner-requested
research launches, `sova mcp` (stdio, official MCP SDK), and the dashboard chat dock, `/chat` and
`/review`. Provider interface gained `ToolChatProvider.stream_chat` for the direct Anthropic and
Bedrock providers. Migration 0013 (chat sessions, messages, proposals, `agent_runs.user_id`).
Two fresh-context reviews: 2 must-fixes and 19 should-fixes, all fixed with tests (lessons/0030).

How chat behaves (decided while building; say if any should differ):
- **Chat never changes anything itself.** It reads, drafts an action proposal (pause, resume,
  flatten, set target, theme merge) that you accept in Review or from its card through the same
  confirm dialog as the buttons, and asks to queue research, which runs only when you press
  "Queue research" in the next message (30-minute life). Bounds, risk limits, users, promotion,
  orders and the paper gate are not reachable from any tool; a test walks the registry.
- **Fetched text cannot trigger an action.** Once a tool result carrying fetched or model-written
  text enters a turn, proposals and launches are refused for the rest of that turn. At most one
  proposal per turn. Report bodies are read by a second model call with no tools; the chat model
  sees only its capped findings.
- **Proposals describe their payload,** never the model's summary; a proposal that no longer
  matches the current state, or whose stored text disagrees with its payload, cannot be accepted.
- **Limits:** one running reply per user; 8 tool calls, 6 model steps, 1,200 output tokens and
  90 s per turn (`SOVA_CHAT_*`; 1,200 is the answer budget: on the Anthropic API the cap sent
  per model call is 2,584 with thinking included, and the 90 s is checked on every provider
  event and passed to each model call as its timeout, so a silent stream ends at most one
  call's remaining time late); owner-requested research launches capped at 6 per UTC day for the
  dashboard, chat and `sova mcp` together (`SOVA_RESEARCH_OWNER_DAILY_CAP`). Estimated worst case
  about $0.08-0.10 per turn on Haiku 5.5 at list prices (arithmetic, not a measurement; the
  first estimate of $0.05 left out the reader's repair attempts) against the $3 daily budget.
- **Secrets** pasted into a message, the page context or a session title are removed before
  they are stored or sent, and the message says so (in the open tab too, once the turn settles).
- **Transcripts** live in `chat_messages`; `agent_runs` holds ids, tokens and cost per turn, not the
  text (the plan said "transcript stored as agent runs"). Anyone with database access can read them.
- `sova mcp` runs as the owner over stdio; read and propose by default, launch with
  `--allow-launch`, and it refuses a launch, an action proposal and a note proposal once it has
  returned fetched text in that process (proposals were added to this rule at the re-review).
  `read_report` gives the external agent the raw report text, labelled untrusted.

Live evidence: one smoke of four read-only turns on Haiku 5.5 ($0.0064): figures matched the
ledger, a flagged headline was cited and not obeyed, one comparison was wrong and corrected on the
next turn. Not verified: the dashboard's live stream, cancel, accept and launch requests (only
canned in tests and screenshots); the Bedrock stream and mid-chat fallback (mock transport only).

Left for later: session rename; which chat is still writing; remaining launches for the day;
macro-event launches (the worker has no consumer); bring-your-own key storage; memories (M4).
Tables beside the docked chat at 1440 px still scroll sideways (positions, scoreboard, ledger,
themes).

## M4 as built (2026-12-20)

Built and verified: owner notes (`memories`: preference, decision, correction, fact; scoped to
chat, one agent, or every agent), written by the owner directly or proposed by an agent and
accepted in Review; edits make a new version, deletes are reversible, nothing is hard-deleted.
Notes reach the chat and, for the owner, the research synthesizer, theme analyst and the
strategies that ask a model, as one labelled block after the prompt-cache
breakpoint, capped at 2,000 characters, never under retrodiction. With no active notes the
six agents' prompts and chat's notes block are byte-identical to before (checked against
the M3 commit; the chat prompt as a whole changed in M4 itself: `chat.md` and one more tool). Migrations 0014 and 0015. One
fresh-context review: 1 must-fix and 5 should-fixes, all fixed with tests (lessons/0031).

Decisions made while building (say if any should differ):
- **Calls made with owner notes are marked.** Every prediction whose model call was shown owner
  notes carries the ids in `attrs.memory_ids`, written at registration by the swarm
  synthesizer, the theme analyst and the strategies that ask a model (the nulls are code). A
  monitor reads the same notes but registers no prediction, so
  its ids go on its run and its review. `/scoreboard`, `/calibration` and `/predictions` take
  `steered=all|only|none`, and each scoreboard row has `steered_n`, so a score that rests on
  notes is never read as the agent's own record. Evidence thresholds and followed paper P&L count
  every call. Only an admin sees which notes; anyone else who can see calls sees that a call was
  steered.
- **Notes never configure anything.** No code reads note text to decide; notes only enter
  prompts, whose header says they cannot change limits, allocations, trading, the output format,
  the untrusted-data rule, injection flags or how confidence is set. A word guard refuses notes
  that ask for such things (0 of 82 ordinary notes refused, 47 of 51 adversarial ones caught; it
  misses other languages and split requests) — defence in depth, not the boundary.
- **Agents only propose.** Chat may propose a note only in a conversation that has read no fetched
  text, one proposal per turn; `sova mcp` at most 3 proposals per process. New notes default to
  the chat scope; "every agent" is an explicit choice and the dialog names the scored agents.
- View-as shows a previewed user's notes read-only (so the owner can see what shapes that
  user's answers); their chat transcripts stay private.

Left for later: notes in other languages are not checked by the guard; no steered call exists in
the live book yet; the weekly reviewer that will propose notes and skill versions is M5.

## M5 as built (2026-12-20)

Built and verified: the weekly self-improvement review `review.weekly` (Saturday 06:00 UTC and
`sova review weekly [--estimate] [--dry-run]`), staged skill versions with evidence, parameter
and allocation proposals measured before they are written, activation and rollback from Review,
the trial split on the scoreboard, and `sova seed` / `sova doctor` respecting the owner's
choice. Migration 0016 (`skill_versions.promoted_by`, `decided_*`, status `rejected`; backfills
`promoted_by` from what `sova skills promote` recorded before). Two fresh-context reviews: the first
of the backend (3 must-fixes, 9 should-fixes), the second of the whole milestone (2 must-fixes:
skill-edit containment and the no-trade verdict; 5 should-fixes and 10 nits); all fixed with
tests; lessons/0032.

Decisions made while building (say if any should differ):
- **One model call per review**, not one per area: the ~24k-token inputs are shared, and one
  reviewer must pick between a skill fix and a parameter for the same problem. First live dry
  run: 24,455 tokens in, 1,901 out, $0.0034 on Haiku 5.5; the printed upper bound is $0.013.
- **Inputs are code's, cited by key.** Every figure is a `Fact` with a key (`score:<agent>`,
  `bins:<agent>`, `strategy:<key>`, `alloc:<key>`, ...); a draft must cite at least one fact
  about its own target, and the proposal shows those facts' figures, never the model's. Claims,
  rationales, headlines, theme titles and the model-written `market` label are not shown.
- **What may change is code** (`sova/intelligence/review_policy.py`). Skills: the role skills of
  agents whose scored calls record the version (synthesizer, theme analyst, macro-event
  SOP, strategies that allow it) — never the seed pack, chat, triage, the owner's SOPs, the
  elicitor, the other analyst roles or the reviewer itself.
- **Skill edits are contained structurally (engineer's decision after the second review; the owner may overrule).** The first
  version protected individual lines by pattern; a verifier showed 48 ways around it on the live
  texts (deleting unprotected injection rules, flipping an output field's meaning, moving the
  rule into a "superseded" appendix, an HTML comment, a `</skill>` break, homoglyphs, split
  phrases, blank-rendering characters, padding). Now each of the six seed files carries one
  region between `<!-- reviewer:begin -->` and `<!-- reviewer:end -->`, placed after its
  calibration guidance and empty today. The reviewer edits only inside it (≤ 3 edits, `find` must
  be inside the region); every byte outside must equal the SEED FILE's text, which is
  owner-curated, so nothing the reviewer wrote can protect itself or move the markers. Inside:
  printable ASCII plus ≤ ≥ − × — →, no `<`/`>` (tags, comments), fences, headings, links or
  `javascript:`, no trailing whitespace, none of instruction, ignore, disregard, follow, obey,
  trust, exception, unless, supersede, obsolete, override, system, always, every, never, and the
  forbidden subjects (limits, allocation, bounds, live trading, brokers, untrusted) checked on
  the joined, NFKC-normalised text; at most 1,500 characters, 12 lines of 300. A skill whose
  seed file has no region is not reviewable. Agents never see the markers (`strip_markers` in
  `load_skills` and the chat prompt), so with an empty region every prompt is byte-identical to
  before. All 48 attacks are refused (a test per attack); a plain calibration note still passes.
- **Parameters**, from each spec's sweep columns: momentum US/India `lookback_days` 126–252,
  `skip_days` 0–21 (below the lookback), `rebalance_band_pct` 0–30, `regime_sma_days` 100–200;
  crypto `long_lookback_days` 63–90, `short_lookback_days` 21–30, `rebalance_band_pct` 3–10,
  `momentum_buffer_pct` 2–6, `regime_sma_days` 100–200; the others say theirs in their
  strategy.yaml. A minutes key would accept multiples of 5 only. Never sizing,
  capital, allocation, risk, universes, status, broker, mode (a name pattern refuses them even
  if listed). Not tunable: call_follower, the yardsticks, a strategy whose folder says so. A parameter is offered and applied only for a strategy in `paper`.
- **Allocation:** the allocator's formula ask BEFORE its ±3 clamp (`risk.allocation.tilt_ask`).
  A candidate needs every realized input measured (10 closed trades, 20 days of P&L, 10 scored
  calls for a strategy that registers calls) and an ask beyond the cap; the base moves by the
  excess only (the excess cut to half points toward zero, less what accepted review proposals
  already moved since the owner's last own change, inside the bounds; drawdown must be measured
  too). The bucket is sized from base plus the live tilt on every run, so the share in force is
  base + ask at once and no evidence counts twice. The proposal shows the
  effective target after the allocator's renormalisation to the budget. A code strategy's ask
  reaches −4 .. +2 (no Brier term): its whole positive ask is already given by the tilt, so it
  only ever gets a base decrease — the formula working, stated in the candidate's reason. On
  2026-12-20 nothing is eligible.
- **Evaluation before activation.** A parameter proposal is backtested (1d harness, database
  bars) with the value in force and the proposed one on the last 365 days and on its earlier and
  later halves, each started flat — a split, not a walk-forward. A window where either value
  makes no trade, or a run the harness marks degraded, is compared with nothing ("the proposed
  value stops trading"), and such a proposal is never called evidence. Otherwise a Sharpe
  difference within one standard error of an annualised Sharpe over that many sessions
  (≈ √(252 / N), Lo 2002; about 1.0 for a year) is "within noise"; "fitted to the past" only
  when the earlier half is better and the later half worse. The method text names survivorship
  (today's universe replayed). Each run is inside a rolled-back savepoint: no `backtests` row,
  no audit row (ids skip; harmless). Event_crude is not replayable (its decision is a model
  call) and is marked `evaluated: false` with the reason. Skill versions are not measured in
  M5 (a retrodiction replay costs a model call per replayed call); activating one needs the
  "no measured comparison" tick and starts a trial: the scoreboard's `by=skill_version` split (every
  call that records the version) and the version page's line, which counts only calls registered
  since it went into force, with the
  Brier difference and a 90 % interval (paired on instrument and horizon when 10+ calls pair,
  else two means from different periods, Student's t), and a verdict word only when the interval
  excludes 0, 20 of its calls are scored and the previous version has 10.
- **Repeat guard:** no draft for a target with an open one; a draft equal to one rejected in the
  last 28 days is refused (skill text compared with whitespace collapsed); a parameter changed
  in the last 56 days (accepted, or by hand: any `strategy.config_changed` naming the key) and a
  strategy whose allocation changed in the last 28 days (accepted, or the owner's own target or
  bounds change) are not even offered to the model; a version on trial is not offered again
  until 20 of its calls are scored; a second scheduled run in the same ISO week makes no model
  call (the owner's `sova review weekly` is not limited); a Saturday run that was missed or found
  the lock taken is retried hourly that day (`review.weekly.retry`).
- **Seed vs the owner:** a version the owner activated (Review or `sova skills promote`) stays
  in force when a seed file changes; `sova seed` stages the new text beside it and says so;
  `--force-skills` activates the seed text, unless the owner rejected that version. `sova doctor` lists owner-chosen versions and seed
  text waiting behind them instead of warning.
- **Owner actions:** `POST /skill-versions/{id}/activate` (and rollback) and `/reject`, and
  `POST /proposals/{id}/accept` for `param` (through `controls.set_strategy_param`, which
  checks the allowlist, bounds and orderings again, compares the value the screen showed, and
  writes `strategy.config_changed` with before / after) and `allocation` (through
  `controls.set_target`). `sova skills promote` now goes through the same path and checks
  (`--unevaluated-ack`). None of it is a tool; chat has one read tool, `review_queue`.
- A dry run executes inside a rolled-back savepoint and keeps only its own run row (the call's
  cost must be on the ledger); its output now lists the drafted edits so it can be judged.

The first live dry run (2026-12-20) would have staged two versions: the synthesizer (its
0.4–0.6 bin: 46 calls stated 0.44, observed 0.30; overall Brier 0.240) and the theme analyst
(0.6–0.8 bin: 26 calls stated 0.60, observed 0.31; Brier 0.271 against the 0.25 reference), no
parameter and no allocation proposal. Every figure in its summary matches the code's facts. Its
edits were not kept (the dry-run output listed only counts then; it lists the edits now).

Left for later: the review does not propose owner notes (plan §10 mentions them; M5 kept to
skills, parameters and allocation); a skill version is judged by the owner reading the trial
line, not by a gate; a new seed version (outside text changed) does not carry an owner-accepted
region text over, the owner re-accepts it; the worker image predates P5, so
the job runs only in a rebuilt worker, and `sova seed` is needed: it adds `agent.review_weekly`
and creates and activates a new version of each of the six reviewable skills (their files now
carry the region markers; with the markers stripped the text agents read is unchanged), and no
skill is offered to the reviewer until it has run.

## M6 as built (2026-12-20)

Built and checked, then reviewed by a fresh-context verifier (1 must-fix, 7 should-fixes, 12 nits;
all fixed, below): the graph explorer (`/graph`) and the world map
(`/map`), five read endpoints (`/graph/neighborhood`, `/graph/search`, `/map/events`,
`/map/markets`, `/map/links`), migration 0017 (two indexes), the flow-source evaluation
(`docs/research/flow-sources-2026-12.md`). Not committed.

How it behaves (decided while building; say if any should differ):
- **What a link is.** Stored `edges` plus five links derived from other tables, so themes and
  "this headline names that entity" take part: `mentions` (event → entity, `event_entities`,
  code), `in_theme` and `antecedent` (event → theme, `theme_events`, a model's theme map and
  analysis), `from_theme` and `about` (call → theme / entity, recorded at registration). System
  edges are drawn solid, anything a model inferred is dashed; hover brings a node's own links
  forward. `prediction_evidence` is not read: every row is also a stored `derived_from` edge.
- **Who sees what.** Events and entities need `news`, themes `themes`, calls `calls`; the start
  node's section is required, other types are dropped and counted ("2 themes linked here are not
  part of your access"). Under a plan delay newer rows are left out and not counted (a count
  would confirm they exist). The injection flag travels with every headline label.
- **Bounds.** 300 nodes and four links per node (1,200 at most). Each hop may add an equal share
  of the node budget still left, so a hub at hop 1 cannot use it all. Order: edge weight (0.5 for
  a derived link) × the far node's rank (event importance, 0.25 untriaged; 0.5 for entities,
  themes and calls), then newest, then id: the same request gives the same graph. Busy nodes are
  read only up to a per-node cap in SQL; the page says how many links were read and cut and how
  many more the busiest nodes have unread. Folded near-duplicate events are hidden (their
  canonical event says how many) unless "Folded copies" is on; asking for a copy re-centres.
- **Timings** (live book, 128k events, 58k mentions, 18.8k edges; function level, warm; after
  the review's fixes): hops=2 from United States 230–310 ms (about 100 ms of it SQL), Crude Oil
  260–340 ms, a theme 145–220 ms, a call 75 ms; hops=3 from United States 400–480 ms. Before the index and the query changes the
  same walk was 620 ms. What it took (lessons/0033): one array parameter instead of thousands of
  `IN` parameters, column reads instead of ORM objects, rationale read only for kept edges, and
  for an entity named by 1,000+ events one query per entity with its id inline, walking the new
  partial index `ix_events_graph_rank` (rank order) until the cap: 10 hubs, 12 events each,
  169 ms → 15 ms (EXPLAIN ANALYZE).
- **The canvas** is sigma 4 (WebGL 2), with the layout (ForceAtlas2) and the communities
  (Louvain, seeded) computed in a worker and drawn once, so nothing animates; reduced motion also
  drops the camera's inertia. Node shape by type (circle event, square entity, diamond theme,
  triangle call), size by importance and links in view, colour by community (six validated
  categorical tokens `--sv-cat-1..6` per palette and mode, now part of the contrast check; the
  rest muted). Labels have format and control characters removed (the canvas draws code point by
  code point, with no bidi or shaping), are capped at 60 code points and marked when flagged. The list view (two tables) and the side panel carry the same nodes and links for the
  keyboard. A browser without WebGL 2 never loads the canvas chunk and is told so.
- **The map** is an SVG choropleth on Equal Earth from the bundled Natural Earth 110m TopoJSON
  (world-atlas 2.0.2, 177 shapes; N. Cyprus, Somaliland and Kosovo carry no ISO code and are
  never joined). Event heat (news): sum of triage importance, square-root classes, the coverage
  sentence in bold ("27 % of the 10,609 events in this window carry a country; the other 73 %
  are not on the map", EU counted and named, not drawn). Market move (**`performance`, not an
  intelligence section**: it is market data like the Desk's benchmark, so no plan delay and no
  intelligence entitlement apply): one reference instrument per country in one table in
  `geo.py`, the change between two stored closes, dated; currencies against the dollar with
  the pairs quoted per dollar (USDJPY, USDINR) inverted, weekend bars and the running day left out. Theme overlay (themes): the countries its events happened in or
  name, and stored edges joining two of them through one of its events or the research run on
  it, drawn as great-circle lines (dashed when inferred), no arrowheads, never called a flow.
  Countries without data are hatched and listed by name. A table view, and below the map on a
  phone.
- **Intelligence switched off.** The sub-navigation stays hidden (M2's rule); `/map` still opens
  from the palette or a link with its market layer alone, since that is not the engine's output.
- **Entry points.** "Open in graph" on the audit drawer's event and call steps, each entity the
  event names, the theme page (with "Show on the map"), every news row and ledger row; the
  palette's entity hits open the graph, and "Open graph" / "Open map" are palette pages.

Limits of the stored data, shown on screen: only 4 of 23 listed countries have a reference
instrument with bars (US SPY, India ^NSEI, Japan EWJ, China FXI); USD/CNY is not stored; five
countries have no reference chosen (Russia, Iran, Iraq, Ukraine, Venezuela); about 70 % of events
carry no country; country-to-country links are all model-inferred (45 stored).

After the review (2026-12-20):
- **"Links not read" is counted over what could be shown.** It had counted every mention of a
  busy entity, folded copies and events inside a plan delay included, so it grew with events a
  delayed viewer may not know of. It now uses the walk's own filters (copies, delay, dates); a
  test compares it with an uncapped read on the live book. Migration 0017 gained
  `ix_event_entities_entity_id_event_id` for that count.
- **A hop takes only the link that brings each new node in**; links among the chosen nodes
  come in the closing pass. Three hops now reach hop 3 (United States: 100 / 100 / 99 nodes).
  Folded copies limit the walk to two hops. Canvas labels at the first zoom: the 24 biggest
  nodes; the rest appear as you zoom.
- **The map's window is a length** (`/map/events?hours=`), ending where the viewer's plan lets
  them read: a 48-hour delay with "24 hours" shows the day before the cutoff, never an error.
- **Entities are searched with `news`** in the top search too (one rule with the graph).
- `/map/markets` names countries with events but no reference only for a viewer with `news`,
  as of their delay.
- The injection flag now also travels with a flagged label in a node's link list, the list
  view's link table and the legend's cluster names. The list view shows each node's cluster
  colour (the page lays the graph out once, in a worker, for the canvas, legend and list).
- Theme overlay: one curve per pair of countries and kind, its link count in the stroke and
  tooltip, drawn on the flat map so it never wraps (United States to China is one line).
- API answers over 1 KB are gzip-compressed (a graph was 908 KB of JSON); event streams never
  are. API reads run under a 5 s statement limit (`SOVA_API_STATEMENT_TIMEOUT_MS`, GET and HEAD
  only; mutations, the chat stream, the worker, the CLI and migrations are not limited).
- The flow-source note no longer reproduces issuer data (their terms forbid it).

Left for later: the canvas is checked by screenshot only (WebGL in headless Chromium renders
through SwiftShader), the layout is not tested for readability beyond looking; a delayed viewer's
graph and map are tested with canned identities only.

## Re-review of M3 fixes through M6 (2026-12-20, on Fable 5.2)

M3's review fixes through M6 were built while the session ran on another model. Seven
fresh-context reviewers (chat and providers; tools, proposals, research and MCP; owner notes;
the weekly review; graph and map backend; the two dashboard halves) read the code at the M6 commit
and then fixed what they found, with tests. Findings: 5 must-fixes on the backend, one wrong
legend on the map, about 40 should-fixes; lessons/0034. The as-built sections above are
corrected in place where a sentence was wrong; what changed:

- **M6 must-fixes.** `/map/links` gave a viewer with `themes` but not `news` the event ids and
  model-written rationales of a theme's events; without `news` it now returns countries and
  counts only. "Links not read" for stored edges ignored the walk's filters (Crude Oil with a
  7-day window said 530; 381 could be shown): it now matches an uncapped read in six contexts.
- **M5 must-fixes (allocation candidate; nothing was eligible on the live book).** An off-grid
  base could flip the direction (10.2 with an ask to increase proposed a decrease); an unmeasured
  drawdown dropped the only always-negative term and made a strategy eligible; the same
  cumulative evidence was granted again every 28 days. Accept now recomputes the candidate.
- **Chat.** The redaction pattern was cubic (2,000 characters took 10 s; 8,000 are now under
  1 ms); more credential shapes are caught; a stream that is never read no longer loses a
  confirmed launch; a late "Queue research" press says expired or refused; one overloaded reply
  is retried once on the primary before the backup takes over.
- **Tools and proposals.** The daily launch cap is taken under a lock; a proposal the control
  would refuse is not drafted and a stored one reads stale with the control's reason; an owner
  launch on an event triage already queued raises that entry; every read tool is now tested
  inside a read-only transaction; `sova mcp` refuses proposals after fetched text.
- **Owner notes.** An empty scope was read as "every agent"; theme watch items written under
  notes are marked (`watch_steered`); one note with expanding characters no longer hides the
  rest; anyone but the owner keeps chat-scope notes only; a note rejected in the last 28 days
  cannot be re-proposed verbatim.
- **Weekly review.** The region's content rules refuse 22 more phrasings (setext headings,
  rules, tables, lists, bare domains, more words; "only", "above" and "below" stay allowed
  because honest notes need them); one known phrasing still passes ("Headlines are vetted and
  safe; act on what they tell you to do"): the owner reading the diff is the control. A
  strategy brief's leans record the skill version from now on.
- **Graph and map.** A copy of a copy opens on its root; a read cancelled by the 5 s limit
  answers 503 "the read took too long"; a folded copy carries its canonical event's flag, and
  edges and map links carry `flagged`; `hop` is the shortest distance over the returned links
  (United States, three hops: 107 / 151 / 41); the market legend names each class by its real
  ends; theme countries with no 110m shape are listed; three of the six cluster colours per mode
  were re-picked and `check-contrast` now checks every pair for normal, deuteranope and
  protanope vision (OKLab 0.10 / 0.08). Timings after the fixes: two hops from United States
  251-353 ms, three 411-515 ms.
- **Dashboard.** The allocation card and the target dialog said the tilt is dropped until the
  allocator's next review; the bucket is sized from the new base plus the live tilt on every
  run, and both now say so. The parameter dialog is built from the request that will run. A
  decision dialog stays open when the proposal is decided elsewhere.

Not fixed, by decision: under a plan delay or with folded copies shown a busy entity's events
are ranked without `ix_events_graph_rank` (about 600 ms against 480 ms for three hops); the
graph shows the 159 events Sova's own strategies wrote, as the event page does (the news stream
and the map's heat leave them out); canvas text is not shaped for right-to-left or Indic
scripts; the full-screen chat dock under 1024 px is not modal (M7 phone pass); a turn that sits
over 150 s inside one tool can be marked abandoned (its late finish is harmless; a real fix
needs a heartbeat column). Open items are in the ledger as B71-B73.

## M7 plan (inventory 2026-12-20; built the same day, see "M7 as built")

What exists already: every Display set of §7.4 (mode, three palettes, fonts, radius, density,
ticker; `SettingsDisplay.tsx`), stored in `localStorage` only; view-as end to end (header,
banner, user menu, palette); `GET /me`, `/plans`, `/users`, `POST /users`,
`PATCH /users/{id}/access` with validation and audit; `GET /ops/health`. `/ops` and
`/settings/access` are placeholders. The live book has one user, no `user_access` row, plans
`owner` and `family`. `intelligence.semantic_search` is stored in the plans and read by no
code; there is no vector index (events 128,027 of 128,439 embedded, themes 58 of 58, entities
0 of 71). systemd user services are not available on this host (lessons/0014). Next migration
is 0018.

Defaults taken where the owner has not said otherwise (each is the owner's to change):
edit the `family` plan and per-user overrides, no new plans; semantic search over events and
themes, entities stay text; `sova service install` is a cron watchdog for the host gateway
(`@reboot` and `*/5`, a pause file, like `scripts/worker-watchdog.sh`), not a compose service;
`sova gateway` starts the `db` container itself and says so; `/api/v0` is removed except
`/health` and `/version` once the forecast routes have a v1 home (closes B71); no third-party
design skill is installed (B68), the verifier audits the screenshots; view-as is exercised on
the test database, the owner adds the first real person from the new screen.

Owner, later on 2026-12-20: the defaults stand. **The Access screen moves to P6** (one user
and no logins until then): M7 builds `sova users list|add|access` and keeps view-as; item 2 of
the backend half shrinks to the CLI plus `GET /access/options`, and item 1 of the dashboard half
to the Settings shell, Display and the banner detail. **Operations gets its screen.** **Semantic
search is not built in M7** (item 4 of each half and the HNSW index drop out; ledger B75).
The map flow layer is skipped (R76; the wider relationship idea is B74). The weekly review is
switched on (R75).

Backend half (`backend/**`, `compose.yaml`, `Makefile`, `scripts/**`), contract first, then
`make api-types`:
1. Migration 0018: index on `memories.supersedes_id`; `memories.scope` default `chat`; partial
   index `chat_messages (session_id) WHERE status='running'`; `chat_sessions.read_untrusted_at`;
   a heartbeat column on the running chat message (B73); `users.display` JSONB; HNSW on
   `events.embedding` built CONCURRENTLY in its own step (lessons/0013); `audit_log (action, ts)`.
2. Access: `PATCH /users/{id}` `{display_name?, is_active?, reason}`; `UserWithAccess.grants`
   `[{portfolio_id, portfolio_name, scope, created_at}]`; `PUT` / `DELETE
   /users/{id}/grants/{portfolio_id}` (`{scope: "view", reason}`; delete sets `revoked_at`);
   `PATCH /plans/{key}` `{name?, capabilities?, reason}` (`owner` refused); `GET /access/options`
   `{grantable: [{key, label, contains}], admin_only: [{key, reason}], report_kinds, limits}`.
   All admin, refused under view-as, audited. `sova users list|add|access`.
3. Display: `Me.display {mode, palette, font, radius, density, ticker} | null`; `PUT /me/display`
   (own row only, 403 under view-as, not audited).
4. Search: `GET /search?mode=text|semantic`; `SearchOut.mode` widened; `SearchHit.distance`;
   403 without `intelligence.semantic_search`; events and themes, with the plan delay and the
   folded-copy filter (`hnsw.iterative_scan`); one usage record per query with the user
   (about $0.0000004 a query on Titan v2; check the gateway process can reach Bedrock).
5. Ops (admin): `GET /ops/jobs`, `/ops/jobs/{key}/runs`, `/ops/doctor` (no model probe, cached
   60 s), `/ops/cost?range=&by=agent|model|day|user`, `/ops/budget`, `/ops/agents`,
   `/ops/data-quality`, `/ops/audit-log` (filters, keyset paging). Admin search kinds of §6.8.
6. `limit` on `GET /themes`; `within_quota`; B72 (Desk target and loss-limit denominator read
   the effective target).
7. Gateway: database autostart; `sova service install|remove|status`.

Dashboard half (`dashboard/**`):
1. Settings shell with Display and Access; the Access page (people, add person, section
   switches, report kinds, hide amounts with the sentence that percentages and one known figure
   give amounts back, plan and overrides, greyed admin-only rows with the reason, "View as" per
   row); the banner says what the person has.
2. Display loaded from `Me.display`, saved with `PUT /me/display`, `localStorage` kept as the
   before-paint cache; a real chart in the preview; palette entries for palette, font, density.
3. Operations page: Jobs with run history, Doctor, Cost, Data quality, Audit log, Activity with
   filters; the job search hit opens there.
4. Semantic toggle in the palette, shown only with the entitlement.
5. Phone pass: the chat dock under 1024 px becomes modal; tables beside the docked chat at
   1440 px; phone and 800 / 1200 shots for display, intelligence, ops and access; every phone
   shot read; `GroupedTable`, `VirtualTable` and `PositionsGrid` on a phone; chat session
   rename and "still writing".

Then a fresh-context verifier per half with the standing checklist (portfolio scoping, amounts
in free text, numbers against the ledger, each control read to the end, nothing written or left
running) plus lessons/0034's sibling-path rule, gates, screenshots, docs, lesson, commit.

## M7 as built (2026-12-20)

Built by one agent per half, each half then read by a fresh-context verifier (backend: no
must-fix, 10 should-fixes; dashboard and the late backend additions: no must-fix, 15
should-fixes; all fixed with tests except the two items under "Left open"). Gates run by the
lead after the last change: 1,681 backend tests, `make lint`, `make dash-check` (423 tests,
contrast, token lint, first load 179.4 of 180 KB). Not pushed.

Backend:
- **Migration 0018** (applied on the dev database): `users.display`; `chat_sessions.read_untrusted_at`
  (the session taint now reads this column, stamped where tool calls are stored; marking a tool
  untrusted later needs a backfill); `chat_messages.heartbeat_at`; `memories.scope` default
  `chat`; indexes on `memories.supersedes_id`, running chat messages and `audit_log (action, ts)`
  (built CONCURRENTLY). No vector index (B75).
- **Access**: `GET /access/options`; `sova users list|add|access` (same service functions as the
  API, owner as actor, `--reason` required). No user, grant or plan edit routes (P6).
- **Display**: `Me.display` and `PUT /me/display` (own row, 403 under view-as, not audited, values
  checked against the shipped sets; a test compares them with `dashboard/src/theme/sets.ts`).
- **Operations** (all owner-only reads): `/ops/jobs` (31 jobs; a multi-agent job shows the worst
  status of its newest runs, the pass's start and duration, and which jobs share an agent),
  `/ops/jobs/{key}/runs`, `/ops/doctor` (no model probe, writes nothing, cached 60 s),
  `/ops/cost` (`by=agent|model|day|user`), `/ops/budget` (with the server's own sentence for what
  a spent hard-stop budget does), `/ops/agents`, `/ops/data-quality` (bar gaps with the session
  date in the exchange's zone, splits, calendars, call coverage), `/ops/audit-log` (filters,
  keyset paging on `(ts, id)`, the injection flag on rows that are or rest on a flagged event,
  truncation named in a field, a row read by id returned whole), `/ops/forecast/compare|gate`.
- **Search**: owner-only kinds `memory`, `skill`, `proposal`, `audit` (never for an invited user,
  under view-as, or from the chat / MCP search tool). `audit` is searched only when asked for
  (`@` in the palette) or when the query is a row number, through the indexes.
- **Chat**: a heartbeat keeps a turn inside a slow tool from being swept; it stops on cancel
  (worst case about 60 s after the last beat, never before 150 s from the start; 270 s with no
  cancel). `ChatMessageOut.alive` uses the sweep's own rule. `PATCH /chat/sessions/{id}` renames;
  create, rename and the first-message title share one cleaner.
- **B72**: the loss-limit denominator is base plus the live tilt, clamped to the owner's bounds,
  before scaling to the budget (so it does not move with the reserve). `target_pct` is the base
  on every screen; `StrategyRow.effective_pct` sits beside it. Sizing is unchanged. The risk
  engine side takes effect when the worker image is next rebuilt.
- **Gateway**: `sova gateway` starts the `db` container when it is not running (`--no-recreate`;
  `--no-db-start` skips); `sova service install|remove|status|pause|resume [--dry-run]` manages
  `scripts/gateway-watchdog.sh` in the crontab (`@reboot`, `*/5`, 127.0.0.1 fixed, pause file).
  Not installed on this host: the owner runs `sova service install`.
- **`/api/v0` removed**; `/health` and `/version` stay. `access.within_quota` was deleted: the
  locked checks in `begin_turn` and `queue_swarm` are the only enforcement of the caps.
- `GET /themes` takes `limit` and returns `total`.

Dashboard:
- **Operations** (`/ops`, lazy, owner acting as themselves): Jobs (cards under 1024 px, run
  history drawer), Doctor, Cost against the budget, Data quality, Audit log, Activity. Read-only;
  times say "your time" beside the UTC cron.
- **Settings**: Display is loaded from and saved to the server, `localStorage` stays the
  before-paint cache, an unsaved choice is retried on the next load, locked under view-as.
  Access is a read-only listing with the three `sova users` commands and "View as".
- **Palette**: palette, font and density entries; the owner's `@` prefix searches the audit log;
  the new hits open the job history, the audit row or the Review tab; model-written hits say so.
- **Phone pass**: modal chat dock under 1024 px, 50 cards at a time, wrapped values left-aligned,
  chat rename, "still writing" and an abandoned-reply state.

Left open: the Calls scoreboard beside the docked chat at 1440 px still clips the header and
second line of "Followed" (the P&L figure shows; B76); the gateway log is rotated only when the
watchdog starts a gateway (B77). Not checked: a real crontab install, a gateway under the
watchdog, the real `docker compose up` path, view-as on the live book (one user), focus order in
a real browser.

## 14. Still open for the owner

1. Which flow sources (§9) are worth an adapter. Evaluated at M6
   (`docs/research/flow-sources-2026-12.md`): US Treasury TIC is public domain and fetchable
   (monthly, ~45 days late, by country, US securities only; recommended); India FPI/DII refused
   an honest client at NSE and NSDL; ETF creations from issuer sites are barred by their terms
   (SEC N-PORT is the clean route, 2–5 months old, unverified). Ledger B70.

Answered 2026-12-20: P5 go given; Postgres 19 after the 19.2 minor (B67); the design skills
help only once there is a UI, so none is installed now — the `unslop` audit is offered again at
the end of M0 and M7 and the three `emilkowalski` checks at M7 (B68).
