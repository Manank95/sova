import type { Me } from "../api/types";
import type { IconName } from "../ui";

export type DestinationPath =
  | "/"
  | "/strategies"
  | "/portfolio"
  | "/intelligence"
  | "/reports"
  | "/review"
  | "/ops"
  | "/settings/display";

export interface Destination {
  id: string;
  label: string;
  to: DestinationPath;
  icon: IconName;
  /** Whether the current path belongs to this destination. */
  owns: (path: string) => boolean;
  allowed: (me: Me) => boolean;
}

const has = (me: Me, ...sections: string[]) => sections.some((section) => me.sections.includes(section));
const under = (prefix: string) => (path: string) => path === prefix || path.startsWith(`${prefix}/`);

/**
 * The left rail, in order. A destination is listed only when the viewer's sections (or admin
 * role) unlock it; the server enforces the same rule on the data (plan §4, §6).
 */
export const DESTINATIONS: readonly Destination[] = [
  { id: "desk", label: "Desk", to: "/", icon: "desk", owns: (path) => path === "/", allowed: (me) => has(me, "performance") },
  { id: "strategies", label: "Strategies", to: "/strategies", icon: "strategies", owns: under("/strategies"), allowed: (me) => has(me, "performance") },
  { id: "portfolio", label: "Portfolio", to: "/portfolio", icon: "portfolio", owns: under("/portfolio"), allowed: (me) => has(me, "portfolio") },
  { id: "intelligence", label: "Intelligence", to: "/intelligence", icon: "intelligence", owns: under("/intelligence"), allowed: (me) => has(me, "themes", "calls", "news") },
  { id: "reports", label: "Reports", to: "/reports", icon: "reports", owns: under("/reports"), allowed: (me) => has(me, "reports") },
  { id: "review", label: "Review", to: "/review", icon: "review", owns: under("/review"), allowed: (me) => me.is_admin },
  { id: "operations", label: "Operations", to: "/ops", icon: "operations", owns: under("/ops"), allowed: (me) => me.is_admin },
  { id: "settings", label: "Settings", to: "/settings/display", icon: "settings", owns: under("/settings"), allowed: () => true },
];

export function destinationsFor(me: Me): Destination[] {
  return DESTINATIONS.filter((destination) => destination.allowed(me));
}

/** The phone tab bar shows these three; the rest sit behind "More" (plan §6.7). */
export const PHONE_TABS: readonly string[] = ["desk", "portfolio", "intelligence"];

export function chatEnabled(me: Me): boolean {
  return me.capabilities.chat?.enabled === true;
}
