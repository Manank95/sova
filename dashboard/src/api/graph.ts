import { queryOptions } from "@tanstack/react-query";
import { getJson, v1 } from "./client";
import { query } from "./queries";
import type { GraphNeighborhood, GraphNodeType, GraphSearchOut, MapEventsOut, MapLinksOut, MapMarketsOut, MarketWindow } from "./types";

// Reads of the graph explorer and the world map (M6). Imported only by their lazy pages. The
// keys sit outside the activity topics on purpose: a graph or a map someone is reading
// changes when they ask (lessons/0029), not when the feed says a theme moved.
const MINUTE = 60_000;
const enc = encodeURIComponent;

export interface GraphParams {
  type: GraphNodeType;
  id: string;
  hops: number;
  /** Comma list of relation keys; absent: all. */
  relations?: string;
  since?: string;
  until?: string;
  includeDuplicates?: boolean;
}

export const graphQuery = ({ type, id, hops, relations, since, until, includeDuplicates }: GraphParams) =>
  queryOptions({
    queryKey: ["graph", "neighborhood", type, id, hops, relations ?? "", since ?? "", until ?? "", Boolean(includeDuplicates)],
    queryFn: ({ signal }) =>
      getJson<GraphNeighborhood>(v1(`/graph/neighborhood${query({ type, id, hops, relations, since, until, include_duplicates: includeDuplicates ? "true" : undefined })}`), signal),
    staleTime: 5 * MINUTE,
    refetchOnWindowFocus: false,
  });

export const graphSearchQuery = (q: string) =>
  queryOptions({
    queryKey: ["graph", "search", q],
    queryFn: ({ signal }) => getJson<GraphSearchOut>(v1(`/graph/search${query({ q })}`), signal),
    staleTime: MINUTE,
  });

export interface MapEventFilters {
  /** The window's length. The server ends it at the newest instant the viewer may read
   * (now, or a plan delay's cutoff), so a delay moves the window back instead of emptying it. */
  hours: number;
  minImportance?: number;
  theme?: string;
}

export const mapEventsQuery = ({ hours, minImportance, theme }: MapEventFilters) =>
  queryOptions({
    queryKey: ["map", "events", hours, minImportance ?? "", theme ?? ""],
    queryFn: ({ signal }) => getJson<MapEventsOut>(v1(`/map/events${query({ hours, min_importance: minImportance, theme })}`), signal),
    staleTime: 5 * MINUTE,
    refetchOnWindowFocus: false,
  });

export const mapMarketsQuery = (window: MarketWindow) =>
  queryOptions({
    queryKey: ["map", "markets", window],
    queryFn: ({ signal }) => getJson<MapMarketsOut>(v1(`/map/markets${query({ window })}`), signal),
    staleTime: 10 * MINUTE,
    refetchOnWindowFocus: false,
  });

export const mapLinksQuery = (theme: string) =>
  queryOptions({
    queryKey: ["map", "links", theme],
    queryFn: ({ signal }) => getJson<MapLinksOut>(v1(`/map/links?theme=${enc(theme)}`), signal),
    staleTime: 5 * MINUTE,
    refetchOnWindowFocus: false,
  });
