import type { Me } from "../../api/types";

export type IntelPath = "/calls" | "/themes" | "/news" | "/graph" | "/map";

export interface IntelPage {
  id: "calls" | "themes" | "news" | "graph" | "map";
  label: string;
  to: IntelPath;
  /** Any one of these sections unlocks it; the server enforces the same on the data (plan §4).
   * The graph starts from an event or entity (news), a theme (themes) or a call (calls); the
   * map's layers are event heat (news), market move (performance) and theme overlay (themes). */
  sections: readonly string[];
}

/** The Intelligence sub-pages, in the order of the sub-navigation. */
export const INTEL_PAGES: readonly IntelPage[] = [
  { id: "calls", label: "Calls", to: "/calls", sections: ["calls"] },
  { id: "themes", label: "Themes", to: "/themes", sections: ["themes"] },
  { id: "news", label: "News", to: "/news", sections: ["news"] },
  { id: "graph", label: "Graph", to: "/graph", sections: ["news", "themes", "calls"] },
  { id: "map", label: "Map", to: "/map", sections: ["news", "performance", "themes"] },
];

export function intelPagesFor(me: Me): IntelPage[] {
  return INTEL_PAGES.filter((page) => page.sections.some((section) => me.sections.includes(section)));
}
