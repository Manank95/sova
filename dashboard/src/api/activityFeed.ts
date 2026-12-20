import { parseActivityEvent, SeenIds } from "./activity";
import { apiUrl, getJson, requestHeaders, v1 } from "./client";
import { createSseParser } from "./sse";
import type { ActivityItem, ActivityPage } from "./types";

export type FeedStatus = "connecting" | "live" | "polling";

interface FeedOptions {
  onItem: (item: ActivityItem) => void;
  onStatus: (status: FeedStatus) => void;
  pollMs?: number;
}

const POLL_MS = 15_000;
const BACKOFF_START_MS = 2_000;
const BACKOFF_MAX_MS = 60_000;

/**
 * Follows the activity cursor: the SSE stream while it holds, the same cursor polled every
 * 15 s while it does not, with stream reconnects on exponential backoff (plan §5.1).
 * Each item reaches `onItem` once, however often the server repeats it. Returns `stop`.
 */
export function startActivityFeed({ onItem, onStatus, pollMs = POLL_MS }: FeedOptions): () => void {
  const abort = new AbortController();
  const seen = new SeenIds();
  let cursor: string | null = null;
  let backoff = BACKOFF_START_MS;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;

  const deliver = (item: ActivityItem) => {
    cursor = item.cursor;
    if (seen.accept(item.id)) onItem(item);
  };

  const poll = async () => {
    try {
      // Without a cursor, only learn where "now" is: the screens have just loaded fresh data.
      const query: string = cursor ? `?after=${encodeURIComponent(cursor)}&limit=200` : "?limit=1";
      const page = await getJson<ActivityPage>(v1(`/activity${query}`), abort.signal);
      if (cursor) page.items.forEach(deliver);
      cursor = page.next_cursor || cursor;
    } catch {
      // the next tick retries; the screens' own error states say when the API is down
    }
  };

  const stopPolling = () => {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = null;
  };

  const fallBack = () => {
    if (abort.signal.aborted) return;
    onStatus("polling");
    if (!pollTimer) {
      void poll();
      pollTimer = setInterval(() => void poll(), pollMs);
    }
    retryTimer = setTimeout(() => void connect(), backoff);
    backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
  };

  const connect = async () => {
    try {
      // The stream starts at "now"; anything missed while it was down came through the polls.
      const resp = await fetch(apiUrl(v1("/activity/stream")), {
        headers: requestHeaders({ Accept: "text/event-stream" }),
        signal: abort.signal,
        cache: "no-store",
      });
      if (!resp.ok || !resp.body) throw new Error(`stream answered ${resp.status}`);
      stopPolling();
      backoff = BACKOFF_START_MS;
      onStatus("live");
      if (cursor) void poll(); // close the gap between the last poll and the stream's "now"
      const parse = createSseParser();
      const decoder = new TextDecoder();
      const reader = resp.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const event of parse(decoder.decode(value, { stream: true }))) {
          const item = parseActivityEvent(event);
          if (item) deliver(item);
        }
      }
      fallBack(); // the server closed the stream
    } catch {
      fallBack();
    }
  };

  onStatus("connecting");
  void connect();

  return () => {
    abort.abort();
    stopPolling();
    if (retryTimer) clearTimeout(retryTimer);
  };
}
