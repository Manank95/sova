import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { keysForTopics } from "../api/activity";
import { keys } from "../api/queries";
import type { AuditChain, EventDetail } from "../api/types";
import { CHAT_OWNER, chatApi, posts, proposal, proposals } from "./chatFixtures";
import { FAMILY, OWNER, renderAt, stubApi } from "./harness";
import { eventRow } from "./intelFixtures";

// The owner's inbox against canned proposals, and the "Queue research" control of an event.

const LIST = "/api/v1/proposals?limit=200";
const OPEN = proposal();
const STALE = proposal({ id: "pr-2", action: "flatten", summary: "Flatten long_term (close every position, cancel queued buys)", request: { method: "POST", path: "/api/v1/strategies/long_term/flatten", body: {} }, stale: true, stale_detail: "the state it was drafted against has changed (held: ['SPY'] -> [])", chat_session_id: null, created_by_kind: "mcp" });
const ACCEPTED = proposal({ id: "pr-3", action: "set_target", summary: "Set the allocation target of call_follower to 25.0%", status: "accepted", request: { method: "PUT", path: "/api/v1/portfolio/allocations/call_follower", body: { target_pct: 25 } }, expected: { status: "paper", target_pct: 30, min_pct: 0, max_pct: 60 }, stale: null, decided_at: "2026-12-20T10:00:00Z", decision_reason: "Makes sense after the review", audit_id: 91 });
const RESULT = { ok: true, audit_id: 80, detail: "proposal accepted: paused", before: null, after: { buys_cancelled: 0 }, replayed: false };

describe("the review inbox", () => {
  it("lists what waits, open first, with the count in the navigation and the top bar", async () => {
    stubApi(OWNER, { [LIST]: proposals([OPEN, STALE, ACCEPTED]) });
    renderAt("/review");
    const queue = await screen.findByRole("region", { name: "Action proposals" });
    expect(await screen.findByRole("tab", { name: /^Waiting\s*2$/ })).toBeTruthy();
    // One decision at a time: the first is open, the next is a line that opens.
    expect([...queue.querySelectorAll("[data-proposal]")].map((card) => card.getAttribute("data-proposal"))).toEqual(["pr-1"]);
    fireEvent.click(within(queue).getByRole("button", { name: /^Flatten/ }));
    const cards = [...queue.querySelectorAll("[data-proposal]")];
    expect(cards.map((card) => card.getAttribute("data-proposal"))).toEqual(["pr-1", "pr-2"]);
    // Each says what accepting would do, why it was drafted, what it rests on, and where from.
    expect(cards[0]!.textContent).toContain("Three stop-outs in a row on the same theme.");
    expect(cards[0]!.textContent).toContain("The engine skips call_follower on its next runs");
    expect(within(cards[0] as HTMLElement).getByRole("link", { name: "a chat" }).getAttribute("href")).toBe("/chat?session=s-1");
    expect(cards[1]!.textContent).toContain("by mcp");
    expect(cards[1]!.textContent).toContain("Stale: accepting it is refused because the state it was drafted against has changed");
    expect(within(cards[1] as HTMLElement).getByRole("button", { name: "Review and confirm" })).toHaveProperty("disabled", true);

    for (const nav of screen.getAllByRole("navigation", { name: "Main" }).slice(0, 2)) expect(await within(nav).findByRole("link", { name: "Review, 2 waiting" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "2 proposals wait in Review" }).getAttribute("href")).toBe("/review");
  });

  it("accepts through the confirm dialog of the action, with the owner's reason and an idempotency key", async () => {
    const sent = stubApi(OWNER, { [LIST]: proposals([OPEN]), "/api/v1/proposals/pr-1/accept": RESULT });
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and confirm" }));
    const dialog = await screen.findByRole("dialog", { name: /Pause call_follower/ });
    expect(dialog.textContent).toContain("Accepting runs the action as you, with the reason you give below");
    expect(posts(sent, "/api/v1/proposals/pr-1/accept")).toHaveLength(0);
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Agreed" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Pause strategy" }));
    await waitFor(() => expect(posts(sent, "/api/v1/proposals/pr-1/accept")).toHaveLength(1));
    const request = posts(sent, "/api/v1/proposals/pr-1/accept")[0]!;
    expect(request.body).toEqual({ reason: "Agreed" });
    expect(request.headers["Idempotency-Key"]).toBeTruthy();
    expect(await screen.findByText(/Paused call_follower: 0 queued buys cancelled\. Audit entry 80\./)).toBeTruthy();
  });

  it("keeps the dialog open with the server's words when accepting is refused as stale", async () => {
    const sent = stubApi(OWNER, { [LIST]: proposals([OPEN]), "/api/v1/proposals/pr-1/accept": { status: 409, detail: "stale proposal: the state it was drafted against has changed (status: 'paper' -> 'paused'). Reject it and ask again" } });
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and confirm" }));
    const dialog = await screen.findByRole("dialog", { name: /Pause call_follower/ });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Agreed" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Pause strategy" }));
    expect((await within(dialog).findByRole("alert")).textContent).toBe("This proposal no longer matches the current state and cannot be accepted (the state it was drafted against has changed (status: 'paper' -> 'paused')). Reject it and ask again.");
    expect(posts(sent, "/api/v1/proposals/pr-1/accept")).toHaveLength(1);
  });

  it("keeps the dialog open, with the typed reason, when the proposal is decided elsewhere", async () => {
    // Accepted in another tab: the card leaves Waiting, the dialog stays to say so.
    let decided = false;
    const sent = stubApi(OWNER, { [LIST]: () => proposals([decided ? { ...OPEN, status: "accepted" as const, decided_at: "2026-12-20T10:00:00Z", audit_id: 5 } : OPEN]) });
    const { queryClient } = renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and confirm" }));
    const dialog = await screen.findByRole("dialog", { name: /Pause call_follower/ });
    const reason = within(dialog).getByRole<HTMLTextAreaElement>("textbox", { name: "Reason" });
    fireEvent.change(reason, { target: { value: "A reason typed at length" } });
    decided = true;
    await queryClient.invalidateQueries({ queryKey: keys.proposals });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("This proposal is now accepted.");
    expect(screen.getByRole("dialog", { name: /Pause call_follower/ })).toBe(dialog);
    expect(reason.value).toBe("A reason typed at length");
    expect(within(dialog).getByRole("button", { name: "Pause strategy" })).toHaveProperty("disabled", true);
    // The card itself has left the waiting queue.
    expect(document.querySelector('section[aria-label="Action proposals"] [data-proposal="pr-1"]')).toBeNull();
    expect(posts(sent, "/api/v1/proposals/pr-1/accept")).toHaveLength(0);
  });

  it("says the proposal is no longer listed when it is gone from every list while the dialog is open", async () => {
    let gone = false;
    stubApi(OWNER, { [LIST]: () => proposals(gone ? [] : [OPEN]) });
    const { queryClient } = renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and confirm" }));
    const dialog = await screen.findByRole("dialog", { name: /Pause call_follower/ });
    gone = true;
    await queryClient.invalidateQueries({ queryKey: keys.proposals });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("This proposal is no longer listed.");
    expect(within(dialog).getByRole("button", { name: "Pause strategy" })).toHaveProperty("disabled", true);
  });

  it("asks for the waiting proposals on their own, so an old open one is listed even when the newest 200 do not hold it", async () => {
    const old = proposal({ id: "pr-old", summary: "Resume momentum_us", action: "resume", request: { method: "POST", path: "/api/v1/strategies/momentum_us/resume", body: {} }, expected: { status: "paused" }, created_at: "2026-12-08T09:00:00Z" });
    const sent = stubApi(OWNER, { [LIST]: proposals([ACCEPTED]), "/api/v1/proposals?status=proposed&limit=200": proposals([old]) });
    renderAt("/review");
    const queue = await screen.findByRole("region", { name: "Action proposals" });
    await waitFor(() => expect(queue.querySelector('[data-proposal="pr-old"]')).not.toBeNull());
    expect(queue.querySelector('[data-proposal="pr-old"]')!.textContent).toContain("Resume momentum_us");
    expect(sent.filter((request) => request.path === "/api/v1/proposals?status=proposed&limit=200")).toHaveLength(1);
  });

  it("blocks the submit when the proposal goes stale while the dialog is open", async () => {
    let decided = false;
    const sent = stubApi(OWNER, { [LIST]: () => proposals([decided ? { ...OPEN, stale: true, stale_detail: "status: 'paper' -> 'paused'" } : OPEN]) });
    const { queryClient } = renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Review and confirm" }));
    const dialog = await screen.findByRole("dialog", { name: /Pause call_follower/ });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Agreed" } });
    decided = true;
    await queryClient.invalidateQueries({ queryKey: keys.proposals });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("The state it was drafted against has moved: status: 'paper' -> 'paused'.");
    expect(within(dialog).getByRole("button", { name: "Pause strategy" })).toHaveProperty("disabled", true);
    expect(posts(sent, "/api/v1/proposals/pr-1/accept")).toHaveLength(0);
  });

  it("rejects with a reason", async () => {
    const sent = stubApi(OWNER, { [LIST]: proposals([OPEN]), "/api/v1/proposals/pr-1/reject": { ok: true, audit_id: 81, detail: "proposal rejected; nothing was changed", replayed: false } });
    renderAt("/review");
    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog", { name: "Reject this proposal" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Too early" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reject proposal" }));
    await waitFor(() => expect(posts(sent, "/api/v1/proposals/pr-1/reject")).toHaveLength(1));
    expect(posts(sent, "/api/v1/proposals/pr-1/reject")[0]!.body).toEqual({ reason: "Too early" });
    expect(posts(sent, "/api/v1/proposals/pr-1/reject")[0]!.headers["Idempotency-Key"]).toBeTruthy();
    expect(await screen.findByText("Proposal rejected; nothing was changed. Audit entry 81.")).toBeTruthy();
  });

  it("keeps decided proposals in History with the owner's reason and the audit entry", async () => {
    stubApi(OWNER, { [LIST]: proposals([OPEN, ACCEPTED]) });
    const { router } = renderAt("/review");
    fireEvent.mouseDown(await screen.findByRole("tab", { name: "History" }));
    await waitFor(() => expect(router.state.location.search).toMatchObject({ tab: "history" }));
    const card = await waitFor(() => {
      const node = document.querySelector<HTMLElement>('[data-proposal="pr-3"]');
      expect(node).not.toBeNull();
      return node!;
    });
    expect(card.textContent).toContain("Accepted");
    expect(card.textContent).toContain("Audit entry 91 is the action it became");
    expect(card.textContent).toContain("Your reason: Makes sense after the review");
    expect(within(card).queryByRole("button", { name: "Review and confirm" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("says so honestly when nothing waits", async () => {
    stubApi(OWNER, { [LIST]: proposals([]) });
    renderAt("/review");
    expect(await screen.findByText("Nothing is waiting for you")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Nothing needs attention" })).toBeTruthy();
  });

  it("is refetched by the `review` activity topic, which proposal.* items carry", () => {
    const touched = keysForTopics(["review"]).map((key) => JSON.stringify(key));
    expect(touched).toContain(JSON.stringify(keys.review));
    expect(keys.proposals.slice(0, keys.review.length)).toEqual([...keys.review]);
  });
});

describe("queueing research from an event", () => {
  const detail: EventDetail = { ...eventRow(), duplicate_of: null, documents: [], claims: [], entities: [], predictions: [], themes: [], edges: 0, notes: [] };
  const chain: AuditChain = {
    start: { kind: "event", id: "e1" },
    documents: [],
    claims: [],
    events: [{ id: "e1", title: "Fed holds rates, signals two cuts", event_type: "macro.rates", occurred_at: null, importance: 0.72, needs_human_review: false }],
    withheld: [],
  };
  const answers = { "/api/v1/audit-chain/event/e1": chain, "/api/v1/events/e1": detail, "/api/v1/events/ticker": { floor: 0.5, items: [], delayed_until: null }, "/api/v1/events*": { items: [], next_cursor: null, delayed_until: null } };

  it("asks for a reason, says what it costs and what may skip it, then shows the run's state", async () => {
    const sent = stubApi(CHAT_OWNER, chatApi({
      ...answers,
      "/api/v1/research/runs": { ok: true, audit_id: 55, detail: "r-9", replayed: false },
      "/api/v1/research/runs/r-9": { id: "r-9", kind: "swarm", state: "skipped", detail: "same storyline as an event researched 3 hours ago", event_id: "e1", event_title: "Fed holds rates, signals two cuts", needs_human_review: false, queued_at: "2026-12-20T09:10:00Z", predictions: [] },
    }));
    renderAt("/news?chain=event:e1");
    const drawer = await screen.findByRole("dialog", { name: "Why this event exists" });
    fireEvent.click(await within(drawer).findByRole("button", { name: "Queue research" }));
    const dialog = await screen.findByRole("dialog", { name: "Queue research on this event" });
    expect(dialog.textContent).toContain("paid from today's model budget");
    expect(dialog.textContent).toContain("an event that repeats a storyline researched recently");
    expect(posts(sent, "/api/v1/research/runs")).toHaveLength(0);
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Want a second read" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Queue research" }));
    await waitFor(() => expect(posts(sent, "/api/v1/research/runs")).toHaveLength(1));
    const request = posts(sent, "/api/v1/research/runs")[0]!;
    expect(request.body).toEqual({ kind: "swarm", event_id: "e1", reason: "Want a second read" });
    expect(request.headers["Idempotency-Key"]).toBeTruthy();
    // The worker's skip is reported with its reason, not hidden.
    expect(await within(drawer).findByText("Skipped by the worker, no research ran: same storyline as an event researched 3 hours ago.")).toBeTruthy();
  });

  it("says in words when the day's owner research launches are used up", async () => {
    stubApi(CHAT_OWNER, chatApi({ ...answers, "/api/v1/research/runs": { status: 429, detail: "research_daily_cap: 3 of 3 owner-requested research launches used today (UTC); the next one is possible after midnight UTC" } }));
    renderAt("/news?chain=event:e1");
    const drawer = await screen.findByRole("dialog", { name: "Why this event exists" });
    fireEvent.click(await within(drawer).findByRole("button", { name: "Queue research" }));
    const dialog = await screen.findByRole("dialog", { name: "Queue research on this event" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Again" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Queue research" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("Nothing was queued: today's owner-requested research launches are used up. More are possible after 00:00 UTC.");
  });

  it("is not offered to a family member, or while previewing", async () => {
    stubApi({ ...FAMILY, sections: ["news"] }, answers);
    renderAt("/news?chain=event:e1");
    const drawer = await screen.findByRole("dialog", { name: "Why this event exists" });
    await within(drawer).findByText("A policy decision with a changed path.");
    expect(within(drawer).queryByRole("button", { name: "Queue research" })).toBeNull();
    expect(within(drawer).queryByRole("button", { name: "Ask about this" })).toBeNull();
  });

  it("is not offered while the owner previews someone", async () => {
    stubApi({ ...CHAT_OWNER, viewing_as: FAMILY.user }, answers);
    renderAt("/news?chain=event:e1");
    const drawer = await screen.findByRole("dialog", { name: "Why this event exists" });
    await within(drawer).findByText("A policy decision with a changed path.");
    expect(within(drawer).queryByRole("button", { name: "Queue research" })).toBeNull();
  });
});
