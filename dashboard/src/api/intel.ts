import { queryOptions } from "@tanstack/react-query";
import { getJson, v1 } from "./client";
import { keys, pages, query } from "./queries";
import type {
  CalibrationOut,
  CallFacets,
  EventDetail,
  EventFacets,
  EventPage,
  LedgerPage,
  PredictionDetail,
  ReportIndex,
  ReportOut,
  ScoreboardBy,
  ScoreboardOut,
  SourcesOut,
  ThemeDetail,
  ThemeDuplicatesOut,
  ThemeEventPage,
  ThemesOut,
  ThemeStatus,
  ThemeWatchOut,
  TickerOut,
} from "./types";

// Reads of the intelligence views and the reports (plan §6.4, §6.5). Every key starts with
// its activity topic (`calls`, `themes`, `news`), so one item on the feed refetches the group.
const MINUTE = 60_000;
const FACETS_STALE = 10 * MINUTE;
const enc = encodeURIComponent;

// ---- calls
/** Calls made with owner notes in the prompt (M4): only those, or only the others. */
export type Steered = "only" | "none";

export interface ScoreboardFilters {
  by: ScoreboardBy;
  /** ISO instant: calls registered from here. */
  since?: string;
  market?: string;
  steered?: Steered;
}

export const scoreboardQuery = ({ by, since, market, steered }: ScoreboardFilters) =>
  queryOptions({
    queryKey: [...keys.calls, "scoreboard", by, since ?? "", market ?? "", steered ?? ""],
    queryFn: ({ signal }) => getJson<ScoreboardOut>(v1(`/scoreboard${query({ by, since, market, steered })}`), signal),
    refetchInterval: 5 * MINUTE,
  });

export const calibrationQuery = ({ by, since, market, steered }: ScoreboardFilters, key: string) =>
  queryOptions({
    queryKey: [...keys.calls, "calibration", by, key, since ?? "", market ?? "", steered ?? ""],
    queryFn: ({ signal }) => getJson<CalibrationOut>(v1(`/calibration${query({ [by]: key, since, market, steered })}`), signal),
  });

export interface LedgerFilters {
  status?: string;
  agent?: string;
  strategy?: string;
  symbol?: string;
  market?: string;
  direction?: string;
  theme?: string;
  steered?: Steered;
}

/** The predictions ledger, newest first. `limit` is the page size. */
export const ledgerQuery = ({ status, agent, strategy, symbol, market, direction, theme, steered }: LedgerFilters, limit?: number) =>
  pages<LedgerPage>([...keys.calls, "ledger"], "/predictions", { status, agent, strategy, symbol, market, direction, theme, steered, limit });

/** Open calls, soonest horizon first: the Desk's "Calls maturing" panel. */
export const maturingCallsQuery = (limit: number) =>
  queryOptions({
    queryKey: [...keys.calls, "maturing", limit],
    queryFn: ({ signal }) => getJson<LedgerPage>(v1(`/predictions${query({ order: "horizon_asc", limit })}`), signal),
    refetchInterval: 5 * MINUTE,
  });

/** The values the ledger's and the scoreboard's filters can take, with their counts. Kept
 * out of the `calls` topic: a new call does not need the lists re-read at once. */
export const callFacetsQuery = queryOptions({
  queryKey: ["facets", "calls"],
  queryFn: ({ signal }) => getJson<CallFacets>(v1("/calls/facets"), signal),
  staleTime: FACETS_STALE,
});

export const predictionQuery = (id: string) =>
  queryOptions({
    queryKey: [...keys.calls, "prediction", id],
    queryFn: ({ signal }) => getJson<PredictionDetail>(v1(`/predictions/${enc(id)}`), signal),
    staleTime: MINUTE,
  });

// ---- themes
export const themesQuery = (status: ThemeStatus, q?: string) =>
  queryOptions({
    queryKey: [...keys.themes, "list", status, q ?? ""],
    queryFn: ({ signal }) => getJson<ThemesOut>(v1(`/themes${query({ status, q })}`), signal),
    refetchInterval: 5 * MINUTE,
  });

export const themeQuery = (id: string) =>
  queryOptions({
    queryKey: [...keys.themes, "detail", id],
    queryFn: ({ signal }) => getJson<ThemeDetail>(v1(`/themes/${enc(id)}`), signal),
  });

export const themeWatchQuery = (id: string) =>
  queryOptions({
    queryKey: [...keys.themes, "watch", id],
    queryFn: ({ signal }) => getJson<ThemeWatchOut>(v1(`/themes/${enc(id)}/watch`), signal),
  });

export const themeEventsQuery = (id: string) => pages<ThemeEventPage>([...keys.themes, "events", id], `/themes/${enc(id)}/events`, {});

export const themeDuplicatesQuery = queryOptions({
  queryKey: [...keys.themes, "duplicates"],
  queryFn: ({ signal }) => getJson<ThemeDuplicatesOut>(v1("/themes/duplicates"), signal),
  staleTime: MINUTE,
});

// ---- news
export interface EventFilters {
  since?: string;
  min_importance?: number;
  theme?: string;
  symbol?: string;
  country?: string;
  source?: string;
  type?: string;
  q?: string;
  /** "false": still waiting for triage; "all": both; absent: the triaged stream. */
  triaged?: "false" | "all";
}

const eventParams = ({ since, min_importance, theme, symbol, country, source, type, q, triaged }: EventFilters) => ({ since, min_importance, theme, symbol, country, source, type, q, triaged });

/**
 * The loaded stream. Its key is NOT under `news` on purpose: a new triaged event must not
 * refetch and reorder rows someone is reading. `eventsHeadQuery` watches for what is new.
 */
export const eventsQuery = (filters: EventFilters) => pages<EventPage>(["news-stream"], "/events", eventParams(filters));

export const HEAD_SIZE = 25;

/** The newest rows for the same filters, refetched on the `news` topic. */
export const eventsHeadQuery = (filters: EventFilters) =>
  queryOptions({
    queryKey: [...keys.news, "head", eventParams(filters)],
    queryFn: ({ signal }) => getJson<EventPage>(v1(`/events${query({ ...eventParams(filters), limit: HEAD_SIZE })}`), signal),
    refetchInterval: 2 * MINUTE,
  });

export const eventQuery = (id: string) =>
  queryOptions({
    queryKey: [...keys.news, "event", id],
    queryFn: ({ signal }) => getJson<EventDetail>(v1(`/events/${enc(id)}`), signal),
    staleTime: MINUTE,
  });

export const eventFacetsQuery = queryOptions({
  queryKey: ["facets", "events"],
  queryFn: ({ signal }) => getJson<EventFacets>(v1("/events/facets"), signal),
  staleTime: FACETS_STALE,
});

export const tickerQuery = queryOptions({
  queryKey: [...keys.news, "ticker"],
  queryFn: ({ signal }) => getJson<TickerOut>(v1("/events/ticker"), signal),
  refetchInterval: 5 * MINUTE,
});

export const sourcesQuery = queryOptions({
  queryKey: [...keys.news, "sources"],
  queryFn: ({ signal }) => getJson<SourcesOut>(v1("/sources"), signal),
  staleTime: MINUTE,
});

// ---- reports
export const reportsQuery = (kind?: string) =>
  queryOptions({
    queryKey: [...keys.reports, "index", kind ?? ""],
    queryFn: ({ signal }) => getJson<ReportIndex>(v1(`/reports${query({ kind })}`), signal),
    staleTime: MINUTE,
  });

export const reportQuery = (kind: string, date: string, market?: string, variant?: string) =>
  queryOptions({
    queryKey: [...keys.reports, "one", kind, date, market ?? "", variant ?? ""],
    queryFn: ({ signal }) => getJson<ReportOut>(v1(`/reports/${enc(kind)}/${enc(date)}${query({ market, variant })}`), signal),
    staleTime: 5 * MINUTE,
  });

export const strategyReportsQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "reports"],
    queryFn: ({ signal }) => getJson<ReportIndex>(v1(`/strategies/${enc(key)}/reports`), signal),
    staleTime: MINUTE,
  });
