import { QueryClient } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen as page } from "@testing-library/react";
import { vi } from "vitest";
import { App } from "../App";
import type { Me, Money } from "../api/types";
import { createAppRouter } from "../router";

// The whole app in jsdom against a table of canned /api/v1 answers, for the fund screens.

export const usd = (amount: string | null): Money => ({ amount, currency: "USD" });
export const inr = (amount: string | null): Money => ({ amount, currency: "INR" });

const owner = { id: "u-owner", email: "owner@example.test", display_name: "Owner", role: "owner", is_active: true };
export const guest = { id: "u-guest", email: "guest@example.test", display_name: "Guest Person", role: "family", is_active: true };

export const OWNER: Me = {
  user: owner,
  is_admin: true,
  plan: "owner",
  sections: ["performance", "portfolio", "positions", "calls", "themes", "news", "reports"],
  report_kinds: ["*"],
  capabilities: {},
  hide_amounts: false,
  viewing_as: null,
  base_currency: "USD",
  execution_mode: "paper",
  memory: false,
};
// The seeded family plan: no chat, intelligence live.
export const FAMILY: Me = { ...OWNER, user: guest, is_admin: false, plan: "family", hide_amounts: true, capabilities: { intelligence: { enabled: true, limits: {} } } };

export interface Sent {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
  /** The request's AbortSignal, when it had one. */
  signal?: AbortSignal;
}

/** A canned answer: JSON, `{status, detail}` for a refusal, a ready `Response` (a stream), or
 * a function of the request returning any of those. A function that throws is a request that
 * never got an answer. */
type Answer = unknown | ((sent: Sent) => unknown | { status: number; detail: string });

/**
 * Stubs fetch with `answers` keyed by path (query string included; a key ending in `*` matches
 * by prefix). Anything else is a 404, which also sends the activity feed to polling. Returns
 * the requests made, in order.
 */
export function stubApi(me: Me, answers: Record<string, Answer>): Sent[] {
  const sent: Sent[] = [];
  const table: Record<string, Answer> = { "/api/v1/me": me, "/api/v1/markets/sessions": [], "/api/v1/desk/attention": [], "/api/v1/activity*": { items: [], next_cursor: "c0" }, ...answers };
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const request: Sent = { method: init?.method ?? "GET", path: url, headers: (init?.headers ?? {}) as Record<string, string>, body: init?.body ? JSON.parse(String(init.body)) : undefined, signal: init?.signal ?? undefined };
    sent.push(request);
    const key = Object.keys(table).find((candidate) => (candidate.endsWith("*") ? url.startsWith(candidate.slice(0, -1)) : candidate === url));
    if (!key) return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
    const entry = table[key];
    // A function may answer later (a slow read): its promise is awaited.
    const body = await (typeof entry === "function" ? (entry as (sent: Sent) => unknown)(request) : entry);
    if (body instanceof Response) return body;
    if (body && typeof body === "object" && "status" in body && "detail" in body && typeof body.status === "number") {
      return new Response(JSON.stringify({ detail: body.detail }), { status: body.status });
    }
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  return sent;
}

export function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createAppRouter(createMemoryHistory({ initialEntries: [path] }));
  return { router, queryClient, ...render(<App router={router} queryClient={queryClient} />) };
}

// ---- server-sent events, for the chat message stream

const frame = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const SSE = { status: 200, headers: { "Content-Type": "text/event-stream" } };

/** A finished event stream: every event, then the end of the body. */
export function sseResponse(events: readonly (readonly [string, unknown])[]): Response {
  return new Response(events.map(([event, data]) => frame(event, data)).join(""), SSE);
}

/**
 * An event stream the test writes as it goes. `respond` is the answer to the message POST; it
 * ties the stream to the request's AbortSignal, so an aborted request stops being readable.
 */
export function eventStream() {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) });
  let signal: AbortSignal | undefined;
  return {
    respond(sent: Sent): Response {
      signal = sent.signal;
      signal?.addEventListener("abort", () => controller.error(new DOMException("aborted", "AbortError")));
      return new Response(body, SSE);
    },
    emit: (event: string, data: unknown) => controller.enqueue(encoder.encode(frame(event, data))),
    raw: (text: string) => controller.enqueue(encoder.encode(text)),
    close: () => controller.close(),
    aborted: () => signal?.aborted ?? false,
  };
}

/** Chooses an option of a `SelectField` the way a person does: open the list, click the row. */
export async function choose(label: string | RegExp, option: string | RegExp): Promise<void> {
  const trigger = page.getByLabelText(label, { selector: "button" });
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  if (trigger.getAttribute("aria-expanded") !== "true") fireEvent.click(trigger);
  fireEvent.click(await page.findByRole("option", { name: option }));
}
