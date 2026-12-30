import { infiniteQueryOptions, queryOptions, type QueryKey } from "@tanstack/react-query";
import { getJson, v1 } from "./client";
import type { MutationRequest } from "./mutate";
import type { ManualAccount, ManualOrderBody, ManualQuote, ManualTradePage, ManualValuePoint } from "./types";

// The owner's manual account. Its prices are live and stored nowhere, so the page asks again
// often while a market is open and rarely when none is.
const LIVE = 15_000;
const IDLE = 5 * 60_000;

/** Everything of the account: a trade changes the figures, the lists and the ticket. */
export const MANUAL: QueryKey = ["manual"];

export const manualQuery = queryOptions({
  queryKey: ["manual", "account"],
  queryFn: ({ signal }) => getJson<ManualAccount>(v1("/manual"), signal),
  refetchInterval: (query) => (query.state.data?.any_market_open ? LIVE : IDLE),
});

export const manualQuoteQuery = (symbol: string) =>
  queryOptions({
    queryKey: ["manual", "quote", symbol],
    queryFn: ({ signal }) => getJson<ManualQuote>(v1(`/manual/quote?symbol=${encodeURIComponent(symbol)}`), signal),
    enabled: symbol !== "",
    retry: false,
    refetchInterval: (query) => (query.state.data?.market_open ? LIVE : query.state.error ? false : IDLE),
  });

export const manualValuesQuery = queryOptions({
  queryKey: ["manual", "values"],
  queryFn: ({ signal }) => getJson<ManualValuePoint[]>(v1("/manual/values"), signal),
  staleTime: IDLE,
});

export const manualTradesQuery = infiniteQueryOptions({
  queryKey: ["manual", "trades"],
  queryFn: ({ pageParam, signal }) => getJson<ManualTradePage>(v1(`/manual/trades${pageParam ? `?cursor=${encodeURIComponent(pageParam)}` : ""}`), signal),
  initialPageParam: null as string | null,
  getNextPageParam: (last) => last.next_cursor ?? null,
});

export const openManualAccount = (amount: string): MutationRequest => ({ method: "POST", path: v1("/manual/account"), body: { amount }, touches: [MANUAL] });

export const placeManualOrder = (body: ManualOrderBody): MutationRequest => ({ method: "POST", path: v1("/manual/orders"), body, touches: [MANUAL] });

export const cancelManualOrder = (id: string): MutationRequest => ({ method: "DELETE", path: v1(`/manual/orders/${encodeURIComponent(id)}`), body: {}, touches: [MANUAL] });
