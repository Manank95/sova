import { createRootRoute, createRoute, createRouter, lazyRouteComponent, redirect, type RouterHistory } from "@tanstack/react-router";
import { createElement } from "react";
import { Shell } from "./shell/Shell";
import type { IconName } from "./ui";

const text = (value: unknown): string | undefined => (typeof value === "string" && value !== "" ? value : undefined);
/** A search param limited to a known set; anything else falls back to "absent". */
const oneOf = <T extends string>(value: unknown, allowed: readonly T[]): T | undefined => (allowed.includes(value as T) ? (value as T) : undefined);

export const RANGES = ["1m", "3m", "6m", "ytd", "all"] as const;
const STRATEGY_TABS = ["performance", "positions", "decisions", "calls", "config", "backtests", "spec"] as const;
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

// Code-based routes; each page is its own chunk, loaded when its route is first visited.
// `chain` belongs to the root, so the audit drawer opens over any page and its address can be
// pasted (plan §6.6).
const root = createRootRoute({
  component: Shell,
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

const settings = createRoute({
  getParentRoute: () => root,
  path: "/settings",
  beforeLoad: () => {
    throw redirect({ to: "/settings/display" });
  },
});

const PendingPage = lazyRouteComponent(() => import("./pages/Pending"));

/** A destination that a later milestone builds: an honest empty state, no sample data. */
function pending<TPath extends string>(path: TPath, title: string, milestone: string, icon: IconName, body: string) {
  return createRoute({
    getParentRoute: () => root,
    path,
    component: () => createElement(PendingPage, { title, milestone, icon, body }),
  });
}

const routeTree = root.addChildren([
  desk,
  settings,
  settingsDisplay,
  strategies,
  strategy,
  portfolio,
  instrument,
  pending("/intelligence", "Intelligence", "M2", "intelligence", "The calls scoreboard and ledger, themes with their watch lists, and the triaged news stream. The graph and the map follow in M6."),
  pending("/reports", "Reports", "M2", "reports", "The long-form reports by kind and date, set for reading."),
  pending("/review", "Review", "M4", "review", "One inbox for everything waiting on your yes or no: memory proposals, staged skill versions, parameter and allocation proposals."),
  pending("/ops", "Operations", "M7", "operations", "Jobs, cost by agent and model, data quality and the audit log. Worker health and today's model spend are in the top bar now."),
  pending("/settings/access", "Access", "M7", "settings", "Who sees which sections, report kinds and amounts, and each person's plan."),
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
