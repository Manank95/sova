import type { QueryClient } from "@tanstack/react-query";
import { cancelChat, chatSessionQuery, chatSessionsQuery, chatUsageQuery, createChatSession, deleteChatSession, streamChatMessage, type ChatStreamEvent } from "../../api/chat";
import { ApiError } from "../../api/client";
import { memoriesQuery, proposalsQuery } from "../../api/queries";
import type { ChatContext, ChatErrorEvent, ChatLaunchEvent, ChatProposalEvent, ChatRef, ChatSessionDetail, ChatTier, ChatUsageEvent } from "../../api/types";

/** One tool call of a turn, as the activity line shows it. Never the tool's output. */
export interface ToolLine {
  id: string;
  name: string;
  tier: ChatTier;
  args: string;
  state: "running" | "ok" | "failed";
  summary: string;
  refs: ChatRef[];
  truncated: boolean;
  ms: number;
}

/**
 * How a turn written in this tab stands.
 * streaming / stopping: the reply is arriving (Stop was pressed).
 * complete / cancelled / error: the server closed the turn and said so.
 * unconfirmed: Stop was pressed and this tab stopped reading before the server confirmed it.
 * cut: the stream ended without the server's closing event.
 * unknown: no answer to the request at all; the message may or may not have been recorded.
 */
export type TurnEnd = "streaming" | "stopping" | "complete" | "cancelled" | "error" | "unconfirmed" | "cut" | "unknown";

export interface LiveTurn {
  key: number;
  userText: string;
  text: string;
  tools: ToolLine[];
  cited: ChatRef[];
  proposals: ChatProposalEvent[];
  /** `at`: when this tab received it, for the confirmation's countdown. */
  launches: (ChatLaunchEvent & { at: number })[];
  errors: ChatErrorEvent[];
  usage: ChatUsageEvent | null;
  end: TurnEnd;
  /** The stored messages this turn became, once the server closed it. */
  ids: { user: string; assistant: string } | null;
  /** When the server closed it (epoch ms): the stored conversation read before then is older. */
  closedAt: number | null;
}

/** A message that was not sent: the server refused it before any reply began, or this tab
 * knew it would be. Nothing was recorded. */
export interface Notice {
  status: number | null;
  detail: string;
}

export interface ChatState {
  /** The conversation the dock shows; null is a new one that does not exist on the server yet. */
  activeId: string | null;
  live: Readonly<Record<string, readonly LiveTurn[]>>;
  /** By session id; "" is the conversation that could not be started. */
  notices: Readonly<Record<string, Notice>>;
  creating: boolean;
}

interface Outgoing {
  text: string;
  context?: ChatContext;
  confirmLaunch?: string;
}

/** Timings a test may shorten. */
export const timing = {
  /** After Stop, how long the tab waits for the server to close the turn before it stops reading. */
  stopGraceMs: 4000,
};

const OPEN: readonly TurnEnd[] = ["streaming", "stopping"];
export const isOpen = (turn: LiveTurn): boolean => OPEN.includes(turn.end);

/** The server's words for a reply running elsewhere (sova/chat/loop.py); also used when this
 * tab already knows another of its conversations is still being answered. */
export const ELSEWHERE = "a reply is still being written in another chat";

/**
 * The chat of one signed-in tab: which conversation is open, the turns written here, and the
 * streams in flight. It lives outside React, so a reply keeps arriving while the dock is
 * closed or the page changes. A message is sent exactly once: no path here repeats a POST.
 */
export class ChatStore {
  private state: ChatState = { activeId: null, live: {}, notices: {}, creating: false };
  private readonly listeners = new Set<() => void>();
  private readonly streams = new Map<string, AbortController>();
  private readonly stopTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private nextKey = 1;
  private scheduled = false;
  /** The message being written, shared by the dock and the /chat page; not state, so typing
   * re-renders nothing else. */
  draft = "";

  constructor(private readonly client: QueryClient) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  get = (): ChatState => this.state;

  private flush = (): void => {
    this.scheduled = false;
    this.listeners.forEach((listener) => listener());
  };

  /**
   * A change the user made (a send, a stop, a switch) is heard at once. A streamed piece of a
   * reply is heard at most once a frame: a reply arrives in many small pieces and the screen
   * only needs the latest. A timer backs the frame up in a background tab.
   */
  private set(patch: Partial<ChatState>, streamed = false): void {
    this.state = { ...this.state, ...patch };
    if (!streamed) return this.flush();
    if (this.scheduled) return;
    this.scheduled = true;
    const later = () => this.scheduled && this.flush();
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(later);
    setTimeout(later, 50);
  }

  private patchTurn(sessionId: string, key: number, change: (turn: LiveTurn) => LiveTurn, streamed = false): void {
    const turns = this.state.live[sessionId] ?? [];
    this.set({ live: { ...this.state.live, [sessionId]: turns.map((turn) => (turn.key === key ? change(turn) : turn)) } }, streamed);
  }

  private dropTurns(sessionId: string, drop: (turn: LiveTurn) => boolean): void {
    this.set({ live: { ...this.state.live, [sessionId]: (this.state.live[sessionId] ?? []).filter((turn) => !drop(turn)) } });
  }

  private notice(sessionId: string, notice: Notice | null): void {
    const { [sessionId]: _dropped, ...rest } = this.state.notices;
    this.set({ notices: notice ? { ...rest, [sessionId]: notice } : rest });
  }

  busy(sessionId: string | null): boolean {
    if (sessionId === null) return this.state.creating;
    return (this.state.live[sessionId] ?? []).some(isOpen);
  }

  /** A conversation of this tab, other than `sessionId`, whose reply is still arriving. */
  runningElsewhere(sessionId: string | null): string | null {
    return Object.keys(this.state.live).find((id) => id !== sessionId && this.busy(id)) ?? null;
  }

  select(sessionId: string | null): void {
    if (sessionId !== this.state.activeId) this.set({ activeId: sessionId });
  }

  dismissNotice(sessionId: string | null): void {
    this.notice(sessionId ?? "", null);
  }

  /** Forget a deleted conversation. A reply still arriving for it is no longer read. */
  forget(sessionId: string): void {
    this.streams.get(sessionId)?.abort();
    const { [sessionId]: _dropped, ...live } = this.state.live;
    this.set({ live, activeId: this.state.activeId === sessionId ? null : this.state.activeId });
    this.notice(sessionId, null);
  }

  /**
   * Sends one message in `sessionId` (null: a new conversation is created first). Resolves
   * "refused" when it was not sent (the server turned it down before any reply, or this tab
   * knew the server would), so the composer can hand the text back; "sent" otherwise,
   * however the reply then ends.
   */
  async send(sessionId: string | null, { text, context, confirmLaunch }: Outgoing): Promise<"sent" | "refused"> {
    if (this.busy(sessionId)) return "refused";
    // One reply is written at a time per person: when this tab is still reading one, the
    // server would refuse, so nothing is sent and no conversation is created for nothing.
    if (this.runningElsewhere(sessionId)) {
      this.notice(sessionId ?? "", { status: 409, detail: ELSEWHERE });
      return "refused";
    }
    let id = sessionId;
    if (id === null) {
      this.set({ creating: true });
      this.notice("", null);
      try {
        id = (await createChatSession()).id;
      } catch (error) {
        this.set({ creating: false });
        this.notice("", { status: error instanceof ApiError ? error.status : null, detail: error instanceof Error ? error.message : "" });
        return "refused";
      }
      this.set({ creating: false, activeId: this.state.activeId === null ? id : this.state.activeId });
      void this.client.invalidateQueries({ queryKey: chatSessionsQuery.queryKey });
    }
    const session = id;
    const created = sessionId === null;
    const key = this.nextKey++;
    const turn: LiveTurn = { key, userText: text, text: "", tools: [], cited: [], proposals: [], launches: [], errors: [], usage: null, end: "streaming", ids: null, closedAt: null };
    this.notice(session, null);
    this.set({ live: { ...this.state.live, [session]: [...(this.state.live[session] ?? []), turn] } });

    const abort = new AbortController();
    this.streams.set(session, abort);
    const end = await streamChatMessage(session, { content: text, context: context ?? null, confirm_launch: confirmLaunch ?? null }, (event) => this.apply(session, key, event), abort.signal);
    this.streams.delete(session);
    clearTimeout(this.stopTimers.get(session));
    this.stopTimers.delete(session);

    // A 5xx is not a clean refusal: the turn may have been recorded before the failure.
    if (end.kind === "refused" && (end.status < 500 || end.status === 503)) {
      this.dropTurns(session, (item) => item.key === key);
      if (end.status === 429) void this.client.invalidateQueries({ queryKey: chatUsageQuery.queryKey });
      if (created) {
        // The conversation was made for this message and holds nothing: it goes again, and the
        // refusal is shown where the writer is, in a new conversation.
        this.forget(session);
        this.notice("", { status: end.status, detail: end.detail });
        deleteChatSession(session)
          .catch(() => undefined)
          .finally(() => void this.client.invalidateQueries({ queryKey: chatSessionsQuery.queryKey }));
      } else {
        this.notice(session, { status: end.status, detail: end.detail });
      }
      return "refused";
    }
    if (end.kind === "done") {
      this.patchTurn(session, key, (current) => ({ ...current, end: end.done.status, ids: { user: end.done.user_message_id, assistant: end.done.message_id }, closedAt: Date.now() }));
      void this.settle(session);
    } else {
      const stopped = (this.state.live[session] ?? []).find((item) => item.key === key)?.end === "stopping";
      const state: TurnEnd = end.kind === "aborted" ? (stopped ? "unconfirmed" : "cancelled") : end.kind === "cut" ? "cut" : "unknown";
      this.patchTurn(session, key, (current) => ({ ...current, end: state, tools: current.tools.map((tool) => (tool.state === "running" ? { ...tool, state: "failed" as const, summary: "no result arrived" } : tool)) }));
    }
    return "sent";
  }

  private apply(sessionId: string, key: number, event: ChatStreamEvent): void {
    this.patchTurn(sessionId, key, (turn) => {
      switch (event.type) {
        case "text":
          return { ...turn, text: turn.text + event.data.delta };
        case "tool_call":
          return { ...turn, tools: [...turn.tools, { id: event.data.id, name: event.data.name, tier: event.data.tier, args: event.data.args ?? "", state: "running", summary: "", refs: [], truncated: false, ms: 0 }] };
        case "tool_result": {
          const result = event.data;
          const line: ToolLine = { id: result.id, name: result.name, tier: "read", args: "", state: result.ok ? "ok" : "failed", summary: result.summary ?? "", refs: result.refs ?? [], truncated: result.truncated ?? false, ms: result.ms ?? 0 };
          const known = turn.tools.some((tool) => tool.id === result.id);
          return { ...turn, tools: known ? turn.tools.map((tool) => (tool.id === result.id ? { ...line, tier: tool.tier, args: tool.args } : tool)) : [...turn.tools, line] };
        }
        case "proposal":
          return { ...turn, proposals: [...turn.proposals, event.data] };
        case "launch":
          return { ...turn, launches: [...turn.launches, { ...event.data, at: Date.now() }] };
        case "error":
          return { ...turn, errors: [...turn.errors, event.data] };
        case "citation":
          return { ...turn, cited: event.data.refs };
        case "usage":
          return { ...turn, usage: event.data };
        case "done":
          return turn;
      }
    }, true);
  }

  /** After a closed turn: the stored conversation, the list, the spend, and what it may have drafted. */
  private refresh(sessionId: string): void {
    void this.client.invalidateQueries({ queryKey: chatSessionQuery(sessionId).queryKey });
    void this.client.invalidateQueries({ queryKey: chatSessionsQuery.queryKey });
    void this.client.invalidateQueries({ queryKey: chatUsageQuery.queryKey });
    void this.client.invalidateQueries({ queryKey: proposalsQuery.queryKey });
    void this.client.invalidateQueries({ queryKey: memoriesQuery.queryKey });
  }

  /**
   * After the server closed a turn: re-read the conversation, then drop the earlier turns of
   * this tab that never got ids (cut off, no answer) once the stored conversation holds their
   * message, so a question is not shown twice.
   */
  private async settle(sessionId: string): Promise<void> {
    this.refresh(sessionId);
    let stored: ChatSessionDetail;
    try {
      stored = await this.client.fetchQuery({ ...chatSessionQuery(sessionId), staleTime: 0 });
    } catch {
      return;
    }
    const live = this.state.live[sessionId] ?? [];
    const covered = new Set(live.flatMap((turn) => (turn.ids ? [turn.ids.user] : [])));
    const unclaimed = (stored.items ?? []).filter((message) => message.role === "user" && !covered.has(message.id)).map((message) => message.content.trim());
    const recorded = new Set<number>();
    for (const turn of live) {
      if (turn.ids || isOpen(turn)) continue;
      const at = unclaimed.indexOf(turn.userText.trim());
      if (at === -1) continue;
      unclaimed.splice(at, 1);
      recorded.add(turn.key);
    }
    if (recorded.size > 0) this.dropTurns(sessionId, (turn) => recorded.has(turn.key));
  }

  /**
   * Stop: the server is asked to stop writing, and this tab keeps reading until the server
   * closes the turn (so the saved reply and the screen agree). If that does not come within
   * the grace time, the tab stops reading by itself and says the stop was not confirmed.
   */
  stop(sessionId: string): void {
    const turn = (this.state.live[sessionId] ?? []).find((item) => item.end === "streaming");
    const abort = this.streams.get(sessionId);
    if (!turn || !abort) return;
    this.patchTurn(sessionId, turn.key, (current) => ({ ...current, end: "stopping" }));
    this.stopTimers.set(sessionId, setTimeout(() => abort.abort(), timing.stopGraceMs));
    // If the server cannot be asked, there is nothing to wait for.
    cancelChat(sessionId).catch(() => abort.abort());
  }

  /** Reads the stored conversation again and, once its running reply has closed, the list
   * and the spend with it. It reads; it sends nothing. */
  async reread(sessionId: string): Promise<void> {
    try {
      const stored = await this.client.fetchQuery({ ...chatSessionQuery(sessionId), staleTime: 0 });
      if (!(stored.items ?? []).some((message) => message.status === "running" && message.alive)) this.refresh(sessionId);
    } catch {
      // the next tick reads again; the conversation's own error state says when the API is down
    }
  }

  /**
   * "Check what was saved": drops the turns of this tab that the server never closed and
   * reloads the conversation as it is stored. It reads; it never sends the message again.
   */
  async reconcile(sessionId: string): Promise<void> {
    this.dropTurns(sessionId, (turn) => turn.ids === null && !isOpen(turn));
    this.refresh(sessionId);
    await this.client.refetchQueries({ queryKey: chatSessionQuery(sessionId).queryKey });
  }
}

const stores = new WeakMap<QueryClient, ChatStore>();

/** The one chat store of an app instance (one per query client). */
export function chatStoreFor(client: QueryClient): ChatStore {
  let store = stores.get(client);
  if (!store) {
    store = new ChatStore(client);
    stores.set(client, store);
  }
  return store;
}
