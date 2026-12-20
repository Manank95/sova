import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { keys } from "./queries";
import type { SseEvent } from "./sse";
import type { ActivityItem, ActivityKind } from "./types";

/** Kinds the Desk timeline shows: decisions, orders, fills and calls. */
const TIMELINE_KINDS: ReadonlySet<ActivityKind> = new Set<ActivityKind>([
  "decision.approved",
  "decision.rejected",
  "order.placed",
  "fill",
  "prediction.registered",
  "prediction.scored",
]);

const TOPIC_KEYS: Record<string, QueryKey[]> = {
  portfolio: [keys.deskSummary, keys.strategies, keys.portfolio, keys.chain],
  // A call changes a strategy's Calls tab and its evidence line. An item that names its
  // strategy also carries `strategy:<key>`; `calls` alone refetches every strategy group by
  // prefix, so neither view is left stale.
  calls: [keys.calls, keys.deskSummary, keys.strategies, ["strategy"]],
  themes: [keys.themes],
  // A triaged event: the ticker, the stream's "new events" count, the sources' counts. The
  // loaded stream itself is not under this key, so it never moves under the reader.
  news: [keys.news],
  jobs: [["ops"]],
  review: [keys.review, keys.deskAttention, keys.riskLimits],
  desk: [keys.desk],
};

/** Query-key prefixes to invalidate for an item's topics, without duplicates. */
export function keysForTopics(topics: readonly string[]): QueryKey[] {
  const out = new Map<string, QueryKey>();
  const add = (key: QueryKey) => out.set(JSON.stringify(key), key);
  for (const topic of topics) {
    if (topic.startsWith("strategy:")) {
      add(keys.strategies);
      add(keys.strategy(topic.slice("strategy:".length)));
    } else {
      for (const key of TOPIC_KEYS[topic] ?? []) add(key);
    }
  }
  return [...out.values()];
}

/** The ActivityItem carried by an `activity` event; null for pings and malformed data. */
export function parseActivityEvent(event: SseEvent): ActivityItem | null {
  if (event.event !== "activity") return null;
  try {
    const item: unknown = JSON.parse(event.data);
    if (item && typeof item === "object" && "id" in item && "cursor" in item && "kind" in item) {
      return item as ActivityItem;
    }
  } catch {
    // a truncated frame: the item is re-read by the next page
  }
  return null;
}

/**
 * Remembers which activity ids were already handled. Pages and the stream repeat items on
 * purpose (rows committed late are re-read), so every consumer asks here first.
 */
export class SeenIds {
  private readonly ids = new Set<string>();
  private readonly limit: number;

  constructor(limit = 5000) {
    this.limit = limit;
  }

  /** True the first time an id is offered, false after that. */
  accept(id: string): boolean {
    if (this.ids.has(id)) return false;
    this.ids.add(id);
    if (this.ids.size > this.limit) {
      const oldest = this.ids.values().next().value;
      if (oldest !== undefined) this.ids.delete(oldest);
    }
    return true;
  }
}

/** Puts a new item at the top of the cached timeline and refetches the groups it touched. */
export function applyActivity(client: QueryClient, item: ActivityItem): void {
  if (TIMELINE_KINDS.has(item.kind)) {
    client.setQueryData<ActivityItem[]>(keys.deskTimeline, (current) => {
      if (!current || current.some((existing) => existing.id === item.id)) return current;
      return [item, ...current];
    });
  }
  scheduleInvalidation(client, keysForTopics(item.topics ?? []));
}

const INVALIDATE_AFTER_MS = 300;
const pending = new WeakMap<QueryClient, { keys: Map<string, readonly unknown[]>; timer: ReturnType<typeof setTimeout> }>();

/**
 * Refetches each touched group once per burst. A job can write dozens of rows under one
 * timestamp; invalidating per item would restart the same expensive query dozens of times.
 */
function scheduleInvalidation(client: QueryClient, queryKeys: Iterable<readonly unknown[]>): void {
  let entry = pending.get(client);
  if (!entry) {
    const keysByHash = new Map<string, readonly unknown[]>();
    const timer = setTimeout(() => {
      pending.delete(client);
      for (const queryKey of keysByHash.values()) void client.invalidateQueries({ queryKey });
    }, INVALIDATE_AFTER_MS);
    entry = { keys: keysByHash, timer };
    pending.set(client, entry);
  }
  for (const queryKey of queryKeys) entry.keys.set(JSON.stringify(queryKey), queryKey);
}
