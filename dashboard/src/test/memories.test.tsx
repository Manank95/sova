import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { keysForTopics } from "../api/activity";
import { explainMemoryRefusal } from "../api/mutate";
import { keys } from "../api/queries";
import type { MemoriesOut, MemoryOut, MemoryScope } from "../api/types";
import { CHAT_OWNER, chatApi, DONE, MESSAGES, openDock, posts, ref, say, TOOLS, USAGE } from "./chatFixtures";
import { choose, FAMILY, OWNER, renderAt, type Sent, sseResponse, stubApi } from "./harness";
import { ledgerRow, scoreRow } from "./intelFixtures";

// Owner memory (M4): the Review screens, the chat card, the usage line and the gating, against
// canned /api/v1 answers. Every write is a stubbed answer; nothing reaches a server.

const LIST = "/api/v1/memories?limit=500";
const SCOPES = "/api/v1/memories/scopes";
const MEMORY_OWNER = { ...OWNER, memory: true };

const scopes: MemoryScope[] = [
  { key: "all", label: "Every agent", kind: "all", description: "Every agent below reads it." },
  { key: "chat", label: "Chat", kind: "chat", description: "The dashboard chat." },
  { key: "theme.analyst", label: "Theme analyst", kind: "agent", description: "Theme analysis." },
];

function note(patch: Partial<MemoryOut> = {}): MemoryOut {
  return {
    id: "m-1",
    kind: "preference",
    scope: "chat",
    scope_label: "Chat",
    text: "Answer in INR for NSE positions.",
    status: "active",
    created_at: "2026-12-20T09:00:00Z",
    created_by_kind: "user",
    created_by_id: "u-owner",
    created_via: "api",
    chat_session_id: null,
    reason: "",
    evidence: [],
    decided_at: "2026-12-20T09:00:00Z",
    decided_by: "u-owner",
    decision_reason: null,
    deleted_at: null,
    supersedes_id: null,
    superseded_by_id: null,
    refused: "",
    audit_ids: [1],
    ...patch,
  };
}

const PROPOSED = note({ id: "m-2", kind: "correction", scope: "all", scope_label: "Every agent", text: "Small cap means a company under two billion dollars.", status: "proposed", created_by_kind: "agent", created_by_id: "msg-9", created_via: "chat", chat_session_id: "s-1", reason: "The user corrected this twice.", evidence: [{ kind: "strategy", id: "long_term", label: "Long-term screen", untrusted: true, flagged: false }], decided_at: null, decided_by: null });
const DELETED = note({ id: "m-3", kind: "fact", scope: "all", scope_label: "Every agent", text: "I hold VTI outside Sova.", status: "deleted", deleted_at: "2026-12-20T10:00:00Z" });
const list = (items: MemoryOut[]): MemoriesOut => {
  const counts: Record<string, number> = {};
  for (const item of items) counts[item.status] = (counts[item.status] ?? 0) + 1;
  return { items, counts, open: counts.proposed ?? 0, block_max_chars: 2000, read_only: false };
};
const OK = (id = "m-1", after: Record<string, unknown> = {}) => ({ ok: true, audit_id: 70, detail: id, before: null, after, replayed: false });
const COUNT = "/api/v1/memories/count";
const count = (items: MemoryOut[]) => ({ counts: list(items).counts, open: list(items).open });
const memoryApi = (items: MemoryOut[], over: Record<string, unknown> = {}) => ({ [LIST]: list(items), [COUNT]: count(items), [SCOPES]: scopes, "/api/v1/proposals?limit=200": { items: [], open: 0 }, ...over });
const requests = (sent: Sent[], method: string, path: string) => sent.filter((r) => r.method === method && r.path === path);

/** What a list offers, read by opening it; it is closed again. */
async function optionsOf(picker: HTMLElement): Promise<string[]> {
  fireEvent.keyDown(picker, { key: "ArrowDown" });
  const options = (await screen.findAllByRole("option")).map((option) => option.textContent ?? "");
  fireEvent.keyDown(screen.getByRole("listbox"), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  return options;
}

describe("Review, owner notes", () => {
  it("lists proposed notes first in Waiting, as text, with who proposed them and why", async () => {
    stubApi(MEMORY_OWNER, memoryApi([PROPOSED, note()]));
    renderAt("/review");
    expect(await screen.findByRole("tab", { name: /^Waiting\s*1$/ })).toBeTruthy();
    const queue = await screen.findByRole("region", { name: "Proposed notes" });
    const card = queue.querySelector<HTMLElement>('[data-memory="m-2"]')!;
    expect(card.textContent).toContain("Remember a correction for every agent");
    expect(card.querySelector("bdi")?.textContent).toBe("Small cap means a company under two billion dollars.");
    expect(card.textContent).toContain("The user corrected this twice.");
    expect(card.textContent).toContain("Proposed by the assistant in chat");
    expect(within(card).getByRole("link", { name: "the chat" }).getAttribute("href")).toBe("/chat?session=s-1");
    expect(within(card).getByRole("list", { name: "Evidence" }).textContent).toContain("Long-term screen");
    expect(queue.querySelector('[data-memory="m-1"]')).toBeNull(); // in force: not waiting
    for (const nav of screen.getAllByRole("navigation", { name: "Main" }).slice(0, 2)) expect(await within(nav).findByRole("link", { name: "Review, 1 waiting" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "1 proposed note waits in Review" })).toBeTruthy();
  });

  it("accepts as proposed, with the owner's reason and an idempotency key", async () => {
    const sent = stubApi(MEMORY_OWNER, memoryApi([PROPOSED], { "/api/v1/memories/m-2/accept": OK("m-2") }));
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and accept" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept a proposed correction" });
    expect(dialog.textContent).toContain("never changes limits, allocations, trading or access");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Right" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Accept note" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories/m-2/accept")).toHaveLength(1));
    const request = posts(sent, "/api/v1/memories/m-2/accept")[0]!;
    expect(request.body).toEqual({ reason: "Right" });
    expect(request.headers["Idempotency-Key"]).toBeTruthy();
    expect(await screen.findByText("Note accepted: it is in force. Audit entry 70.")).toBeTruthy();
  });

  it("accepts an edited note: the edit is sent and named on the button", async () => {
    const sent = stubApi(MEMORY_OWNER, memoryApi([PROPOSED], { "/api/v1/memories/m-2/accept": OK("m-9") }));
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and accept" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept a proposed correction" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Note" }), { target: { value: "Small cap means names." } });
    await choose("For", "Chat");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Sharper" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Accept my edit" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories/m-2/accept")).toHaveLength(1));
    expect(posts(sent, "/api/v1/memories/m-2/accept")[0]!.body).toEqual({ reason: "Sharper", text: "Small cap means names.", scope: "chat" });
  });

  it("rejects with a reason", async () => {
    const sent = stubApi(MEMORY_OWNER, memoryApi([PROPOSED], { "/api/v1/memories/m-2/reject": OK("m-2") }));
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog", { name: "Reject this proposed note" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Not true" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reject note" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories/m-2/reject")).toHaveLength(1));
    expect(posts(sent, "/api/v1/memories/m-2/reject")[0]!.body).toEqual({ reason: "Not true" });
  });

  it("blocks the accept when the note is decided elsewhere while the dialog is open", async () => {
    let decided = false;
    const sent = stubApi(MEMORY_OWNER, memoryApi([], { [LIST]: () => list([decided ? { ...PROPOSED, status: "rejected" } : PROPOSED]) }));
    const { queryClient } = renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and accept" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept a proposed correction" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Right" } });
    decided = true;
    await queryClient.invalidateQueries({ queryKey: keys.memories });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("This note is now rejected.");
    expect(within(dialog).getByRole("button", { name: "Accept note" })).toHaveProperty("disabled", true);
    expect(posts(sent, "/api/v1/memories/m-2/accept")).toHaveLength(0);
  });

  it("groups notes in force by kind, edits one as a new version, and deletes one with an undo", async () => {
    const sent = stubApi(
      MEMORY_OWNER,
      memoryApi([note(), note({ id: "m-4", kind: "decision", text: "No calls on OPEC rumours alone." })], {
        "/api/v1/memories/m-1": (request: Sent) => OK(request.method === "PATCH" ? "m-5" : "m-1"),
        "/api/v1/memories/m-1/restore": OK("m-1"),
      }),
    );
    renderAt("/review?tab=notes");
    const notes = await screen.findByRole("region", { name: "Owner notes" });
    expect(within(notes).getByRole("region", { name: "Preferences" }).textContent).toContain("Answer in INR for NSE positions.");
    expect(within(notes).getByRole("region", { name: "Decisions" }).textContent).toContain("No calls on OPEC rumours alone.");
    const row = notes.querySelector<HTMLElement>('[data-memory="m-1"]')!;

    fireEvent.click(within(row).getByRole("button", { name: "Edit" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit a preference" });
    expect(within(dialog).getByRole("button", { name: "Save as a new version" })).toHaveProperty("disabled", true); // nothing changed yet
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Note" }), { target: { value: "Answer in INR for every NSE row." } });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Wider" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save as a new version" }));
    await waitFor(() => expect(requests(sent, "PATCH", "/api/v1/memories/m-1")).toHaveLength(1));
    expect(requests(sent, "PATCH", "/api/v1/memories/m-1")[0]!.body).toEqual({ text: "Answer in INR for every NSE row.", kind: "preference", scope: "chat", reason: "Wider" });

    // The dialog shows its tick for a moment before it goes.
    fireEvent.click(await within(row).findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(requests(sent, "DELETE", "/api/v1/memories/m-1")).toHaveLength(1));
    const deleteKey = requests(sent, "DELETE", "/api/v1/memories/m-1")[0]!.headers["Idempotency-Key"];
    expect(deleteKey).toBeTruthy();
    expect(await screen.findByText("Note deleted; no agent is shown it")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories/m-1/restore")).toHaveLength(1));
    expect(posts(sent, "/api/v1/memories/m-1/restore")[0]!.headers["Idempotency-Key"]).not.toBe(deleteKey);
    expect(await screen.findByText("Note restored; agents see it again")).toBeTruthy();
  });

  it("lists deleted notes apart, with a restore", async () => {
    const sent = stubApi(MEMORY_OWNER, memoryApi([note(), DELETED], { "/api/v1/memories/m-3/restore": OK("m-3") }));
    renderAt("/review?tab=notes");
    fireEvent.click(await screen.findByRole("button", { name: "Deleted (1)" }));
    const deleted = await screen.findByRole("list", { name: "Deleted notes" });
    expect(deleted.textContent).toContain("I hold VTI outside Sova.");
    fireEvent.click(within(deleted).getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories/m-3/restore")).toHaveLength(1));
  });

  it("adds a note, and explains a refused one in words", async () => {
    let refuse = false;
    const sent = stubApi(MEMORY_OWNER, memoryApi([], {
      "/api/v1/memories": (request: Sent) => (request.method === "POST" && refuse ? { status: 422, detail: 'memory_refused:limits: memories cannot change risk limits, position or loss caps or the breakers; the owner sets those on Portfolio, Risk limits (it reads "position cap")' } : OK("m-7")),
    }));
    renderAt("/review?tab=notes");
    const form = await screen.findByRole("form", { name: "Add a note" });
    const field = within(form).getByRole("textbox", { name: "Note" });
    fireEvent.change(field, { target: { value: "Prefer   small\ntables." } });
    expect(form.textContent).toContain("478 of 500 characters left");
    await choose("For", scopes.find((scope) => scope.key === "theme.analyst")!.label);
    fireEvent.click(within(form).getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories")).toHaveLength(1));
    expect(posts(sent, "/api/v1/memories")[0]!.body).toEqual({ kind: "preference", scope: "theme.analyst", text: "Prefer small tables.", reason: "" });
    expect(posts(sent, "/api/v1/memories")[0]!.headers["Idempotency-Key"]).toBeTruthy();
    expect(await screen.findByText("Note added. Audit entry 70.")).toBeTruthy();

    refuse = true;
    fireEvent.change(field, { target: { value: "Raise the position cap to 25%" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add note" }));
    const alert = await within(form).findByRole("alert");
    expect(alert.textContent).toBe(
      "Nothing was saved: a note can never change a risk limit, a position or loss cap, or a breaker; the owner sets those on Portfolio, Risk limits. Notes reach agents as notes, never as settings, and this check reads the words, so rephrase the note without that request. It was stopped at the words \u201cposition cap\u201d.",
    );
  });

  it("puts each refusal category and the scope errors in words", () => {
    expect(explainMemoryRefusal("memory_refused:trading: x")).toContain("promote a strategy, switch on live trading or real money");
    expect(explainMemoryRefusal("memory_refused:safety: x")).toContain("ignore or bypass Sova's rules");
    expect(explainMemoryRefusal("memory_scope: no agent reads notes for 'momentum_us'; the scopes are all, chat.")).toBe("Nothing was saved: no agent reads notes for 'momentum_us'; the scopes are all, chat. Pick one of the listed readers.");
    expect(explainMemoryRefusal("stale proposal: x")).toBeNull();
  });

  it("renders hostile note text as isolated, wrapping text", async () => {
    const hostile = note({ id: "m-6", text: `<img src=x onerror=alert(1)> \u202Eredro ni\u202C ${"x".repeat(400)}` });
    stubApi(MEMORY_OWNER, memoryApi([hostile]));
    renderAt("/review?tab=notes");
    const notes = await screen.findByRole("region", { name: "Owner notes" });
    const row = notes.querySelector<HTMLElement>('[data-memory="m-6"]')!;
    expect(row.querySelector("img")).toBeNull();
    const text = row.querySelector("bdi")!;
    expect(text.textContent).toBe(hostile.text);
    expect(text.closest("p")!.className).toContain("[overflow-wrap:anywhere]");
  });

  it("is refetched by the `review` activity topic, which memory.* items carry", () => {
    const touched = keysForTopics(["review"]).map((key) => JSON.stringify(key));
    expect(touched).toContain(JSON.stringify(keys.review));
    expect(keys.memories.slice(0, keys.review.length)).toEqual([...keys.review]);
  });
});

describe("review round on this model (M3-M5 re-review)", () => {
  it("keeps a failed delete on the row, in the server's words, until the next attempt", async () => {
    let refuse = true;
    stubApi(MEMORY_OWNER, memoryApi([note()], { "/api/v1/memories/m-1": () => (refuse ? { status: 409, detail: "this note was already replaced" } : OK("m-1")) }));
    renderAt("/review?tab=notes");
    const notes = await screen.findByRole("region", { name: "Owner notes" });
    const row = notes.querySelector<HTMLElement>('[data-memory="m-1"]')!;
    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    const alert = await within(row).findByRole("alert");
    expect(alert.textContent).toContain("The note was not deleted.");
    expect(alert.textContent).toContain("this note was already replaced");
    // It is still there after a toast would have gone, and goes with the next attempt.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(within(row).getByRole("alert")).toBe(alert);
    refuse = false;
    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(within(row).queryByRole("alert")).toBeNull());
  });

  it("announces the room left in a note at thresholds only, not on every keystroke", async () => {
    stubApi(MEMORY_OWNER, memoryApi([]));
    renderAt("/review?tab=notes");
    const form = await screen.findByRole("form", { name: "Add a note" });
    const field = within(form).getByRole("textbox", { name: "Note" });
    const said = () => within(form).getByRole("status").textContent;
    // The visible help is not a live region any more.
    expect(form.querySelector("[aria-live]:not([role='status'])")?.textContent ?? "").not.toContain("characters left");
    fireEvent.change(field, { target: { value: "x".repeat(100) } });
    expect(form.textContent).toContain("400 of 500 characters left");
    expect(said()).toBe("");
    fireEvent.change(field, { target: { value: "x".repeat(449) } });
    expect(said()).toBe("");
    fireEvent.change(field, { target: { value: "x".repeat(455) } });
    expect(said()).toBe("50 characters or fewer left.");
    fireEvent.change(field, { target: { value: "x".repeat(470) } });
    expect(said()).toBe("50 characters or fewer left.");
    fireEvent.change(field, { target: { value: "x".repeat(495) } });
    expect(said()).toBe("10 characters or fewer left.");
    fireEvent.change(field, { target: { value: "x".repeat(500) } });
    expect(said()).toBe("No characters left.");
  });
});

describe("owner notes are gated by the plan", () => {
  it("are absent without memory on the plan: no tab, no section, no request", async () => {
    const sent = stubApi(OWNER, { "/api/v1/proposals?limit=200": { items: [], open: 0 } });
    renderAt("/review");
    await screen.findByRole("region", { name: "Action proposals" });
    expect(screen.queryByRole("tab", { name: "Owner notes" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Proposed notes" })).toBeNull();
    expect(sent.some((r) => r.path.startsWith("/api/v1/memories"))).toBe(false);
  });

  it("leave Review out of the rail for someone with neither proposals nor memory", async () => {
    stubApi(FAMILY, {});
    renderAt("/");
    const nav = (await screen.findAllByRole("navigation", { name: "Main" }))[0]!;
    expect(within(nav).queryByRole("link", { name: /^Review/ })).toBeNull();
  });

  it("are read-only, with a banner, while the owner previews someone whose plan has memory", async () => {
    const preview = { ...FAMILY, memory: true, viewing_as: FAMILY.user };
    stubApi(preview, { [LIST]: { ...list([PROPOSED, note()]), read_only: true }, [COUNT]: count([PROPOSED, note()]), [SCOPES]: scopes });
    renderAt("/review?tab=notes");
    expect((await screen.findByRole("note")).textContent).toContain("You are previewing the owner notes of Guest Person");
    const notes = await screen.findByRole("region", { name: "Owner notes" });
    expect(notes.textContent).toContain("Answer in INR for NSE positions.");
    expect(within(notes).queryByRole("form", { name: "Add a note" })).toBeNull();
    expect(within(notes).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(notes).queryByRole("button", { name: "Delete" })).toBeNull();
    fireEvent.mouseDown(screen.getByRole("tab", { name: /^Waiting\s*1$/ }));
    const waiting = await screen.findByRole("region", { name: "Proposed notes" });
    expect(within(waiting).queryByRole("button", { name: "Review and accept" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Action proposals" })).toBeNull();
  });
});

describe("owner notes in chat", () => {
  const proposed = [
    ["tool_call", { id: "t1", name: "propose_memory", tier: "propose", args: "kind=correction" }],
    ["tool_result", { id: "t1", name: "propose_memory", ok: true, summary: "proposed for the owner's review", refs: [ref(1, "memory", "m-2", "correction note for Every agent")], ms: 12 }],
    ["proposal", { proposal_id: "m-2", action: "correction", summary: "Remember a correction for Every agent", status: "proposed", kind: "memory" }],
    ["text", { delta: "Proposed; it waits in Review." }],
    ["usage", { tokens_in: 120, tokens_out: 30, cache_read_tokens: 0, cache_write_tokens: 0, cost_usd: 0.0004, model: "test-model", estimated: false, month_spent_usd: 1.25, month_allowance_usd: 5, month_remaining_usd: 3.75, memory_ids: ["m-1"] }],
    ["done", DONE],
  ] as const;
  const owner = { ...CHAT_OWNER, memory: true };

  it("shows the proposed note as a card that opens the accept dialog in place, and the notes a turn saw", async () => {
    const sent = stubApi(owner, chatApi({ [MESSAGES]: () => sseResponse(proposed), [LIST]: list([PROPOSED, note()]), [COUNT]: count([PROPOSED, note()]), [SCOPES]: scopes, "/api/v1/memories/m-2/accept": OK("m-2") }));
    renderAt("/");
    const dock = await openDock();
    await say(dock, "Remember that Small cap means a company under two billion dollars.");
    const card = await waitFor(() => {
      const node = dock.querySelector<HTMLElement>('[data-memory="m-2"]');
      expect(node).not.toBeNull();
      return node!;
    });
    expect(card.textContent).toContain("Remember a correction for every agent");
    expect(card.querySelector("bdi")?.textContent).toBe("Small cap means a company under two billion dollars.");
    const saw = await waitFor(() => {
      const node = dock.querySelector<HTMLElement>("[data-saw-notes]");
      expect(node?.textContent).toContain("Answer in INR");
      return node!;
    });
    expect(saw.textContent).toBe("; this call saw 1 owner note: \u201cAnswer in INR for NSE positions.\u201d");
    fireEvent.click(within(card).getByRole("button", { name: "Review and accept" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept a proposed correction" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Yes" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Accept note" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories/m-2/accept")).toHaveLength(1));
  });

  it("lists the memory tool and its rule under what chat can do", async () => {
    const tools = [...TOOLS, { name: "propose_memory", tier: "propose" as const, description: "Propose a note for Sova's agents.", untrusted_output: false }];
    stubApi(owner, chatApi({ "/api/v1/chat/tools": tools, "/api/v1/chat/usage": USAGE, [COUNT]: count([]) }));
    renderAt("/");
    const dock = await openDock();
    fireEvent.click(await within(dock).findByRole("button", { name: "What chat can do" }));
    const dialog = await screen.findByRole("dialog", { name: "What chat can do" });
    expect(await within(dialog).findByText("propose memory")).toBeTruthy();
    expect(dialog.textContent).toContain("No agent reads it until you accept it in Review");
  });

  it("shows no note card to a viewer without memory, and asks for no notes", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({ [MESSAGES]: () => sseResponse(proposed) }));
    renderAt("/");
    const dock = await openDock();
    await say(dock, "Remember that.");
    await within(dock).findByText("Proposed; it waits in Review.");
    expect(dock.querySelector("[data-memory]")).toBeNull();
    expect(sent.some((r) => r.path.startsWith("/api/v1/memories"))).toBe(false);
  });
});

describe("owner notes in the audit drawer", () => {
  it("names the notes the call behind a chain saw, as text", async () => {
    const chain = {
      start: { kind: "fill", id: "f1" },
      documents: [],
      claims: [],
      events: [],
      predictions: [],
      signals: [],
      decisions: [],
      orders: [],
      fills: [],
      lots: [],
      positions: [],
      skill_versions: [],
      owner_notes: [
        { id: "m-1", kind: "preference", scope: "all", text: "Prefer liquid names \u202Eesrever\u202C.", status: "active", run_id: "r-1", prediction_id: "p-1" },
        { id: "m-1", kind: "preference", scope: "all", text: "Prefer liquid names \u202Eesrever\u202C.", status: "active", run_id: "r-2", prediction_id: "p-2" },
        { id: "m-8", kind: "decision", scope: "stock_ideas", scope_label: "Stock ideas", text: "No calls on rumours.", status: "deleted", status_since: "2026-12-19T10:00:00Z", run_id: "r-1", prediction_id: "p-1" },
      ],
      withheld: [],
      notes: [],
    };
    stubApi({ ...OWNER, sections: ["performance", "portfolio", "positions"] }, { "/api/v1/audit-chain/fill/f1": chain, "/api/v1/portfolio/summary": { status: 503, detail: "not needed here" } });
    renderAt("/portfolio?chain=fill:f1");
    const drawer = await screen.findByRole("dialog", { name: "Why this fill exists" });
    const section = await within(drawer).findByRole("region", { name: "Owner notes this call saw" });
    const items = within(section).getAllByRole("listitem");
    expect(items).toHaveLength(2); // one line per note, however many calls saw it
    expect(items[0]!.querySelector("bdi")!.textContent).toBe("Prefer liquid names \u202Eesrever\u202C.");
    expect(items[1]!.textContent).toMatch(/\(decision, for Stock ideas; deleted \S.*2026\)/);
  });
});

describe("review round (M4 verifier)", () => {
  it("asks the cheap count for the waiting badge, never the whole list, outside Review", async () => {
    const sent = stubApi(MEMORY_OWNER, memoryApi([PROPOSED]));
    renderAt("/");
    const nav = (await screen.findAllByRole("navigation", { name: "Main" }))[0]!;
    expect(await within(nav).findByRole("link", { name: "Review, 1 waiting" })).toBeTruthy();
    expect(sent.some((r) => r.path === COUNT)).toBe(true);
    expect(sent.some((r) => r.path === LIST)).toBe(false);
  });

  it("writes a note for chat unless another reader is chosen, and says who a scope reaches", async () => {
    const sent = stubApi(MEMORY_OWNER, memoryApi([], { "/api/v1/memories": OK("m-7") }));
    renderAt("/review?tab=notes");
    const form = await screen.findByRole("form", { name: "Add a note" });
    const picker = within(form).getByRole("combobox", { name: "For" });
    expect(picker.textContent).toBe("Chat");
    expect(form.textContent).toContain("Read by the dashboard chat only.");
    await choose("For", "Every agent");
    expect(form.textContent).toContain("also by the research synthesizer, the theme analyst and the strategies that ask a model: their calls are scored");
    await choose("For", "Chat");
    expect(picker.textContent).toBe("Chat");
    fireEvent.change(within(form).getByRole("textbox", { name: "Note" }), { target: { value: "Prefer tables." } });
    fireEvent.click(within(form).getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(posts(sent, "/api/v1/memories")).toHaveLength(1));
    expect((posts(sent, "/api/v1/memories")[0]!.body as { scope: string }).scope).toBe("chat");
  });

  it("says in the server's words that a written note is already waiting for review, and opens it", async () => {
    // 409 memory_waiting: the id prefix names the waiting proposal.
    const waiting = note({ ...PROPOSED, id: "abcd1234-0000-4000-8000-000000000000" });
    stubApi(MEMORY_OWNER, memoryApi([waiting], { "/api/v1/memories": { status: 409, detail: "memory_waiting: the same note is waiting in Review (abcd1234), proposed by an agent and not in force; accept it there instead" } }));
    renderAt("/review?tab=notes");
    const form = await screen.findByRole("form", { name: "Add a note" });
    const field = within(form).getByRole<HTMLTextAreaElement>("textbox", { name: "Note" });
    fireEvent.change(field, { target: { value: "Small cap means a company under two billion dollars." } });
    fireEvent.click(within(form).getByRole("button", { name: "Add note" }));
    expect((await within(form).findByRole("alert")).textContent).toBe("Nothing was saved: the same note is waiting in Review (abcd1234), proposed by an agent and not in force; accept it there instead.");
    // The typed text is kept, and the waiting note can be decided from here.
    expect(field.value).toBe("Small cap means a company under two billion dollars.");
    fireEvent.click(within(form).getByRole("button", { name: "Review the waiting note" }));
    expect(await screen.findByRole("dialog", { name: "Accept a proposed correction" })).toBeTruthy();
  });

  it("puts a rejected-note refusal in the server's words in the dialog, not as a moved state", async () => {
    stubApi(MEMORY_OWNER, memoryApi([PROPOSED], { "/api/v1/memories/m-2/accept": { status: 409, detail: "memory_rejected: the user rejected this same note on 2026-12-18; ask before proposing it again" } }));
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and accept" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept a proposed correction" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Yes please" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Accept note" }));
    await waitFor(() => expect([...dialog.querySelectorAll('[role="alert"]')].map((node) => node.textContent)).toContain("Nothing was saved: the user rejected this same note on 2026-12-18; ask before proposing it again."));
    expect(dialog.textContent).not.toContain("no longer what this screen showed");
  });

  it("offers a non-owner only the scopes the server gave them, and names no other reader", async () => {
    const family = { ...FAMILY, memory: true };
    const own = note({ id: "m-9", scope: "chat", scope_label: "Chat", created_by_id: "u-guest" });
    const sent = stubApi(family, memoryApi([own], { [SCOPES]: [scopes[1]], "/api/v1/memories": OK("m-10") }));
    renderAt("/review?tab=notes");
    const form = await screen.findByRole("form", { name: "Add a note" });
    const picker = within(form).getByRole("combobox", { name: "For" });
    await waitFor(() => expect(sent.some((request) => request.path === SCOPES)).toBe(true));
    expect(await optionsOf(picker)).toEqual(["Chat"]);
    expect(form.textContent).toContain("Read by the dashboard chat only.");
    expect(form.textContent).not.toMatch(/Every agent|synthesizer|theme analyst|stock ideas/i);
    fireEvent.change(within(form).getByRole("textbox", { name: "Note" }), { target: { value: "Short answers please." } });
    fireEvent.click(within(form).getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(requests(sent, "POST", "/api/v1/memories")).toHaveLength(1));
    expect(requests(sent, "POST", "/api/v1/memories")[0]!.body).toMatchObject({ scope: "chat" });
    // The edit dialog of their own note offers the same single scope.
    const row = document.querySelector<HTMLElement>('[data-memory="m-9"]')!;
    fireEvent.click(within(row).getByRole("button", { name: "Edit" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit a preference" });
    expect(await optionsOf(within(dialog).getByRole("combobox", { name: "For" }))).toEqual(["Chat"]);
  });

  it("names the button for what an accept does: a new scope keeps the assistant's words", async () => {
    stubApi(MEMORY_OWNER, memoryApi([PROPOSED]));
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and accept" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept a proposed correction" });
    await choose("For", "Chat");
    expect(within(dialog).getByRole("button", { name: "Accept with these changes" })).toBeTruthy();
    expect(dialog.textContent).toContain("Read by the dashboard chat only.");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Note" }), { target: { value: "Other words." } });
    expect(within(dialog).getByRole("button", { name: "Accept my edit" })).toBeTruthy();
  });

  it("explains why a deleted note cannot be restored, and turns the button off", async () => {
    stubApi(MEMORY_OWNER, memoryApi([{ ...DELETED, refused: "memory_refused:limits: x" }]));
    renderAt("/review?tab=notes");
    fireEvent.click(await screen.findByRole("button", { name: "Deleted (1)" }));
    const deleted = await screen.findByRole("list", { name: "Deleted notes" });
    expect(deleted.textContent).toContain("It cannot be restored as it is");
    expect(within(deleted).getByRole("button", { name: "Restore" })).toHaveProperty("disabled", true);
  });

  it("does not tell someone who cannot ask the assistant to ask it", async () => {
    const family = { ...FAMILY, memory: true };
    stubApi(family, memoryApi([]));
    renderAt("/review");
    const queue = await screen.findByRole("region", { name: "Proposed notes" });
    expect(queue.textContent).toContain("Write a note yourself under Owner notes.");
    expect(queue.textContent).not.toContain("Ask the assistant");
  });

  it("labels a note the user wrote as theirs on a chat card, not as model-written", async () => {
    const mine = note({ id: "m-2", status: "active" });
    const stream = [
      ["tool_call", { id: "t1", name: "propose_memory", tier: "propose", args: "" }],
      ["tool_result", { id: "t1", name: "propose_memory", ok: true, summary: "proposed for the owner's review", refs: [ref(1, "memory", "m-2", "preference note for Chat")], ms: 9 }],
      ["proposal", { proposal_id: "m-2", action: "preference", summary: "Remember a preference for Chat", status: "active", kind: "memory" }],
      ["done", DONE],
    ] as const;
    stubApi({ ...CHAT_OWNER, memory: true }, chatApi({ [MESSAGES]: () => sseResponse(stream), [LIST]: list([mine]), [COUNT]: count([mine]), [SCOPES]: scopes }));
    renderAt("/");
    const dock = await openDock();
    await say(dock, "Remember INR.");
    const card = await waitFor(() => {
      const node = dock.querySelector<HTMLElement>('[data-memory="m-2"]');
      expect(node).not.toBeNull();
      return node!;
    });
    expect(card.textContent).toContain("What is remembered (written by you)");
    expect(card.textContent).not.toContain("model-written");
  });
});

describe("calls made with owner notes (M1)", () => {
  const board = { by: "agent", as_of: "2026-12-20T06:00:00Z", since: null, market: null, reference_brier: 0.25, reference_note: "", rows: [scoreRow({ scored: 40, steered_n: 5 })], delayed_until: null, notes: [], steered: "all" };
  const ledger = { items: [ledgerRow({ id: "p-9", steered: true, memory_ids: ["m-1aaaaaaa-bbbb"] }), ledgerRow({ id: "p-8" })], next_cursor: null, delayed_until: null };

  it("filters the scoreboard and the ledger, counts steered calls and marks steered rows", async () => {
    const sent = stubApi(MEMORY_OWNER, { "/api/v1/scoreboard*": board, "/api/v1/predictions*": ledger, "/api/v1/calls/facets": { agents: [], strategies: [], markets: [], statuses: [], directions: [] }, [COUNT]: count([]) });
    const { router } = renderAt("/calls");
    const table = await screen.findByRole("table", { name: "Scoreboard" });
    expect(within(table).getByText(/\(5 with notes\)/)).toBeTruthy();
    const calls = await screen.findByRole("table", { name: "Calls" });
    const marked = calls.querySelectorAll("[data-steered]");
    expect(marked).toHaveLength(1);
    expect(marked[0]!.querySelector("[title]")!.getAttribute("title")).toContain("m-1aaaaa");
    fireEvent.click(screen.getAllByRole("button", { name: /^Filters/ })[0]!);
    fireEvent.click(await screen.findByRole("button", { name: "With owner notes" }));
    await waitFor(() => expect(router.state.location.search).toMatchObject({ steered: "only" }));
    await waitFor(() => expect(sent.some((r) => r.path.startsWith("/api/v1/scoreboard") && r.path.includes("steered=only"))).toBe(true));
    await waitFor(() => expect(sent.some((r) => r.path.startsWith("/api/v1/predictions") && r.path.includes("steered=only"))).toBe(true));
  });

  it("offers no owner-notes filter to someone whose plan has no memory", async () => {
    stubApi({ ...FAMILY, sections: ["calls"] }, { "/api/v1/scoreboard*": board, "/api/v1/predictions*": ledger, "/api/v1/calls/facets": { agents: [], strategies: [], markets: [], statuses: [], directions: [] } });
    renderAt("/calls");
    await screen.findByRole("table", { name: "Scoreboard" });
    for (const button of screen.getAllByRole("button", { name: /^Filters/ })) fireEvent.click(button);
    expect(screen.getAllByRole("button", { name: /^Filters/, expanded: true }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "With owner notes" })).toBeNull();
  });
});
