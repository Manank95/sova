import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { AuditChain, CalibrationOut, CallFacets, LedgerPage, PredictionDetail, ScoreboardOut } from "../api/types";
import { choose, FAMILY, OWNER, renderAt, stubApi, usd } from "./harness";
import { ledgerRow, scoreRow } from "./intelFixtures";

// Calls (M2): what a scoreboard row says, how the ledger asks, and what the drawer adds.

const BOARD: ScoreboardOut = {
  by: "agent",
  as_of: "2026-12-20T06:00:00Z",
  since: null,
  market: null,
  reference_brier: 0.25,
  reference_note: "Always answering 0.5 scores 0.25.",
  steered: "all",
  rows: [
    scoreRow({
      baselines: [
        { key: "index_calls.null_gap", label: "Null: the last move", scored: 36, hit_rate: 0.5, brier: 0.265, mean_confidence: 0.55, comparison: "paired", paired: { n: 36, mean_diff: -0.012, share_negative: 0.55, ci90: [-0.031, 0.008], paired_on: "instrument and horizon end" } },
        { key: "index_calls.null_up", label: "Null: always up", scored: 36, hit_rate: 0.55, brier: 0.255, mean_confidence: 0.54, comparison: "unpaired", paired: null },
      ],
      followed: null,
    }),
    scoreRow({
      key: "agent.stock_ideas",
      scored: 20,
      brier: 0.18,
      evidence: { ledger: null, scored: 20, needed: null, unit: "scored calls", since: null, ready: null, text: "20 scored; no threshold set" },
      followed: { calls: 12, followed: 8, open: 0, closed: 8, wins: 3, invested: usd("5000.00"), net: usd("-25.00"), net_ref: usd("-20.00"), return_pct: -0.5, return_pct_ref: -0.4 },
    }),
  ],
  delayed_until: null,
  notes: [],
};

const FACETS: CallFacets = {
  markets: [{ key: "US", label: "US", n: 104 }, { key: "NSE", label: "NSE", n: 34 }],
  agents: [{ key: "index_calls", label: "Index calls agent", n: 44 }],
  strategies: [{ key: "index_calls", label: "index_calls", n: 44 }],
  statuses: [{ key: "open", label: "open", n: 77 }, { key: "scored", label: "scored", n: 114 }],
  directions: [{ key: "up", label: "up", n: 80 }, { key: "down", label: "down", n: 36 }],
  delayed_until: null,
};

const PAGE_ONE: LedgerPage = { items: [ledgerRow({ id: "p1" }), ledgerRow({ id: "p2", symbol: "SOXX", status: "open", hit: null, brier: null, horizon_end: "2099-01-01T00:00:00Z" })], next_cursor: "c2", delayed_until: null };
const PAGE_TWO: LedgerPage = { items: [ledgerRow({ id: "p3", symbol: "QQQ" })], next_cursor: null, delayed_until: null };
const ledgerAnswer = (request: { path: string }) => (request.path.includes("cursor=c2") ? PAGE_TWO : PAGE_ONE);
const asked = (sent: { path: string }[], prefix: string) => sent.map((request) => request.path).filter((path) => path.startsWith(prefix));

describe("the scoreboard", () => {
  it("shows a row against a coin flip and its simple rules in plain words, names no winner the interval does not name, and says why there is no followed P&L", async () => {
    stubApi(OWNER, { "/api/v1/scoreboard*": BOARD, "/api/v1/predictions*": ledgerAnswer, "/api/v1/themes*": { status: "all", as_of: BOARD.as_of, items: [] } });
    renderAt("/calls");
    const table = await screen.findByRole("table", { name: "Scoreboard" });
    const row = table.querySelector('[data-row="index_calls"]') as HTMLElement;
    expect(within(row).getByText("24 of 40")).toBeTruthy();

    // Skill against a coin flip in the first view; the exact figures belong to the picture's words.
    const skill = within(row).getByRole("img");
    expect(row.textContent).toContain("about the same as guessing");
    expect(row.textContent).not.toMatch(/brier/i);
    for (const figure of ["0.240", "0.265", "0.255"]) expect(skill.getAttribute("aria-label")).toContain(figure);
    expect(skill.querySelectorAll('[data-role="baseline"]')).toHaveLength(2);

    // Paired, but the interval spans zero: no winner is named. The
    // rule scored on other calls gets no difference of two unrelated means.
    expect(row.textContent).toContain("too close to call");
    expect(row.textContent).toContain("1 of 2: The last move");
    expect(row.textContent).not.toMatch(/clearly/);
    expect(within(row).getByText("not followed")).toBeTruthy();

    const followed = table.querySelector('[data-row="agent.stock_ideas"]') as HTMLElement;
    expect(followed.textContent).toContain("▼ \u2212$25.00");
    expect(followed.textContent).toContain("8 of 12 followed, 3 of 8 won");
    expect(within(followed).getByText("no rule set")).toBeTruthy();
  });

  it("hides the followed P&L amount from a hide-amounts viewer and keeps the counts", async () => {
    const hidden: ScoreboardOut = { ...BOARD, rows: [scoreRow({ key: "agent.stock_ideas", followed: { calls: 12, followed: 8, open: 0, closed: 8, wins: 3, invested: usd(null), net: usd(null), net_ref: usd(null), return_pct: -0.5, return_pct_ref: -0.4 } })] };
    stubApi(FAMILY, { "/api/v1/scoreboard*": hidden, "/api/v1/predictions*": PAGE_TWO, "/api/v1/themes*": { status: "all", as_of: BOARD.as_of, items: [] } });
    renderAt("/calls");
    const row = (await screen.findByRole("table", { name: "Scoreboard" })).querySelector('[data-row="agent.stock_ideas"]') as HTMLElement;
    expect(within(row).getByText("amount hidden")).toBeTruthy();
    expect(row.textContent).not.toContain("$");
    expect(row.textContent).toContain("8 of 12 followed");
  });

  it("opens a row from the address onto its reliability diagram and its own calls", async () => {
    const calibration: CalibrationOut = { by: "agent", key: "index_calls", since: null, market: null, scored: 40, hit_rate: 0.6, brier: 0.24, mean_confidence: 0.58, bins: [{ bucket: "0.4-0.6", n: 25, predicted: 0.56, observed: 0.6 }], reference_brier: 0.25, delayed_until: null, steered: "all" };
    const sent = stubApi(OWNER, { "/api/v1/scoreboard*": BOARD, "/api/v1/calibration*": calibration, "/api/v1/predictions*": PAGE_TWO, "/api/v1/themes*": { status: "all", as_of: BOARD.as_of, items: [] } });
    renderAt("/calls?row=index_calls");
    expect(await screen.findByRole("img", { name: /Reliability of index_calls/ })).toBeTruthy();
    expect(asked(sent, "/api/v1/calibration")).toEqual(["/api/v1/calibration?agent=index_calls"]);
    expect(await screen.findByText("0.240")).toBeTruthy();
    const rules = screen.getByRole("region", { name: "Against simple rules" });
    expect(rules.textContent).toContain("difference \u22120.012 (90% interval \u22120.031 to +0.008) over 36 shared calls");
    expect(rules.textContent).not.toMatch(/better|worse/);
    expect(rules.textContent).toContain("Brier 0.255unpaired");
    expect(screen.getByText("12 of 40 scored sessions needed")).toBeTruthy();
    await screen.findByRole("table", { name: "Calls of index_calls" });
    expect(asked(sent, "/api/v1/predictions")).toContain("/api/v1/predictions?agent=index_calls&limit=10");
    expect(screen.getByRole("button", { name: "Hide the details and calls of index_calls" }).getAttribute("aria-expanded")).toBe("true");
  });
});

describe("a comparison on too few pairs, and a plan delay", () => {
  it("says there are too few paired calls with the count and no interval, and that followed P&L is withheld", async () => {
    const board: ScoreboardOut = {
      ...BOARD,
      delayed_until: "2026-12-19T06:00:00Z",
      notes: ["paper P&L of followed calls is not shown under this plan's delay"],
      rows: [scoreRow({ baselines: [{ key: "index_calls.null_up", label: "Null: always up", scored: 7, hit_rate: 0.5, brier: 0.255, mean_confidence: 0.54, comparison: "too_few", paired: { n: 7, mean_diff: -0.02, share_negative: 0.57, ci90: null, paired_on: "instrument and horizon end" } }], followed: null })],
    };
    stubApi({ ...FAMILY, capabilities: { intelligence: { enabled: true, limits: { delay_hours: 24 } } } }, { "/api/v1/scoreboard*": board, "/api/v1/predictions*": PAGE_TWO, "/api/v1/themes*": { status: "all", as_of: BOARD.as_of, items: [] } });
    renderAt("/calls");
    const row = (await screen.findByRole("table", { name: "Scoreboard" })).querySelector('[data-row="index_calls"]') as HTMLElement;
    expect(row.textContent).toContain("only 7 shared calls so far");
    expect(row.textContent).not.toMatch(/interval|ahead|behind/);
    expect(row.textContent).not.toContain("0.020");
    expect(within(row).getByText("withheld under your plan's delay, if it is followed")).toBeTruthy();
    expect(screen.getByText("paper P&L of followed calls is not shown under this plan's delay")).toBeTruthy();
    expect(screen.getAllByRole("note")[0]!.textContent).toContain("Your plan shows this as it stood on");
  });
});

describe("the ledger", () => {
  it("turns its filters into request parameters, pages with the cursor, and counts an open call down", async () => {
    const sent = stubApi(OWNER, { "/api/v1/calls/facets": FACETS, "/api/v1/scoreboard*": BOARD, "/api/v1/predictions*": ledgerAnswer, "/api/v1/themes*": { status: "all", as_of: BOARD.as_of, items: [] } });
    const { router } = renderAt("/calls?status=open&agent=index_calls&theme=t9");
    const table = await screen.findByRole("table", { name: "Calls" });
    expect(asked(sent, "/api/v1/predictions")).toEqual(["/api/v1/predictions?status=open&agent=index_calls&theme=t9"]);
    // An open call counts down; a scored one says what happened.
    expect(within(table).getByText(/^in \d+d \d+h$/)).toBeTruthy();
    expect(table.textContent).toContain("Came true");

    // The filters are lists of what the ledger holds, each value with its count.
    // The market is chosen once, above, for the scoreboard and the ledger together.
    await choose("Market", "NSE (34)");
    await waitFor(() => expect(asked(sent, "/api/v1/predictions")).toContain("/api/v1/predictions?status=open&agent=index_calls&market=NSE&theme=t9"));
    expect(asked(sent, "/api/v1/scoreboard").some((path) => path.includes("market=NSE"))).toBe(true);
    await choose("Market", "All markets");
    // The agent and the theme are set but not in view: the button counts them.
    fireEvent.click(screen.getByRole("button", { name: "Filters, 2 set" }));
    expect(screen.getByLabelText("Made by", { selector: "button" }).textContent).toContain("Index calls agent (44)");
    expect(sent.filter((request) => request.path === "/api/v1/calls/facets")).toHaveLength(1);
    await choose("Direction", "down (36)");
    await waitFor(() => expect(asked(sent, "/api/v1/predictions")).toContain("/api/v1/predictions?status=open&agent=index_calls&direction=down&theme=t9"));
    expect(router.state.location.search).toMatchObject({ status: "open", agent: "index_calls", direction: "down", theme: "t9" });

    fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
    await waitFor(() => expect(asked(sent, "/api/v1/predictions")).toContain("/api/v1/predictions?status=open&agent=index_calls&direction=down&theme=t9&cursor=c2"));
    expect(await screen.findByText("3 calls shown, that is all of them")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(asked(sent, "/api/v1/predictions")).toContain("/api/v1/predictions"));
  });
});

describe("a call in the audit drawer", () => {
  const CHAIN: AuditChain = {
    start: { kind: "prediction", id: "p1" },
    events: [{ id: "e9", title: "Brief <b>for</b> the session", event_type: "brief", occurred_at: null, importance: 0.4, needs_human_review: true }],
    predictions: [ledgerRow({ id: "p1" })],
    themes: [{ id: "t1", title: "Rates path", status: "active", stage: "peaking", via: ["prediction"] }],
  };
  const DETAIL: PredictionDetail = {
    ...ledgerRow({ id: "p1" }),
    horizon_start: "2026-12-18T13:30:00Z",
    rationale: "Overnight futures are flat <script>window.pwned=1</script>",
    falsifier: "IWM opens below the prior close",
    base_rate_note: "",
    evidence: [{ id: "e9", title: "Overnight brief", occurred_at: null, discovered_at: null, importance: null, needs_human_review: true }],
    outcome: { p_start: 264.9, p_end: 266.77, return_pct: 0.7059, magnitude_in_band: true, scored_with: "1d bars" },
    withheld: [],
  };

  it("adds the rationale, the falsifier and the cited events at the call's step, shows the themes hop and marks a flagged event", async () => {
    stubApi(OWNER, { "/api/v1/audit-chain/prediction/p1": CHAIN, "/api/v1/predictions/p1": DETAIL, "/api/v1/scoreboard*": BOARD, "/api/v1/predictions*": PAGE_TWO, "/api/v1/themes*": { status: "all", as_of: BOARD.as_of, items: [] } });
    renderAt("/calls?chain=prediction:p1");
    const drawer = await screen.findByRole("dialog", { name: "Why this call exists" });
    await within(drawer).findByText("Rationale");
    expect([...drawer.querySelectorAll("[data-hop]")].map((step) => step.getAttribute("data-hop"))).toEqual(["events", "themes", "predictions"]);

    const step = drawer.querySelector('[data-hop="predictions"]') as HTMLElement;
    expect(within(step).getByText("Overnight futures are flat <script>window.pwned=1</script>")).toBeTruthy();
    expect(within(step).getByText("IWM opens below the prior close")).toBeTruthy();
    // A cited event that triage flagged carries the marker beside its headline.
    expect(within(within(step).getByRole("button", { name: "Overnight brief" }).closest("li")!).getByText("flagged: possible injected instruction")).toBeTruthy();
    expect(step.textContent).toContain("inside the stated band, scored with 1d bars");
    expect(drawer.querySelector("script, b")).toBeNull();
    expect((window as unknown as { pwned?: number }).pwned).toBeUndefined();

    const themes = drawer.querySelector('[data-hop="themes"]') as HTMLElement;
    expect(within(themes).getByRole("link", { name: "Rates path" }).getAttribute("href")).toBe("/themes/t1");
    expect(themes.textContent).toContain("reached through the call");
    const events = drawer.querySelector('[data-hop="events"]') as HTMLElement;
    expect(within(events).getByText("flagged: possible injected instruction")).toBeTruthy();
    expect(within(events).getByText("Brief <b>for</b> the session")).toBeTruthy();
  });

  it("shows the chain to a viewer with calls only, with the trade hops marked as not part of their access", async () => {
    const partial: AuditChain = { start: { kind: "prediction", id: "p1" }, predictions: [ledgerRow({ id: "p1" })], withheld: ["signals, decisions, orders, fills and lots (section 'positions')", "events, claims and documents (section 'news')"] };
    const sent = stubApi({ ...FAMILY, sections: ["calls"] }, { "/api/v1/audit-chain/prediction/p1": partial, "/api/v1/predictions/p1": DETAIL, "/api/v1/scoreboard*": BOARD, "/api/v1/predictions*": PAGE_TWO });
    renderAt("/calls?chain=prediction:p1");
    const drawer = await screen.findByRole("dialog", { name: "Why this call exists" });
    expect(await within(drawer).findByText("IWM opens below the prior close")).toBeTruthy();
    expect(asked(sent, "/api/v1/audit-chain")).toEqual(["/api/v1/audit-chain/prediction/p1"]);
    const hops = [...drawer.querySelectorAll<HTMLElement>("[data-hop]")];
    expect(hops.map((step) => step.getAttribute("data-hop"))).toEqual(["documents", "claims", "events", "predictions", "signals", "decisions", "orders", "fills", "lots"]);
    for (const step of hops.filter((hop) => hop.getAttribute("data-hop") !== "predictions")) expect(step.textContent).toContain("Not part of your access.");
    expect(drawer.textContent).not.toContain("needs the positions section");
  });
});
