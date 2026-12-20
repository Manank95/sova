import { createRootRoute, createRoute, createRouter, lazyRouteComponent, redirect, type RouterHistory } from "@tanstack/react-router";
import { createElement } from "react";
import { Shell } from "./shell/Shell";
import type { IconName } from "./ui";

// Code-based routes; each page is its own chunk, loaded when its route is first visited.
const root = createRootRoute({ component: Shell });

const desk = createRoute({
  getParentRoute: () => root,
  path: "/",
  component: lazyRouteComponent(() => import("./pages/Desk")),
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
  pending("/strategies", "Strategies", "M1", "strategies", "Each strategy against its benchmark and null, with its positions, decisions and the risk checks behind them. Until then the strategy board on the Desk lists every strategy."),
  pending("/portfolio", "Portfolio", "M1", "portfolio", "Holdings, exposure against each risk cap, the allocation bars and the order blotter."),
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
