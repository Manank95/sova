import { useEffect, useState } from "react";
import type { SearchHit, SearchKind } from "../api/types";
import { parseReportId, type ReportRef } from "../pages/reports/reportRef";

export type SearchScope = "all" | "actions" | "instruments" | "themes";

export interface ParsedQuery {
  scope: SearchScope;
  /** The text without its prefix, trimmed. */
  text: string;
  /** The `kinds` filter for the server, when the prefix names one. */
  kinds?: string;
}

/** `>` limits to pages and actions, `$` to instruments, `#` to themes (plan §6.8). */
export function parseQuery(raw: string): ParsedQuery {
  const trimmed = raw.trimStart();
  const prefix = trimmed[0];
  const rest = trimmed.slice(1).trim();
  if (prefix === ">") return { scope: "actions", text: rest };
  if (prefix === "$") return { scope: "instruments", text: rest, kinds: "instrument" };
  if (prefix === "#") return { scope: "themes", text: rest, kinds: "theme" };
  return { scope: "all", text: raw.trim() };
}

/** The server is asked from two characters on. */
export const MIN_SEARCH = 2;
export const SEARCH_DEBOUNCE_MS = 200;

/** `value`, but only after it has stopped changing for `ms`. */
export function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** Where a search hit opens. `later` names the milestone that builds its screen. */
export type HitTarget =
  | { type: "strategy"; key: string }
  | { type: "instrument"; symbol: string }
  | { type: "chain"; kind: string; id: string }
  | { type: "theme"; id: string }
  /** `ref` is null when the id does not parse: the hit then opens the reports index. */
  | { type: "report"; ref: ReportRef | null }
  | { type: "sources"; source: string }
  | { type: "agent"; key: string }
  | { type: "graph"; nodeType: "entity"; id: string }
  | { type: "later"; milestone: string };

export function hitTarget(kind: SearchKind, hit: SearchHit): HitTarget {
  switch (kind) {
    case "strategy":
      return { type: "strategy", key: hit.ref.id };
    case "instrument":
      // The hit's label is the symbol; its id is the instrument row, which no route takes.
      return { type: "instrument", symbol: hit.label };
    case "prediction":
    case "event":
      return { type: "chain", kind, id: hit.ref.id };
    case "theme":
      return { type: "theme", id: hit.ref.id };
    case "agent":
      return { type: "agent", key: hit.ref.id };
    case "source":
      return { type: "sources", source: hit.ref.id };
    case "report": {
      // The id is the path after /reports/: "<kind>/<date>?market=US&variant=full".
      return { type: "report", ref: parseReportId(hit.ref.id) };
    }
    case "entity":
      // An entity has no page of its own: the graph centred on it (plan §6.8).
      return { type: "graph", nodeType: "entity", id: hit.ref.id };
    case "job":
      return { type: "later", milestone: "M7" };
  }
}

export const KIND_LABEL: Record<SearchKind, string> = {
  instrument: "Instruments",
  strategy: "Strategies",
  agent: "Agents",
  job: "Jobs",
  theme: "Themes",
  entity: "Entities",
  prediction: "Calls",
  event: "Events",
  source: "Sources",
  report: "Reports",
};

/** Case-insensitive: every word typed appears in the label or a keyword. */
export function matchesLocal(text: string, label: string, keywords: readonly string[] = []): boolean {
  const haystack = [label, ...keywords].join(" ").toLowerCase();
  return text
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((word) => haystack.includes(word));
}
