import { humanize } from "../../lib/format";

export interface ReportRef {
  kind: string;
  date: string;
  market?: string;
  variant?: string;
}

/**
 * A report id as the API and search hits carry it: `<kind>/<date>` plus `?market=` and
 * `&variant=` when the report has them. Null when the text is not of that shape.
 */
export function parseReportId(id: string): ReportRef | null {
  const [path = "", queryText = ""] = id.split("?", 2);
  const [kind, date, ...rest] = path.split("/");
  if (!kind || !date || rest.length > 0 || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const params = new URLSearchParams(queryText);
  return { kind, date, market: params.get("market") ?? undefined, variant: params.get("variant") ?? undefined };
}

/** "Macro event", "Weekly review": the kind as words. */
export function kindLabel(kind: string): string {
  const words = humanize(kind);
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const day = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** A report's own date (a calendar day, not a moment): "Fri, 18 Dec 2026". */
export function reportDay(date: string): string {
  const parsed = new Date(`${date}T00:00:00Z`);
  return Number.isNaN(parsed.getTime()) ? date : day.format(parsed);
}

export function sizeWords(bytes: number): string {
  return bytes < 1024 ? `${bytes} bytes` : `${(bytes / 1024).toFixed(bytes < 10_240 ? 1 : 0)} KB`;
}
