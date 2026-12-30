import type { Me } from "../api/types";
import type { IconName } from "../ui";

export type DestinationPath =
  | "/"
  | "/strategies"
  | "/portfolio"
  | "/manual"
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

/** Intelligence is one destination with its sub-page in the path (plan §6). */
const INTEL_PREFIXES = ["/intelligence", "/calls", "/themes", "/news", "/graph", "/map"];

/**
 * The left rail, in order. A destination is listed only when the viewer's sections (or admin
 * role) unlock it; the server enforces the same rule on the data (plan §4, §6).
 */
export const DESTINATIONS: readonly Destination[] = [
  { id: "desk", label: "Desk", to: "/", icon: "desk", owns: (path) => path === "/", allowed: (me) => has(me, "performance") },
  { id: "strategies", label: "Strategies", to: "/strategies", icon: "strategies", owns: under("/strategies"), allowed: (me) => has(me, "performance") },
  { id: "portfolio", label: "Portfolio", to: "/portfolio", icon: "portfolio", owns: under("/portfolio"), allowed: (me) => has(me, "portfolio") },
  // The owner's own account, traded by hand: never listed for anyone else, nor while previewing.
  { id: "manual", label: "Manual", to: "/manual", icon: "candles", owns: under("/manual"), allowed: (me) => me.is_admin && !me.viewing_as },
  { id: "intelligence", label: "Intelligence", to: "/intelligence", icon: "intelligence", owns: (path) => INTEL_PREFIXES.some((prefix) => under(prefix)(path)), allowed: (me) => has(me, "themes", "calls", "news") },
  { id: "reports", label: "Reports", to: "/reports", icon: "reports", owns: under("/reports"), allowed: (me) => has(me, "reports") },
  // Review: the owner's inbox, and the owner notes of anyone whose plan has memory (M4).
  { id: "review", label: "Review", to: "/review", icon: "review", owns: under("/review"), allowed: (me) => me.is_admin || me.memory === true },
  // Operations is the owner's, acting as themselves: an invited user never has it, and while
  // an admin previews someone it is not listed either (the API refuses `/ops/*` then).
  { id: "operations", label: "Operations", to: "/ops", icon: "operations", owns: under("/ops"), allowed: (me) => me.is_admin && !me.viewing_as },
  { id: "settings", label: "Settings", to: "/settings/display", icon: "settings", owns: under("/settings"), allowed: () => true },
];

/** How the rail groups its destinations; a group's name is shown when the rail is open.
 * Settings and the account are at the foot of the rail, outside the groups. */
export const RAIL_GROUPS: readonly { label: string | null; ids: readonly string[] }[] = [
  { label: null, ids: ["desk", "strategies", "portfolio", "manual"] },
  { label: "Intelligence", ids: ["intelligence"] },
  { label: "Records", ids: ["reports", "review", "operations"] },
];

export function destinationsFor(me: Me): Destination[] {
  return DESTINATIONS.filter((destination) => destination.allowed(me));
}

/** The phone tab bar shows these three; the rest sit behind "More" (plan §6.7). */
export const PHONE_TABS: readonly string[] = ["desk", "portfolio", "intelligence"];

/** The sections that are the shared engine's output: a plan can switch them off as one. */
const INTELLIGENCE_SECTIONS: readonly string[] = ["calls", "themes", "news"];

/** The plan includes intelligence (an admin always has it), as the server decides it. */
export function hasIntelligence(me: Me): boolean {
  return me.is_admin || me.capabilities.intelligence?.enabled === true;
}

/**
 * `me` with the sections the plan actually lets the viewer use. With intelligence switched
 * off the API refuses calls, themes and news whatever the grants say, so the shell drops
 * them once here and every screen that asks `me.sections` follows: the Intelligence
 * destination, the Desk panels, the palette.
 */
export function withPlan(me: Me): Me {
  if (hasIntelligence(me)) return me;
  return { ...me, sections: me.sections.filter((section) => !INTELLIGENCE_SECTIONS.includes(section)) };
}

/** Chat exists for a viewer whose plan includes it, acting as themselves: the server refuses
 * chat while another person is being previewed, so no chat control is shown then. */
export function chatEnabled(me: Me): boolean {
  return me.capabilities.chat?.enabled === true && !me.viewing_as;
}
