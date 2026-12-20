import type { Me } from "../../api/types";

export type IntelPath = "/calls" | "/themes" | "/news" | "/graph" | "/map";

export interface IntelPage {
  id: "calls" | "themes" | "news" | "graph" | "map";
  label: string;
  to: IntelPath;
  /** The section that unlocks it; the server enforces the same on the data (plan §4). */
  section: string;
}

/** The Intelligence sub-pages, in the order of the sub-navigation. */
export const INTEL_PAGES: readonly IntelPage[] = [
  { id: "calls", label: "Calls", to: "/calls", section: "calls" },
  { id: "themes", label: "Themes", to: "/themes", section: "themes" },
  { id: "news", label: "News", to: "/news", section: "news" },
  { id: "graph", label: "Graph", to: "/graph", section: "themes" },
  { id: "map", label: "Map", to: "/map", section: "themes" },
];

export function intelPagesFor(me: Me): IntelPage[] {
  return INTEL_PAGES.filter((page) => me.sections.includes(page.section));
}
