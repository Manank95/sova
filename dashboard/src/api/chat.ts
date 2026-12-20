import { queryOptions } from "@tanstack/react-query";
import { ApiError, apiUrl, failureDetail, getJson, requestHeaders, v1 } from "./client";
import { keys } from "./queries";
import { createSseParser, type SseEvent } from "./sse";
import type {
  ChatCitationEvent,
  ChatDoneEvent,
  ChatErrorEvent,
  ChatLaunchEvent,
  ChatMessageBody,
  ChatProposalEvent,
  ChatSessionDetail,
  ChatSessionOut,
  ChatTextEvent,
  ChatToolCallEvent,
  ChatToolInfo,
  ChatToolResultEvent,
  ChatUsage,
  ChatUsageEvent,
  MutationResult,
  ResearchRunOut,
} from "./types";

const enc = encodeURIComponent;

/** The longest message the API accepts (`ChatMessageBody.content`, schemas.py). */
export const MAX_MESSAGE_CHARS = 8000;

// ---- reads. A conversation is something a person is reading: it refetches only when the
// chat itself asks (after a turn, "Check what was saved"), never on focus or by itself.
const HELD = { staleTime: Infinity, refetchOnWindowFocus: false, refetchOnReconnect: false } as const;

export const chatSessionsQuery = queryOptions({
  queryKey: [...keys.chat, "sessions"],
  queryFn: ({ signal }) => getJson<ChatSessionOut[]>(v1("/chat/sessions"), signal),
  ...HELD,
});

export const chatSessionQuery = (id: string) =>
  queryOptions({
    queryKey: [...keys.chat, "session", id],
    queryFn: ({ signal }) => getJson<ChatSessionDetail>(v1(`/chat/sessions/${enc(id)}`), signal),
    ...HELD,
  });

export const chatUsageQuery = queryOptions({
  queryKey: [...keys.chat, "usage"],
  queryFn: ({ signal }) => getJson<ChatUsage>(v1("/chat/usage"), signal),
  staleTime: 60_000,
});

export const chatToolsQuery = queryOptions({
  queryKey: [...keys.chat, "tools"],
  queryFn: ({ signal }) => getJson<ChatToolInfo[]>(v1("/chat/tools"), signal),
  staleTime: 5 * 60_000,
});

const RUN_POLL_MS = 5000;

/** One research run. Polled gently while it waits for the worker; it stops once it is settled. */
export const researchRunQuery = (id: string) =>
  queryOptions({
    queryKey: keys.researchRun(id),
    queryFn: ({ signal }) => getJson<ResearchRunOut>(v1(`/research/runs/${enc(id)}`), signal),
    refetchInterval: (query) => (query.state.data?.state === "queued" ? RUN_POLL_MS : false),
  });

// ---- small writes that are the caller's own (no reason, no idempotency key in the contract)
async function send<T>(method: "POST" | "DELETE", path: string): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(apiUrl(path), { method, headers: requestHeaders() });
  } catch {
    throw new ApiError(path, null, "no response from the API");
  }
  if (!resp.ok) throw new ApiError(path, resp.status, await failureDetail(resp));
  return (await resp.json()) as T;
}

export const createChatSession = () => send<ChatSessionOut>("POST", v1("/chat/sessions"));
export const deleteChatSession = (id: string) => send<MutationResult>("DELETE", v1(`/chat/sessions/${enc(id)}`));
/** The longest title the server keeps (`ChatSessionRename`, after its own cleaning). */
export const MAX_TITLE_CHARS = 120;

/** Renames the caller's own conversation. The answer carries the title as the server stored
 * it (trimmed and cleaned), which is what the screen shows, not what was typed. */
export async function renameChatSession(id: string, title: string): Promise<ChatSessionOut> {
  const path = v1(`/chat/sessions/${enc(id)}`);
  let resp: Response;
  try {
    resp = await fetch(apiUrl(path), { method: "PATCH", headers: requestHeaders({ "Content-Type": "application/json" }), body: JSON.stringify({ title }) });
  } catch {
    throw new ApiError(path, null, "no response from the API");
  }
  if (!resp.ok) throw new ApiError(path, resp.status, await failureDetail(resp));
  return (await resp.json()) as ChatSessionOut;
}

/** Asks the server to stop the reply being written. `running` false: there was none. */
export const cancelChat = (id: string) => send<{ ok: boolean; running: boolean }>("POST", v1(`/chat/sessions/${enc(id)}/cancel`));

// ---- the message stream
export type ChatStreamEvent =
  | { type: "text"; data: ChatTextEvent }
  | { type: "tool_call"; data: ChatToolCallEvent }
  | { type: "tool_result"; data: ChatToolResultEvent }
  | { type: "proposal"; data: ChatProposalEvent }
  | { type: "launch"; data: ChatLaunchEvent }
  | { type: "error"; data: ChatErrorEvent }
  | { type: "citation"; data: ChatCitationEvent }
  | { type: "usage"; data: ChatUsageEvent }
  | { type: "done"; data: ChatDoneEvent };

const EVENT_NAMES: ReadonlySet<string> = new Set(["text", "tool_call", "tool_result", "proposal", "launch", "error", "citation", "usage", "done"]);

/** The typed event of one SSE message; null for a name this client does not know (ignored, so
 * the server can add events) and for data that is not a JSON object. */
export function parseChatEvent(event: SseEvent): ChatStreamEvent | null {
  if (!EVENT_NAMES.has(event.event)) return null;
  try {
    const data: unknown = JSON.parse(event.data);
    if (data && typeof data === "object" && !Array.isArray(data)) return { type: event.event, data } as ChatStreamEvent;
  } catch {
    // a broken frame is dropped; if it was `done`, the stream ends as cut off
  }
  return null;
}

/**
 * How a message request ended.
 * - `done`: the server closed the turn and said how (complete, cancelled or error).
 * - `refused`: an HTTP refusal before the stream; nothing was recorded.
 * - `unreachable`: no HTTP answer, so it is not known whether the message was recorded.
 * - `cut`: the stream stopped without `done`; the reply is incomplete.
 * - `aborted`: this tab stopped reading (the caller's AbortSignal).
 */
type StreamEnd =
  | { kind: "done"; done: ChatDoneEvent }
  | { kind: "refused"; status: number; detail: string }
  | { kind: "unreachable" }
  | { kind: "cut" }
  | { kind: "aborted" };

/**
 * Sends one chat message and reads the reply as it is written. A POST with a streamed answer,
 * read with fetch (EventSource cannot POST or send the token). Never retried here or by the
 * caller: a second POST would be a second turn.
 */
export async function streamChatMessage(sessionId: string, body: ChatMessageBody, onEvent: (event: ChatStreamEvent) => void, signal: AbortSignal): Promise<StreamEnd> {
  let resp: Response;
  try {
    resp = await fetch(apiUrl(v1(`/chat/sessions/${enc(sessionId)}/messages`)), {
      method: "POST",
      headers: requestHeaders({ "Content-Type": "application/json", Accept: "text/event-stream" }),
      body: JSON.stringify(body),
      signal,
      cache: "no-store",
    });
  } catch {
    return signal.aborted ? { kind: "aborted" } : { kind: "unreachable" };
  }
  if (!resp.ok) return { kind: "refused", status: resp.status, detail: await failureDetail(resp) };
  if (!resp.body) return { kind: "cut" };

  const parse = createSseParser();
  const decoder = new TextDecoder();
  const reader = resp.body.getReader();
  let done: ChatDoneEvent | null = null;
  const take = (chunk: string, last = false) => {
    for (const raw of parse(chunk, last)) {
      if (done) return; // `done` is always last: anything after it is not part of the turn
      const event = parseChatEvent(raw);
      if (!event) continue;
      if (event.type === "done") done = event.data;
      onEvent(event);
    }
  };
  try {
    for (;;) {
      const { done: ended, value } = await reader.read();
      if (ended) break;
      take(decoder.decode(value, { stream: true }));
      // The turn is closed: stop reading, whatever the connection still holds.
      if (done) {
        void reader.cancel().catch(() => undefined);
        break;
      }
    }
    if (!done) take(decoder.decode(), true);
  } catch {
    if (!done) return signal.aborted ? { kind: "aborted" } : { kind: "cut" };
  }
  return done ? { kind: "done", done } : { kind: "cut" };
}
