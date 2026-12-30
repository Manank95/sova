import { createRootRoute, createRoute, createRouter, lazyRouteComponent, redirect, type RouterHistory } from "@tanstack/react-router";
import { NotFound } from "./shell/NotFound";
import { Shell } from "./shell/Shell";

const text = (value: unknown): string | undefined => (typeof value === "string" && value !== "" ? value : undefined);
/** A search param limited to a known set; anything else falls back to "absent". */
const oneOf = <T extends string>(value: unknown, allowed: readonly T[]): T | undefined => (allowed.includes(value as T) ? (value as T) : undefined);

export const RANGES = ["1m", "3m", "6m", "ytd", "all"] as const;
const STRATEGY_TABS = ["performance", "positions", "decisions", "calls", "config", "backtests", "spec", "reports"] as const;
const PORTFOLIO_TABS = ["overview", "positions", "allocation", "blotter", "limits"] as const;
const GROUPINGS = ["strategy", "market", "currency"] as const;
const EXPOSURES = ["strategy", "market", "currency", "theme", "instrument"] as const;
const BLOTTERS = ["orders", "fills", "lots"] as const;
export const INTERVALS = ["1d", "5m"] as const;
type Range = (typeof RANGES)[number];
export type StrategyTab = (typeof STRATEGY_TABS)[number];
export type PortfolioTab = (typeof PORTFOLIO_TABS)[number];
export interface PortfolioSearch {
  tab?: PortfolioTab;
  range?: Range;
  group?: (typeof GROUPINGS)[number];
  by?: (typeof EXPOSURES)[number];
  blotter?: (typeof BLOTTERS)[number];
  strategy?: string;
  symbol?: string;
  status?: string;
}

/** A number inside [lo, hi]; anything else is "absent". */
const within = (value: unknown, lo: number, hi: number): number | undefined => {
  const number = typeof value === "number" ? value : typeof value === "string" && value !== "" ? Number(value) : NaN;
  return Number.isFinite(number) && number >= lo && number <= hi ? number : undefined;
};

// `skill_version` (M5) is the owner's: the page offers it to an admin only, the API refuses others.
const SCORE_BY = ["agent", "strategy", "skill_version"] as const;
export const SINCE = ["30d", "90d", "1y"] as const;
const THEME_STATUS = ["active", "dormant", "all"] as const;
const THEME_TABS = ["watch", "calls", "events", "coverage", "history"] as const;
const NEWS_TABS = ["stream", "sources"] as const;
const NEWS_TRIAGE = ["waiting", "all"] as const;
export const NEWS_RANGES = ["24h", "3d", "7d", "30d"] as const;
export type ThemeTab = (typeof THEME_TABS)[number];
export type NewsTab = (typeof NEWS_TABS)[number];
export const STEERED = ["only", "none"] as const;
export interface CallsSearch {
  by?: (typeof SCORE_BY)[number];
  since?: (typeof SINCE)[number];
  market?: string;
  /** The scoreboard row that is open. */
  row?: string;
  status?: string;
  agent?: string;
  strategy?: string;
  symbol?: string;
  direction?: string;
  theme?: string;
  /** Calls made with owner notes in the prompt (M4): only those, or none of them. */
  steered?: (typeof STEERED)[number];
}
export interface NewsSearch {
  tab?: NewsTab;
  /** Minimum importance, 0 to 1. */
  min?: number;
  range?: (typeof NEWS_RANGES)[number];
  theme?: string;
  symbol?: string;
  country?: string;
  source?: string;
  type?: string;
  q?: string;
  /** Absent: the triaged stream. "waiting": not triaged yet. "all": both. */
  triage?: (typeof NEWS_TRIAGE)[number];
}

// Code-based routes; each page is its own chunk, loaded when its route is first visited.
// `chain` belongs to the root, so the audit drawer opens over any page and its address can be
// pasted (plan §6.6).
const root = createRootRoute({
  component: Shell,
  notFoundComponent: NotFound,
  validateSearch: (search: Record<string, unknown>): { chain?: string } => ({ chain: text(search.chain) }),
});

const desk = createRoute({
  getParentRoute: () => root,
  path: "/",
  component: lazyRouteComponent(() => import("./pages/Desk")),
});

const strategies = createRoute({
  getParentRoute: () => root,
  path: "/strategies",
  validateSearch: (search: Record<string, unknown>): { q?: string; status?: string; market?: string; family?: string } => ({
    q: text(search.q),
    status: text(search.status),
    market: text(search.market),
    family: text(search.family),
  }),
  component: lazyRouteComponent(() => import("./pages/Strategies")),
});

const strategy = createRoute({
  getParentRoute: () => root,
  path: "/strategies/$key",
  validateSearch: (search: Record<string, unknown>): { tab?: StrategyTab; range?: Range; status?: string } => ({
    tab: oneOf(search.tab, STRATEGY_TABS),
    range: oneOf(search.range, RANGES),
    status: text(search.status),
  }),
  component: lazyRouteComponent(() => import("./pages/Strategy")),
});

const portfolio = createRoute({
  getParentRoute: () => root,
  path: "/portfolio",
  validateSearch: (search: Record<string, unknown>): PortfolioSearch => ({
    tab: oneOf(search.tab, PORTFOLIO_TABS),
    range: oneOf(search.range, RANGES),
    group: oneOf(search.group, GROUPINGS),
    by: oneOf(search.by, EXPOSURES),
    blotter: oneOf(search.blotter, BLOTTERS),
    strategy: text(search.strategy),
    symbol: text(search.symbol),
    status: text(search.status),
  }),
  component: lazyRouteComponent(() => import("./pages/Portfolio")),
});

// The owner's manual account. `symbol` is the one in the order ticket, so it can be linked.
const manual = createRoute({
  getParentRoute: () => root,
  path: "/manual",
  validateSearch: (search: Record<string, unknown>): { symbol?: string } => ({ symbol: text(search.symbol)?.slice(0, 20) }),
  component: lazyRouteComponent(() => import("./pages/Manual")),
});

const instrument = createRoute({
  getParentRoute: () => root,
  path: "/instruments/$symbol",
  validateSearch: (search: Record<string, unknown>): { exchange?: string; interval?: (typeof INTERVALS)[number]; range?: string } => ({
    exchange: text(search.exchange),
    interval: oneOf(search.interval, INTERVALS),
    range: text(search.range),
  }),
  component: lazyRouteComponent(() => import("./pages/Instrument")),
});

const settingsDisplay = createRoute({
  getParentRoute: () => root,
  path: "/settings/display",
  component: lazyRouteComponent(() => import("./pages/SettingsDisplay")),
});

// The Access screen itself is built with logins in P6; until then the page says how people
// are managed and lists them read-only for the owner (M7).
const settingsAccess = createRoute({
  getParentRoute: () => root,
  path: "/settings/access",
  component: lazyRouteComponent(() => import("./pages/SettingsAccess")),
});

const settings = createRoute({
  getParentRoute: () => root,
  path: "/settings",
  beforeLoad: () => {
    throw redirect({ to: "/settings/display" });
  },
});

// ---- intelligence (plan §6.4): the sub-page is the path, its filters are search params.
const intelligence = createRoute({
  getParentRoute: () => root,
  path: "/intelligence",
  component: lazyRouteComponent(() => import("./pages/Intelligence")),
});

const calls = createRoute({
  getParentRoute: () => root,
  path: "/calls",
  validateSearch: (search: Record<string, unknown>): CallsSearch => ({
    by: oneOf(search.by, SCORE_BY),
    since: oneOf(search.since, SINCE),
    market: text(search.market),
    row: text(search.row),
    status: text(search.status),
    agent: text(search.agent),
    strategy: text(search.strategy),
    symbol: text(search.symbol),
    direction: text(search.direction),
    theme: text(search.theme),
    steered: oneOf(search.steered, STEERED),
  }),
  component: lazyRouteComponent(() => import("./pages/Calls")),
});

const themes = createRoute({
  getParentRoute: () => root,
  path: "/themes",
  validateSearch: (search: Record<string, unknown>): { status?: (typeof THEME_STATUS)[number]; q?: string } => ({
    status: oneOf(search.status, THEME_STATUS),
    q: text(search.q),
  }),
  component: lazyRouteComponent(() => import("./pages/Themes")),
});

const theme = createRoute({
  getParentRoute: () => root,
  path: "/themes/$id",
  validateSearch: (search: Record<string, unknown>): { tab?: ThemeTab } => ({ tab: oneOf(search.tab, THEME_TABS) }),
  component: lazyRouteComponent(() => import("./pages/Theme")),
});

const news = createRoute({
  getParentRoute: () => root,
  path: "/news",
  validateSearch: (search: Record<string, unknown>): NewsSearch => ({
    tab: oneOf(search.tab, NEWS_TABS),
    min: within(search.min, 0.05, 1),
    range: oneOf(search.range, NEWS_RANGES),
    theme: text(search.theme),
    symbol: text(search.symbol),
    country: text(search.country),
    source: text(search.source),
    type: text(search.type),
    q: text(search.q),
    triage: oneOf(search.triage, NEWS_TRIAGE),
  }),
  component: lazyRouteComponent(() => import("./pages/News")),
});

// ---- graph and map (M6): every choice is in the address, so a view is a link. Each page is
// its own chunk, and sigma / d3-geo load only with them.
export const GRAPH_TYPES = ["event", "entity", "theme", "prediction"] as const;
export type GraphType = (typeof GRAPH_TYPES)[number];
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const day = (value: unknown): string | undefined => (typeof value === "string" && DAY.test(value) ? value : undefined);
export interface GraphSearch {
  type?: GraphType;
  id?: string;
  /** 1 to 3; absent: 2. */
  hops?: number;
  /** Comma list of relation keys; absent: every relation. */
  relations?: string;
  /** YYYY-MM-DD, inclusive: limits events and calls. */
  since?: string;
  until?: string;
  /** "1": show folded near-duplicate events. */
  dups?: "1";
  /** "list": the table view instead of the canvas. "flow": columns, on trial (graph/flow.ts). */
  view?: "list" | "flow";
  /** The selected node's key ("event:<id>"). */
  node?: string;
}
const graph = createRoute({
  getParentRoute: () => root,
  path: "/graph",
  validateSearch: (search: Record<string, unknown>): GraphSearch => ({
    type: oneOf(search.type, GRAPH_TYPES),
    id: text(search.id),
    hops: within(search.hops, 1, 3),
    relations: text(search.relations),
    since: day(search.since),
    until: day(search.until),
    dups: search.dups === "1" || search.dups === 1 ? "1" : undefined,
    view: oneOf(search.view, ["list", "flow"] as const),
    node: text(search.node),
  }),
  component: lazyRouteComponent(() => import("./pages/Graph")),
});

export const MAP_LAYERS = ["events", "markets", "themes"] as const;
export const MAP_RANGES = ["24h", "7d", "30d", "90d"] as const;
export const MARKET_WINDOWS = ["1d", "5d", "20d"] as const;
export interface MapSearch {
  /** Absent: event heat. */
  layer?: (typeof MAP_LAYERS)[number];
  /** Event heat window; absent: 7 days. */
  range?: (typeof MAP_RANGES)[number];
  /** Market move window; absent: 5 sessions. */
  window?: (typeof MARKET_WINDOWS)[number];
  theme?: string;
  /** The selected country, ISO alpha-2. */
  country?: string;
  /** "table": the table view instead of the map. */
  view?: "table";
}
const map = createRoute({
  getParentRoute: () => root,
  path: "/map",
  validateSearch: (search: Record<string, unknown>): MapSearch => ({
    layer: oneOf(search.layer, MAP_LAYERS),
    range: oneOf(search.range, MAP_RANGES),
    window: oneOf(search.window, MARKET_WINDOWS),
    theme: text(search.theme),
    country: typeof search.country === "string" && /^[A-Za-z]{2}$/.test(search.country) ? search.country.toUpperCase() : undefined,
    view: search.view === "table" ? "table" : undefined,
  }),
  component: lazyRouteComponent(() => import("./pages/Map")),
});

const reports = createRoute({
  getParentRoute: () => root,
  path: "/reports",
  validateSearch: (search: Record<string, unknown>): { kind?: string } => ({ kind: text(search.kind) }),
  component: lazyRouteComponent(() => import("./pages/Reports")),
});

const report = createRoute({
  getParentRoute: () => root,
  path: "/reports/$kind/$date",
  validateSearch: (search: Record<string, unknown>): { market?: string; variant?: string } => ({ market: text(search.market), variant: text(search.variant) }),
  component: lazyRouteComponent(() => import("./pages/Report")),
});

// M5 adds the weekly review's queues: skill versions, parameters and allocation, its runs.
export const REVIEW_TABS = ["waiting", "skills", "tuning", "runs", "notes", "history"] as const;
export type ReviewTab = (typeof REVIEW_TABS)[number];
const review = createRoute({
  getParentRoute: () => root,
  path: "/review",
  validateSearch: (search: Record<string, unknown>): { tab?: ReviewTab } => ({ tab: oneOf(search.tab, REVIEW_TABS) }),
  component: lazyRouteComponent(() => import("./pages/Review")),
});

// One skill version (M5): its text, the diff against the version in force, its evidence and
// trial, Activate and Reject. Owner only; its own chunk.
const skillVersion = createRoute({
  getParentRoute: () => root,
  path: "/review/skill-versions/$id",
  component: lazyRouteComponent(() => import("./pages/SkillVersion")),
});

// Chat history. `session` names the open conversation ("new": one not started yet).
const chat = createRoute({
  getParentRoute: () => root,
  path: "/chat",
  validateSearch: (search: Record<string, unknown>): { session?: string } => ({ session: text(search.session) }),
  component: lazyRouteComponent(() => import("./pages/Chat")),
});

// ---- operations (M7, admin). The open tab, the open job, the cost view and every audit-log
// filter are in the address, so a view (and a search hit) is a link. Its own chunk.
export const OPS_TABS = ["jobs", "doctor", "cost", "quality", "audit", "activity"] as const;
export type OpsTab = (typeof OPS_TABS)[number];
export const COST_RANGES = ["today", "7d", "30d", "month"] as const;
export const COST_BY = ["agent", "model", "day", "user"] as const;
export const ACTIVITY_GROUPS = ["runs", "trading", "calls", "news", "review", "audit"] as const;
const whole = (value: unknown): number | undefined => {
  const number = within(value, 1, Number.MAX_SAFE_INTEGER);
  return number !== undefined && Number.isInteger(number) ? number : undefined;
};
/** A filter value as the API accepts it: trimmed, at most `max` characters. */
const short = (value: unknown, max: number): string | undefined => {
  const trimmed = typeof value === "string" ? value.trim() : typeof value === "number" ? String(value) : "";
  return trimmed === "" ? undefined : trimmed.slice(0, max);
};
export interface OpsSearch {
  tab?: OpsTab;
  /** Jobs: the job whose run history is open. */
  job?: string;
  /** Cost: absent is today, by agent. */
  range?: (typeof COST_RANGES)[number];
  by?: (typeof COST_BY)[number];
  /** Audit log filters. `actor`: a kind (user, agent, system, risk_engine) or an exact id;
   * `action`: exact, or a prefix ending in `*`; `since` / `until`: YYYY-MM-DD (UTC days);
   * `id`: one pasted row id. */
  actor?: string;
  action?: string;
  object_type?: string;
  object_id?: string;
  since?: string;
  until?: string;
  id?: number;
  /** Audit log: the row whose before / after / context is open. */
  row?: number;
  /** Activity: the group of kinds shown; absent is all of them. */
  kinds?: (typeof ACTIVITY_GROUPS)[number];
}
const ops = createRoute({
  getParentRoute: () => root,
  path: "/ops",
  validateSearch: (search: Record<string, unknown>): OpsSearch => ({
    tab: oneOf(search.tab, OPS_TABS),
    job: short(search.job, 100),
    range: oneOf(search.range, COST_RANGES),
    by: oneOf(search.by, COST_BY),
    actor: short(search.actor, 100),
    action: short(search.action, 100),
    object_type: short(search.object_type, 60),
    object_id: short(search.object_id, 100),
    since: day(search.since),
    until: day(search.until),
    id: whole(search.id),
    row: whole(search.row),
    kinds: oneOf(search.kinds, ACTIVITY_GROUPS),
  }),
  component: lazyRouteComponent(() => import("./pages/Ops")),
});

const routeTree = root.addChildren([
  desk,
  settings,
  settingsDisplay,
  settingsAccess,
  strategies,
  strategy,
  portfolio,
  manual,
  instrument,
  intelligence,
  calls,
  themes,
  theme,
  news,
  graph,
  map,
  reports,
  report,
  review,
  skillVersion,
  chat,
  ops,
]);

/** The app's router. Tests pass a memory history; the browser uses the address bar. */
export function createAppRouter(history?: RouterHistory) {
  return createRouter({ routeTree, history, defaultPreload: "intent", scrollRestoration: true });
}

export type AppRouter = ReturnType<typeof createAppRouter>;

declare module "@tanstack/react-router" {
  interface Register {
    router: AppRouter;
  }
}
