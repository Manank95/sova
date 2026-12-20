import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { expect } from "vitest";
import type { ChatRef, ChatSessionDetail, ChatSessionOut, ChatToolInfo, ChatUsage, Me, ProposalOut, ProposalsOut } from "../api/types";
import { FAMILY, OWNER, type Sent } from "./harness";

// Canned chat data for the tests. Nothing here is shown by the real app.

const CHAT_ON = { chat: { enabled: true, limits: {} } };
/** The owner with chat in the plan. */
export const CHAT_OWNER: Me = { ...OWNER, capabilities: CHAT_ON };
/** A family member whose plan has chat: not an admin, so no proposals and no Review. */
export const CHAT_FAMILY: Me = { ...FAMILY, capabilities: { ...FAMILY.capabilities, ...CHAT_ON } };

export const SESSION: ChatSessionOut = { id: "s-1", title: "Why did call_follower last trade?", created_at: "2026-12-20T09:00:00Z", updated_at: "2026-12-20T09:05:00Z", actions_enabled: true, messages: 2, pending_launch: null };
export const detail = (patch: Partial<ChatSessionDetail> = {}): ChatSessionDetail => ({ ...SESSION, items: [], truncated: false, ...patch });

export const USAGE: ChatUsage = {
  month_since: "2026-12-01T00:00:00Z",
  month_spent_usd: 1.25,
  month_allowance_usd: 5,
  month_remaining_usd: 3.75,
  month_turns: 14,
  today_spent_usd: 0.42,
  daily_budget_usd: 3,
  daily_hard_stop: true,
  available: true,
  reason: "",
  reason_code: "",
  model: "test-model",
  key_source: "sova",
  byo_key_allowed: false,
};

export const TOOLS: ChatToolInfo[] = [
  { name: "positions", tier: "read", description: "Open positions by strategy.", untrusted_output: false },
  { name: "events", tier: "read", description: "Stored news events.", untrusted_output: true },
  { name: "propose_action", tier: "propose", description: "Draft an owner action.", untrusted_output: false },
  { name: "launch_research", tier: "launch", description: "Ask to queue a research swarm on an event.", untrusted_output: false },
];

export const ref = (n: number, kind: string, id: string, label: string, patch: Partial<ChatRef> = {}): ChatRef => ({ n, kind, id, label, untrusted: false, flagged: false, ...patch });

export function proposal(patch: Partial<ProposalOut> = {}): ProposalOut {
  return {
    id: "pr-1",
    kind: "action",
    action: "pause",
    summary: "Pause call_follower",
    reason: "Three stop-outs in a row on the same theme.",
    evidence: [{ kind: "decision", id: "d-9", label: "call_follower sell SPY", untrusted: true, flagged: false }],
    status: "proposed",
    request: { method: "POST", path: "/api/v1/strategies/call_follower/pause", body: {} },
    expected: { status: "paper" },
    stale: false,
    stale_detail: "",
    created_at: "2026-12-20T09:04:00Z",
    created_by_kind: "chat_message",
    created_by_id: "m-2",
    chat_session_id: "s-1",
    decided_at: null,
    decided_by: null,
    decision_reason: null,
    audit_id: null,
    ...patch,
  };
}

export const proposals = (items: ProposalOut[]): ProposalsOut => ({ items, open: items.filter((item) => item.status === "proposed").length });

export const DONE = { session_id: "s-1", user_message_id: "m-1", message_id: "m-2", status: "complete", stop_reason: "end_turn", agent_run_id: "run-1" };
export const MESSAGES = "/api/v1/chat/sessions/s-1/messages";

/** The chat endpoints with quiet answers; `over` replaces or adds. A new conversation gets id s-1. */
export function chatApi(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    "/api/v1/chat/sessions": (sent: Sent) => (sent.method === "POST" ? { ...SESSION, title: "", messages: 0 } : []),
    "/api/v1/chat/sessions/s-1": detail(),
    "/api/v1/chat/usage": USAGE,
    "/api/v1/chat/tools": TOOLS,
    "/api/v1/proposals?limit=200": proposals([]),
    ...over,
  };
}

export const posts = (sent: Sent[], path: string) => sent.filter((request) => request.method === "POST" && request.path === path);

/** Opens the dock from the top bar and returns it. */
export async function openDock(): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole("button", { name: "Open chat" }));
  return screen.findByRole("complementary", { name: "Chat" });
}

/** Types a message and presses Enter. */
export async function say(dock: HTMLElement, text: string): Promise<void> {
  const field = within(dock).getByRole("textbox", { name: "Message" });
  fireEvent.change(field, { target: { value: text } });
  fireEvent.keyDown(field, { key: "Enter" });
  await waitFor(() => expect((field as HTMLTextAreaElement).value).toBe(""));
}
