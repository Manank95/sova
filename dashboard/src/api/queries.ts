import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { getJson, v1 } from "./client";
import type {
  ActivityItem,
  AllocationChange,
  AllocationsOut,
  AttentionItem,
  AuditChain,
  BacktestRow,
  BarInterval,
  BarsOut,
  DecisionPage,
  DeskSummary,
  ExposureBy,
  ExposureOut,
  FillPage,
  InstrumentDetail,
  LotPage,
  MarketIndex,
  WatchGroup,
  MarketSession,
  MemoriesOut,
  MemoryCounts,
  MemoryScope,
  Me,
  OpsHealth,
  OrderPage,
  Performance,
  PortfolioSummary,
  PositionsOut,
  ProposalsOut,
  RangeKey,
  ReviewInbox,
  RiskLimitsOut,
  SearchOut,
  StrategyCalls,
  StrategyConfig,
  StrategyDetail,
  StrategyRow,
  StrategySpec,
  TreemapNode,
  UserWithAccess,
} from "./types";

// Query keys are grouped so one activity topic can invalidate a whole group
// (src/api/activity.ts). The intervals are a backstop; the stream is what keeps the Desk live.
const MINUTE = 60_000;

export const keys = {
  me: ["me"] as const,
  sessions: ["markets", "sessions"] as const,
  indexes: ["markets", "indexes"] as const,
  deskSummary: ["desk", "summary"] as const,
  deskAttention: ["desk", "attention"] as const,
  deskTimeline: ["desk", "timeline"] as const,
  watchlist: ["desk", "watchlist"] as const,
  strategies: ["strategies"] as const,
  opsHealth: ["ops", "health"] as const,
  users: ["users"] as const,
  /** Everything about one strategy: an activity topic `strategy:<key>` refetches the group. */
  strategy: (key: string) => ["strategy", key] as const,
  portfolio: ["portfolio"] as const,
  desk: ["desk"] as const,
  review: ["review"] as const,
  riskLimits: ["risk-limits"] as const,
  chain: ["chain"] as const,
  // Intelligence (M2): one prefix per activity topic, so `calls`, `themes` and `news` each
  // refetch their own screens. The news stream is the exception (see api/intel.ts).
  calls: ["calls"] as const,
  themes: ["themes"] as const,
  news: ["news"] as const,
  reports: ["reports"] as const,
  // M3. Proposals sit under "review", so the `review` activity topic refetches them; a
  // research run sits under "ops", which the `jobs` topic refetches.
  proposals: ["review", "proposals"] as const,
  // M4. Owner notes sit under "review" too: the `review` topic and every owner action refetch them.
  memories: ["review", "memories"] as const,
  // M5. Skills, skill versions, the inbox counts and the weekly review's runs: all under
  // "review", so the `review` topic (skill.* and review.weekly items) refetches them.
  reviewInbox: ["review", "inbox"] as const,
  skills: ["review", "skills"] as const,
  chat: ["chat"] as const,
  researchRun: (id: string) => ["ops", "research", id] as const,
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

/** Daily closes: they change twice a day. */
export const indexesQuery = queryOptions({
  queryKey: keys.indexes,
  queryFn: ({ signal }) => getJson<MarketIndex[]>(v1("/markets/indexes"), signal),
  staleTime: 10 * MINUTE,
  refetchInterval: 15 * MINUTE,
});

export const watchlistQuery = queryOptions({
  queryKey: keys.watchlist,
  queryFn: ({ signal }) => getJson<WatchGroup[]>(v1("/desk/watchlist"), signal),
  staleTime: 5 * MINUTE,
  refetchInterval: 15 * MINUTE,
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

/** `?a=1&b=2` from the entries that have a value. */
export function query(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(name, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

const enc = encodeURIComponent;

// ---- one strategy (plan §6.2)
export const strategyDetailQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "detail"],
    queryFn: ({ signal }) => getJson<StrategyDetail>(v1(`/strategies/${enc(key)}`), signal),
    refetchInterval: MINUTE,
  });

export const strategyPerformanceQuery = (key: string, range: RangeKey) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "performance", range],
    queryFn: ({ signal }) => getJson<Performance>(v1(`/strategies/${enc(key)}/performance${query({ range })}`), signal),
  });

export const strategyPositionsQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "positions"],
    queryFn: ({ signal }) => getJson<PositionsOut>(v1(`/strategies/${enc(key)}/positions`), signal),
  });

/**
 * Pages by cursor: `next_cursor` is null on the last page. A paged list is something a person
 * is part-way through, so it never refetches by itself: not on window focus, not on remount,
 * not on reconnect, and it does not go stale. Rows change only when the reader asks (Load
 * more, a filter, a "new rows" pill) or when the activity feed names the list's topic.
 */
export function pages<TPage extends { next_cursor?: string | null }>(queryKey: readonly unknown[], path: string, filters: Record<string, string | number | boolean | undefined>) {
  return infiniteQueryOptions({
    queryKey: [...queryKey, filters],
    queryFn: ({ pageParam, signal }) => getJson<TPage>(v1(`${path}${query({ ...filters, cursor: pageParam })}`), signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? null,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: false,
  });
}

export const strategyDecisionsQuery = (key: string, status?: string) =>
  pages<DecisionPage>([...keys.strategy(key), "decisions"], `/strategies/${enc(key)}/decisions`, { status });

export const strategyCallsQuery = (key: string) =>
  pages<StrategyCalls>([...keys.strategy(key), "calls"], `/strategies/${enc(key)}/calls`, {});

export const strategyConfigQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "config"],
    queryFn: ({ signal }) => getJson<StrategyConfig>(v1(`/strategies/${enc(key)}/config`), signal),
  });

export const strategyBacktestsQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "backtests"],
    queryFn: ({ signal }) => getJson<BacktestRow[]>(v1(`/strategies/${enc(key)}/backtests`), signal),
  });

export const strategySpecQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.strategy(key), "spec"],
    queryFn: ({ signal }) => getJson<StrategySpec>(v1(`/strategies/${enc(key)}/spec`), signal),
    staleTime: 5 * MINUTE,
  });

// ---- portfolio (plan §6.3). Every key starts with "portfolio", so one topic refetches all.
export const portfolioSummaryQuery = queryOptions({
  queryKey: [...keys.portfolio, "summary"],
  queryFn: ({ signal }) => getJson<PortfolioSummary>(v1("/portfolio/summary"), signal),
  refetchInterval: MINUTE,
});

export const portfolioEquityQuery = (range: RangeKey) =>
  queryOptions({
    queryKey: [...keys.portfolio, "equity", range],
    queryFn: ({ signal }) => getJson<Performance>(v1(`/portfolio/equity${query({ range })}`), signal),
  });

export type PositionGrouping = "strategy" | "market" | "currency";

export const portfolioPositionsQuery = (group: PositionGrouping) =>
  queryOptions({
    queryKey: [...keys.portfolio, "positions", group],
    queryFn: ({ signal }) => getJson<PositionsOut>(v1(`/portfolio/positions${query({ group })}`), signal),
    refetchInterval: MINUTE,
  });

export const portfolioExposureQuery = (by: ExposureBy) =>
  queryOptions({
    queryKey: [...keys.portfolio, "exposure", by],
    queryFn: ({ signal }) => getJson<ExposureOut>(v1(`/portfolio/exposure${query({ by })}`), signal),
  });

export interface BlotterFilters {
  strategy?: string;
  symbol?: string;
  status?: string;
}

const filtersOf = ({ strategy, symbol, status }: BlotterFilters) => ({ strategy, symbol, status });

export const portfolioOrdersQuery = (filters: BlotterFilters) =>
  pages<OrderPage>([...keys.portfolio, "orders"], "/portfolio/orders", filtersOf(filters));

export const portfolioFillsQuery = ({ strategy, symbol }: BlotterFilters) =>
  pages<FillPage>([...keys.portfolio, "fills"], "/portfolio/fills", { strategy, symbol });

export const portfolioLotsQuery = (filters: BlotterFilters) =>
  pages<LotPage>([...keys.portfolio, "lots"], "/portfolio/lots", filtersOf(filters));

export const allocationsQuery = queryOptions({
  queryKey: [...keys.portfolio, "allocations"],
  queryFn: ({ signal }) => getJson<AllocationsOut>(v1("/portfolio/allocations"), signal),
});

export const allocationHistoryQuery = queryOptions({
  queryKey: [...keys.portfolio, "allocations", "history"],
  queryFn: ({ signal }) => getJson<AllocationChange[]>(v1("/portfolio/allocations/history"), signal),
});

export const treemapQuery = queryOptions({
  queryKey: [...keys.portfolio, "treemap"],
  queryFn: ({ signal }) => getJson<TreemapNode>(v1("/portfolio/treemap"), signal),
});

// ---- instruments: our holdings and fills are part of the answer, so they sit under "portfolio".
export const instrumentQuery = (symbol: string, exchange?: string) =>
  queryOptions({
    queryKey: [...keys.portfolio, "instrument", symbol, exchange ?? "", "detail"],
    queryFn: ({ signal }) => getJson<InstrumentDetail>(v1(`/instruments/${enc(symbol)}${query({ exchange })}`), signal),
  });

export const instrumentBarsQuery = (symbol: string, exchange: string | undefined, interval: BarInterval, range: string) =>
  queryOptions({
    queryKey: [...keys.portfolio, "instrument", symbol, exchange ?? "", "bars", interval, range],
    queryFn: ({ signal }) => getJson<BarsOut>(v1(`/instruments/${enc(symbol)}/bars${query({ exchange, interval, range })}`), signal),
  });

// ---- audit chain, risk limits, search
export const auditChainQuery = (kind: string, id: string) =>
  queryOptions({
    queryKey: [...keys.chain, kind, id],
    queryFn: ({ signal }) => getJson<AuditChain>(v1(`/audit-chain/${enc(kind)}/${enc(id)}`), signal),
    staleTime: MINUTE,
  });

export const riskLimitsQuery = queryOptions({
  queryKey: keys.riskLimits,
  queryFn: ({ signal }) => getJson<RiskLimitsOut>(v1("/risk-limits"), signal),
});

/** The palette's search. The signal cancels a request whose text has been typed over. */
export const searchQuery = (q: string, kinds?: string) =>
  queryOptions({
    queryKey: ["search", q, kinds ?? ""],
    queryFn: ({ signal }) => getJson<SearchOut>(v1(`/search${query({ q, kinds, limit: 6 })}`), signal),
    staleTime: 30_000,
  });

/** Every proposal, newest first, with the count still open. Admin only. Here and not with the
 * chat client: the shell's Review count asks for it on every page. */
export const proposalsQuery = queryOptions({
  queryKey: keys.proposals,
  queryFn: ({ signal }) => getJson<ProposalsOut>(v1("/proposals?limit=200"), signal),
  staleTime: 30_000,
});

/** The proposals still waiting, asked for on their own: the list above is the newest 200 of
 * every state, so an old open one could fall off it while the inbox still counts it. Under
 * the same key prefix, so whatever refetches the list refetches this. */
export const openProposalsQuery = queryOptions({
  queryKey: [...keys.proposals, "open"],
  queryFn: ({ signal }) => getJson<ProposalsOut>(v1("/proposals?status=proposed&limit=200"), signal),
  staleTime: 30_000,
});

/** The viewer's own owner notes, every state, newest first, with the counts. Read-only while
 * an admin previews someone (the previewed person's notes). */
export const memoriesQuery = queryOptions({
  queryKey: keys.memories,
  queryFn: ({ signal }) => getJson<MemoriesOut>(v1("/memories?limit=500"), signal),
  staleTime: MINUTE,
});

/** The viewer's notes by status, without the notes: the shell's "waiting" badge asks it on
 * every page, so it is a GROUP BY, not the list. Under "review" like the list, so every
 * owner action and the `review` topic refetch it. */
export const memoryCountQuery = queryOptions({
  queryKey: [...keys.memories, "count"],
  queryFn: ({ signal }) => getJson<MemoryCounts>(v1("/memories/count"), signal),
  staleTime: MINUTE,
});

/** Who a note can be for: every agent that reads notes, chat, and all. Fixed in code. */
export const memoryScopesQuery = queryOptions({
  queryKey: ["memory-scopes"],
  queryFn: ({ signal }) => getJson<MemoryScope[]>(v1("/memories/scopes"), signal),
  staleTime: 60 * MINUTE,
});

/** What waits for the owner per queue (M5): action, parameter and allocation proposals,
 * proposed notes, staged skill versions. Admin only; the shell's Review count reads it. */
export const reviewInboxQuery = queryOptions({
  queryKey: keys.reviewInbox,
  queryFn: ({ signal }) => getJson<ReviewInbox>(v1("/review/inbox"), signal),
  staleTime: 30_000,
});
