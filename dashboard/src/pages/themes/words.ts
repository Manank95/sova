import type { AttentionOut, WatchItemOut, WatchRate } from "../../api/types";
import { formatPct } from "../../lib/format";

/**
 * A GDELT coverage reading in words. The five stored states are five different facts
 * (lessons/0026): never read, answered with nothing, throttled, failed, and a real number.
 */
export function attentionWords(attention: AttentionOut): string {
  switch (attention.status) {
    case "ok":
      return `${attention.text || "coverage read"}${attention.fresh ? "" : " (read more than 36 hours ago)"}`;
    case "none":
      return "never read: GDELT has not been asked about this theme yet";
    case "empty":
      return "GDELT answered, with no matching coverage";
    case "throttled":
      return "GDELT throttled the last reading, so there is no number";
    case "error":
      return "the last GDELT reading failed";
    default:
      return `reading status: ${attention.status}`;
  }
}

/** One word per state, for a column that has to stay narrow; the sentence is the tooltip. */
export function attentionLabel(attention: AttentionOut): string {
  switch (attention.status) {
    case "ok":
      return typeof attention.coverage_ratio === "number" ? `${attention.coverage_ratio.toFixed(1)}x usual` : "no average yet";
    case "none":
      return "not read yet";
    case "empty":
      return "none found";
    case "throttled":
      return "reading refused";
    case "error":
      return "reading failed";
    default:
      return attention.status;
  }
}

export interface WatchWords {
  /** The resolved rate: hits over items that have run out. */
  headline: string;
  /** What is still open, and so not yet in the rate. */
  open: string;
}

/** The watch hit rate as the page states it. Null when there is no rate to state: the theme
 * has no watch item yet, or a plan delay withholds it (the caller knows which). */
export function watchWords(rate: WatchRate | null | undefined): WatchWords | null {
  if (!rate || rate.issued === 0) return null;
  const resolved = rate.hit + rate.missed;
  return {
    headline: rate.rate_resolved === null || resolved === 0 ? "none resolved yet" : `${formatPct(rate.rate_resolved * 100, 0)} hit, ${rate.hit} of ${resolved} resolved`,
    open: `${rate.open} still open`,
  };
}

export type WatchGroup = "hit" | "open" | "miss";

export const WATCH_GROUPS: readonly { group: WatchGroup; title: string; note: string }[] = [
  { group: "hit", title: "Hit", note: "a later headline matched the item inside its window" },
  { group: "open", title: "Open", note: "the window is still running" },
  { group: "miss", title: "Missed", note: "the window ran out with no match" },
];

/**
 * Watch items by how the hit rate counts them (`counts_as`), each group in the server's order
 * (newest first). An item a later analysis dropped still scores until its window ends, so it
 * stays in the group it counts in and is labelled there: the group sizes then equal the
 * numbers in the headline rate.
 */
export function groupWatch(items: readonly WatchItemOut[]): Record<WatchGroup, WatchItemOut[]> {
  const out: Record<WatchGroup, WatchItemOut[]> = { hit: [], open: [], miss: [] };
  for (const item of items) out[item.counts_as].push(item);
  return out;
}
