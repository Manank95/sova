import { queryOptions } from "@tanstack/react-query";
import { getJson, v1 } from "./client";
import type {
  ActivityItem,
  AttentionItem,
  DeskSummary,
  MarketSession,
  Me,
  OpsHealth,
  StrategyRow,
  UserWithAccess,
} from "./types";

// Query keys are grouped so one activity topic can invalidate a whole group
// (src/api/activity.ts). The intervals are a backstop; the stream is what keeps the Desk live.
const MINUTE = 60_000;

export const keys = {
  me: ["me"] as const,
  sessions: ["markets", "sessions"] as const,
  deskSummary: ["desk", "summary"] as const,
  deskAttention: ["desk", "attention"] as const,
  deskTimeline: ["desk", "timeline"] as const,
  strategies: ["strategies"] as const,
  opsHealth: ["ops", "health"] as const,
  users: ["users"] as const,
};

export const meQuery = queryOptions({
  queryKey: keys.me,
  queryFn: ({ signal }) => getJson<Me>(v1("/me"), signal),
  staleTime: 5 * MINUTE,
});

export const sessionsQuery = queryOptions({
  queryKey: keys.sessions,
  queryFn: ({ signal }) => getJson<MarketSession[]>(v1("/markets/sessions"), signal),
  refetchInterval: MINUTE,
});

export const deskSummaryQuery = queryOptions({
  queryKey: keys.deskSummary,
  queryFn: ({ signal }) => getJson<DeskSummary>(v1("/desk/summary"), signal),
  refetchInterval: MINUTE,
});

export const deskAttentionQuery = queryOptions({
  queryKey: keys.deskAttention,
  queryFn: ({ signal }) => getJson<AttentionItem[]>(v1("/desk/attention"), signal),
  refetchInterval: MINUTE,
});

/** The last 24 hours of decisions, orders, fills and calls, newest first. */
export const deskTimelineQuery = queryOptions({
  queryKey: keys.deskTimeline,
  queryFn: ({ signal }) => getJson<ActivityItem[]>(v1("/desk/timeline"), signal),
  refetchInterval: 5 * MINUTE,
});

export const strategiesQuery = queryOptions({
  queryKey: keys.strategies,
  queryFn: ({ signal }) => getJson<StrategyRow[]>(v1("/strategies"), signal),
  refetchInterval: MINUTE,
});

export const opsHealthQuery = queryOptions({
  queryKey: keys.opsHealth,
  queryFn: ({ signal }) => getJson<OpsHealth>(v1("/ops/health"), signal),
  refetchInterval: 15_000,
});

export const usersQuery = queryOptions({
  queryKey: keys.users,
  queryFn: ({ signal }) => getJson<UserWithAccess[]>(v1("/users"), signal),
  staleTime: MINUTE,
});
