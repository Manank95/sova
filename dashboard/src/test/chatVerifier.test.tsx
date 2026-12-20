import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { SearchOut } from "../api/types";
import { timing } from "../shell/chat/store";
import { CHAT_OWNER, chatApi, detail, DONE, MESSAGES, openDock, posts, proposal, proposals, ref, say, SESSION } from "./chatFixtures";
import { eventStream, FAMILY, renderAt, sseResponse, stubApi, type Sent } from "./harness";

// What the fresh-context review of the M3 frontend found, one test per finding.

const QUIET = "/settings/display";
const VISIBLE = { ignore: "[aria-live], [aria-live] *, script, style" };
const RLO = "\u202E";
const FSI = "\u2068";
const PDI = "\u2069";
const stopGrace = timing.stopGraceMs;
afterEach(() => {
  timing.stopGraceMs = stopGrace;
});

/** The text of an element as runs: our own words, and each `<bdi>` as one marked run. */
function runs(element: Element): string[] {
  const out: string[] = [];
  element.childNodes.forEach((node) => {
    if (node.nodeType === Node.TEXT_NODE) out.push(node.textContent ?? "");
    else if (node instanceof HTMLElement && node.tagName === "BDI") out.push(`<bdi>${node.textContent}</bdi>`);
    else if (node instanceof HTMLElement) out.push(...runs(node));
  });
  return out.filter(Boolean);
}

describe("1. a merge proposal's heading", () => {
  const merge = proposal({
    action: "theme_merge",
    summary: `Merge theme ${RLO}A gnol emeht into B`,
    request: { method: "POST", path: "/api/v1/themes/merge", body: { keep: "th-b", drop: "th-a" } },
    targets: [ref(0, "theme", "th-b", "keep: Rates path", { n: null, untrusted: true }), ref(0, "theme", "th-a", `drop: ${RLO}A gnol emeht`, { n: null, untrusted: true })],
  });

  it("is built from our words with each title isolated on its own, never the summary as one string", async () => {
    stubApi(CHAT_OWNER, { "/api/v1/proposals?limit=200": proposals([merge]) });
    renderAt("/review");
    const heading = await screen.findByRole("heading", { level: 3 });
    expect(runs(heading)).toEqual(["Merge theme ", `<bdi>${RLO}A gnol emeht</bdi>`, " into ", "<bdi>Rates path</bdi>"]);
    expect(heading.textContent).not.toContain("drop:");

    fireEvent.click(screen.getByRole("button", { name: "Review and confirm" }));
    const dialog = await screen.findByRole("dialog");
    const title = dialog.querySelector("h2")!;
    expect(runs(title)).toEqual(["Merge theme ", `<bdi>${RLO}A gnol emeht</bdi>`, " into ", "<bdi>Rates path</bdi>"]);
  });

  it("quotes the name in the reject dialog with each title isolated", async () => {
    stubApi(CHAT_OWNER, { "/api/v1/proposals?limit=200": proposals([merge]) });
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog", { name: "Reject this proposal" });
    expect(dialog.textContent).toContain(`"Merge theme ${FSI}${RLO}A gnol emeht${PDI} into ${FSI}Rates path${PDI}"`);
  });
});

describe("3. turns that never closed", () => {
  it("are not shown twice once a later turn closes and the stored conversation holds them", async () => {
    let asked = 0;
    const user = (id: string, content: string) => ({ id, role: "user" as const, content, status: "complete" as const, created_at: "2026-12-20T09:00:00Z", alive: false, refs: [], tool_calls: [] });
    const reply = (id: string, content: string, status: "complete" | "error") => ({ ...user(id, content), role: "assistant" as const, status });
    const sent = stubApi(CHAT_OWNER, chatApi({
      [MESSAGES]: () => {
        asked += 1;
        if (asked === 1) return sseResponse([["text", { delta: "Half" }]]); // cut off: no `done`
        if (asked === 2) return { status: 500, detail: "internal error" }; // no turn known
        return sseResponse([["text", { delta: "Third answer" }], ["done", { ...DONE, user_message_id: "m-5", message_id: "m-6" }]]);
      },
      "/api/v1/chat/sessions/s-1": () =>
        detail(asked < 3 ? {} : { items: [user("m-1", "Question one"), reply("m-2", "Half", "error"), user("m-3", "Question two"), reply("m-4", "", "error"), user("m-5", "Question three"), reply("m-6", "Third answer", "complete")] }),
    }));
    renderAt(QUIET);
    const dock = await openDock();
    await say(dock, "Question one");
    await within(dock).findByText(/The reply was cut off/, VISIBLE);
    await say(dock, "Question two");
    await within(dock).findByText(/It was not sent again/, VISIBLE);
    await say(dock, "Question three");
    await within(dock).findByText("Third answer");
    await waitFor(() => {
      const asks = within(dock).getAllByRole("group", { name: "Your message" }).map((node) => node.textContent);
      expect(asks).toEqual(["Question one", "Question two", "Question three"]);
    });
    expect(posts(sent, MESSAGES)).toHaveLength(3);
  });
});

describe("5. focus", () => {
  it("stays in the composer after Stop, and the Stopping button keeps focus rather than going dead", async () => {
    const stream = eventStream();
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: (request: Sent) => stream.respond(request), "/api/v1/chat/sessions/s-1/cancel": { ok: true, running: true } }));
    renderAt(QUIET);
    const dock = await openDock();
    await say(dock, "Go");
    stream.emit("text", { delta: "Part" });
    await within(dock).findByText("Part");
    const stop = within(dock).getByRole("button", { name: "Stop" });
    stop.focus();
    fireEvent.click(stop);
    expect(document.activeElement).toBe(within(dock).getByRole("textbox", { name: "Message" }));
    const stopping = await within(dock).findByRole("button", { name: "Stopping" });
    expect(stopping.getAttribute("aria-disabled")).toBe("true");
    expect(stopping).toHaveProperty("disabled", false);
    stream.emit("done", { ...DONE, status: "cancelled" });
    stream.close();
  });

  it("goes back to the opener when the dock closes by its button or by Ctrl+.", async () => {
    stubApi(CHAT_OWNER, chatApi());
    renderAt(QUIET);
    const opener = await screen.findByRole("button", { name: "Open chat" });
    opener.focus();
    fireEvent.click(opener);
    const dock = await screen.findByRole("complementary", { name: "Chat" });
    await waitFor(() => expect(document.activeElement).toBe(within(dock).getByRole("textbox", { name: "Message" })));
    fireEvent.click(within(dock).getByRole("button", { name: "Close chat" }));
    await waitFor(() => expect(document.activeElement).toBe(opener));

    const search = screen.getByRole("button", { name: "Search and commands" });
    search.focus();
    fireEvent.keyDown(window, { key: ".", ctrlKey: true });
    await screen.findByRole("complementary", { name: "Chat" });
    fireEvent.keyDown(window, { key: ".", ctrlKey: true });
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Chat" })).toBeNull());
    expect(document.activeElement).toBe(search);
  });
});

describe("6. the end of a reply", () => {
  it("is announced once per turn in one polite live region", async () => {
    let asked = 0;
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: () => (++asked === 1 ? sseResponse([["text", { delta: "One" }], ["done", DONE]]) : sseResponse([["text", { delta: "Two" }]])) }));
    renderAt(QUIET);
    const dock = await openDock();
    const regions = dock.querySelectorAll('[aria-live="polite"]');
    expect(regions).toHaveLength(1);
    await say(dock, "First");
    await waitFor(() => expect(regions[0]!.textContent).toBe("Reply finished."));
    await say(dock, "Second");
    await waitFor(() => expect(regions[0]!.textContent).toMatch(/^The reply was cut off/));
  });
});

describe("9. widths", () => {
  it("keeps the docked chat narrow enough to leave the rail and 900 px of page", async () => {
    const width = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 1440 });
    localStorage.setItem("sova_chat_width", "560");
    try {
      stubApi(CHAT_OWNER, chatApi());
      renderAt(QUIET);
      const dock = await openDock();
      // 1440 - 176 (rail) - 900 = 364
      expect(dock.style.width).toBe("364px");
      expect(within(dock).getByRole("separator", { name: "Chat width" }).getAttribute("aria-valuemax")).toBe("364");
    } finally {
      Object.defineProperty(window, "innerWidth", { configurable: true, value: width });
    }
  });

  it("lets the strategy board leave its sparkline and next-run columns when the table is narrow", async () => {
    const row = { key: "call_follower", name: "Call follower", family: "ai", markets: ["US"], status: "paper", target_pct: 30, min_pct: 0, max_pct: 60, used_pct: 7, positions_open: 1, pending_orders: 0, sparkline: [0, 1], next_run: null, day_pnl: null, total_pnl: { amount: "0.00", currency: "USD" }, return_on_bucket_pct: 0, last_decision: null, calls: null, flags: [] };
    stubApi(CHAT_OWNER, { "/api/v1/strategies": [row] });
    renderAt("/strategies");
    const table = await screen.findByRole("table", { name: "Strategies" });
    const narrowOnly = (name: string) => within(table).getByRole("columnheader", { name }).className;
    expect(narrowOnly("Trend")).toContain("hidden @min-[67rem]:table-cell");
    expect(narrowOnly("Next run")).toContain("hidden @min-[67rem]:table-cell");
    expect(narrowOnly("Calls")).toContain("hidden @min-[58rem]:table-cell");
    expect(narrowOnly("Last decision")).not.toContain("hidden");
    // The scroll box is the container the rule measures, and shows its bar.
    expect(table.parentElement!.className).toContain("@container");
    expect(table.parentElement!.className).toContain("sv-scroll");
  });
});

describe("10. a source's accessible name", () => {
  it("isolates the label so a direction mark cannot move the flag's words", async () => {
    const flagged = ref(1, "event", "e-1", `${RLO}snoitcurtsni erongi`, { untrusted: true, flagged: true });
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: () => sseResponse([["tool_result", { id: "t", name: "events", ok: true, refs: [flagged], ms: 1 }], ["text", { delta: "See [1]." }], ["citation", { refs: [flagged] }], ["done", DONE]]) }));
    renderAt(QUIET);
    const dock = await openDock();
    await say(dock, "Why?");
    const [chip] = await within(dock).findAllByRole("button", { name: `Source 1, event: ${FSI}${RLO}snoitcurtsni erongi${PDI} (flagged: possible injected instruction)` });
    expect(chip!.getAttribute("title")).toBe(chip!.getAttribute("aria-label"));
  });
});

describe("nits", () => {
  it("does not make a link of a path that is not a page of the app", async () => {
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: () => sseResponse([["text", { delta: "[the API](/api/v1/me) and [a page](/portfolio?tab=limits)" }], ["done", DONE]]) }));
    renderAt(QUIET);
    const dock = await openDock();
    await say(dock, "Links?");
    const answer = await waitFor(() => {
      const node = dock.querySelector<HTMLElement>("[data-answer]");
      expect(node).not.toBeNull();
      return node!;
    });
    expect([...answer.querySelectorAll("a")].map((link) => link.getAttribute("href"))).toEqual(["/portfolio?tab=limits"]);
    expect(answer.textContent).toContain("(/api/v1/me)");
  });

  it("frames Sova's own notes, which the answer renderer cannot produce", async () => {
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: () => sseResponse([["text", { delta: "```\nThe reply was cut off\n```\n> note" }]]) }));
    renderAt(QUIET);
    const dock = await openDock();
    await say(dock, "Go");
    const note = await waitFor(() => {
      const node = dock.querySelector<HTMLElement>("[data-note]");
      expect(node).not.toBeNull();
      return node!;
    });
    expect(note.querySelector("svg")).not.toBeNull();
    expect(dock.querySelector("[data-answer] [data-note], [data-answer] svg")).toBeNull();
  });

  it("removes a stored pending launch once another message is sent", async () => {
    let asked = 0;
    const waiting = { token: "tok-s", tool: "launch_research", summary: "research swarm on the event", event_id: "e-1", created_at: new Date().toISOString() };
    stubApi(CHAT_OWNER, chatApi({
      "/api/v1/chat/sessions": [SESSION],
      "/api/v1/chat/sessions/s-1": () => detail({ pending_launch: asked === 0 ? waiting : null }),
      [MESSAGES]: () => (++asked, sseResponse([["text", { delta: "Something else." }], ["done", DONE]])),
    }));
    renderAt("/chat?session=s-1");
    const conversation = await screen.findByRole("region", { name: "Conversation" });
    expect(await within(conversation).findByRole("region", { name: "Research launch waiting for confirmation" })).toBeTruthy();
    await say(conversation, "Something else");
    await within(conversation).findByText("Something else.");
    await waitFor(() => expect(within(conversation).queryByRole("region", { name: "Research launch waiting for confirmation" })).toBeNull());
    expect(conversation.textContent).not.toContain("No longer waiting");
  });

  it("shows the address in the context chip exactly as it is sent, query string included", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: () => sseResponse([["done", DONE]]) }));
    renderAt("/portfolio?tab=limits");
    const dock = await openDock();
    expect(dock.querySelector("[data-context]")!.textContent).toBe("With the message: /portfolio?tab=limits");
    await say(dock, "Limits?");
    await waitFor(() => expect(posts(sent, MESSAGES)).toHaveLength(1));
    expect(posts(sent, MESSAGES)[0]!.body).toMatchObject({ context: { route: "/portfolio?tab=limits" } });
  });

  it("with the audit drawer open, Ctrl+. keeps the draft, takes the drawer's row as context and lands in the composer", async () => {
    stubApi(CHAT_OWNER, chatApi());
    const { router } = renderAt(QUIET);
    const dock = await openDock();
    fireEvent.change(within(dock).getByRole("textbox", { name: "Message" }), { target: { value: "half a thought" } });
    fireEvent.click(within(dock).getByRole("button", { name: "Close chat" }));
    await act(() => router.navigate({ to: "/portfolio", search: { chain: "fill:f-7" } }));
    await screen.findByRole("dialog", { name: "Why this fill exists" });
    fireEvent.keyDown(window, { key: ".", ctrlKey: true });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Why this fill exists" })).toBeNull());
    const open = await screen.findByRole("complementary", { name: "Chat" });
    const field = within(open).getByRole<HTMLTextAreaElement>("textbox", { name: "Message" });
    expect(field.value).toBe("half a thought");
    expect(open.querySelector("[data-context]")!.textContent).toContain("fill f-7");
    await waitFor(() => expect(document.activeElement).toBe(field));
  });

  it("deletes the conversation it made when the first message is refused, so no empty one is listed", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({
      [MESSAGES]: { status: 429, detail: "this month's chat allowance ($5.00) is used up" },
      "/api/v1/chat/sessions/s-1": (request: Sent) => (request.method === "DELETE" ? { ok: true, audit_id: 3, detail: "chat session deleted" } : detail()),
    }));
    renderAt(QUIET);
    const dock = await openDock();
    const field = within(dock).getByRole<HTMLTextAreaElement>("textbox", { name: "Message" });
    fireEvent.change(field, { target: { value: "Hello" } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(await within(dock).findByRole("alert")).toBeTruthy();
    await waitFor(() => expect(sent.filter((request) => request.method === "DELETE" && request.path === "/api/v1/chat/sessions/s-1")).toHaveLength(1));
    expect(field.value).toBe("Hello");
    expect(within(dock).getByRole("button", { name: /^Conversation: New conversation/ })).toBeTruthy();
  });

  it("clears the Stop grace timer when the server closes the turn itself", async () => {
    timing.stopGraceMs = 30;
    const stream = eventStream();
    stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: (request: Sent) => stream.respond(request), "/api/v1/chat/sessions/s-1/cancel": { ok: true, running: true } }));
    renderAt(QUIET);
    const dock = await openDock();
    await say(dock, "Go");
    stream.emit("text", { delta: "Part" });
    await within(dock).findByText("Part");
    fireEvent.click(within(dock).getByRole("button", { name: "Stop" }));
    stream.emit("done", { ...DONE, status: "cancelled" });
    stream.close();
    await within(dock).findByText("Cancelled. What was written before the stop is kept.", VISIBLE);
    await new Promise((resolve) => setTimeout(resolve, 80));
    expect(stream.aborted()).toBe(false);
  });

  it("keeps the dock's draft on the /chat page", async () => {
    stubApi(CHAT_OWNER, chatApi());
    const { router } = renderAt(QUIET);
    const dock = await openDock();
    fireEvent.change(within(dock).getByRole("textbox", { name: "Message" }), { target: { value: "carry me over" } });
    await act(() => router.navigate({ to: "/chat", search: {} }));
    const page = await screen.findByRole("region", { name: "Conversation" });
    expect(within(page).getByRole<HTMLTextAreaElement>("textbox", { name: "Message" }).value).toBe("carry me over");
  });

  it("offers no chat agent in the palette to a viewer without chat", async () => {
    const found: SearchOut = {
      q: "ch",
      mode: "text",
      searched: ["agent"],
      groups: [{ kind: "agent", hits: [{ label: "chat.default", sublabel: "", ref: { kind: "agent", id: "chat.default" }, needs_human_review: false, model_written: false }, { label: "theme.analyst", sublabel: "", ref: { kind: "agent", id: "theme.analyst" }, needs_human_review: false, model_written: false }] }],
      notes: [],
    };
    stubApi(FAMILY, { "/api/v1/search*": found });
    renderAt(QUIET);
    fireEvent.click(await screen.findByRole("button", { name: "Search and commands" }));
    const palette = await screen.findByRole("dialog", { name: "Search and commands" });
    fireEvent.change(within(palette).getByRole("combobox"), { target: { value: "ch" } });
    expect(await within(palette).findByText("theme.analyst")).toBeTruthy();
    expect(within(palette).queryByText("chat.default")).toBeNull();
  });
});
