import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { setViewAs } from "../api/client";
import type { AllocationsOut, AuditChain, DecisionPage, PortfolioSummary, PositionRow, PositionsOut, RiskLimitsOut, SearchOut, StrategyAllocation, StrategyDetail, TreemapNode } from "../api/types";
import { choose, FAMILY, guest, inr, OWNER, renderAt, stubApi, usd } from "./harness";

// The fund screens of M1 in jsdom: who sees the controls, what the guarded dialog sends, how an
// India row reads, what a decision and an audit chain show, and how the search bar asks.

const ALLOCATION: StrategyAllocation = {
  target_pct: 5,
  min_pct: 0,
  max_pct: 10,
  tilt_pts: 0.4,
  effective_pct: 5.4,
  deployable_pct: 5.4,
  used_pct: 4.39,
  used_of_bucket_pct: 81,
  loss_limit_pct: null,
  profit_limit_pct: null,
  bucket: usd("5334.00"),
  used: usd("4338.46"),
  virtual: false,
  locked: false,
  rationale: "hit rate 0.60 over 12 closed",
};

const DETAIL: StrategyDetail = {
  key: "momentum_india",
  name: "India momentum, weekly",
  family: "momentum",
  markets: ["NSE"],
  status: "paper",
  is_custom: false,
  allocation: ALLOCATION,
  pnl: { realized: usd("12.00"), unrealized: usd("23.00"), fees: usd("0.80"), total: usd("34.20"), return_on_bucket_pct: 0.68 },
  day_pnl: usd("1.10"),
  positions_open: 6,
  pending_orders: 0,
  last_decision: null,
  next_run: null,
  evidence: { scored_calls: 12, open_calls: 3, hit_rate: 0.5, brier: 0.24, paper_trades: 40, closed_lots: 9, first_trade_at: "2026-11-23T03:45:00Z", backtests: 2 },
  controls: { can_pause: true, can_resume: false, can_flatten: true, pending_buys: 4, pending_sells: 3, paused_from: null, resume_blocked: null },
  flags: [],
  spec_available: false,
};

const TECHM: PositionRow = {
  id: "p-techm",
  symbol: "TECHM.NS",
  name: "Tech Mahindra",
  exchange: "NSE",
  market: "NSE",
  exchange_tz: "Asia/Kolkata",
  asset_class: "equity",
  currency: "INR",
  strategy: "momentum_india",
  quantity: "62",
  avg_cost: inr("900.60"),
  mark: inr("934.10"),
  mark_at: "2026-12-18T10:00:00Z",
  mark_source: "bar",
  value: inr("57914.20"),
  value_base: usd("643.00"),
  unrealized: inr("2077.00"),
  unrealized_base: usd("23.06"),
  return_pct: 3.72,
  weight_pct: 0.64,
  fx_rate: "0.011103",
  fx_note: "USDINR=X at the last bar",
  opened_at: "2026-11-25T03:45:00Z",
  calls: 0,
  call_ends_at: null,
  last_call_ends_at: null,
  fees: inr("71.00"),
};

function positions(row: PositionRow): PositionsOut {
  return {
    as_of: "2026-12-20T03:00:00Z",
    base_currency: "USD",
    group: "market",
    groups: [{ key: "NSE", label: "India (NSE)", count: 1, value_base: row.value_base, unrealized_base: row.unrealized_base, weight_pct: 0.64, currency: "INR", value: row.value, unrealized: row.unrealized, rows: [row] }],
    count: 1,
    value_base: row.value_base,
    unrealized_base: row.unrealized_base,
    equity: usd(row.value_base.amount === null ? null : "98775.22"),
    notes: [],
  };
}

const ALLOCATIONS: AllocationsOut = {
  as_of: "2026-12-20T03:00:00Z",
  base_currency: "USD",
  equity: usd("98775.22"),
  reserve: usd("20000.00"),
  reserve_pct: 20.25,
  budget_pct: 79.75,
  targets_sum_pct: 5,
  bounds_limits: { step: 0.001, min_pct: { min: 0, max: 100 }, max_pct: { min: 0, max: 100 }, loss_limit_pct: { min: 0.001, max: 100 }, profit_limit_pct: { min: 0.001, max: 999 } },
  rows: [{ strategy: "momentum_india", name: "India momentum, weekly", status: "paper", allocation: ALLOCATION, set_by: "owner", set_at: "2026-11-22T00:00:00Z" }],
  notes: [],
};

describe("owner controls on a strategy", () => {
  const api = { "/api/v1/strategies/momentum_india": DETAIL, "/api/v1/strategies/momentum_india/performance*": { status: 503, detail: "not needed here" } };

  it("are offered to the owner, with the evidence line built from the counts", async () => {
    stubApi(OWNER, api);
    renderAt("/strategies/momentum_india");
    const controls = await screen.findByRole("group", { name: "Owner controls" });
    expect(within(controls).getAllByRole("button").map((button) => button.textContent)).toEqual(["Pause", "Flatten", "Set target"]);
    fireEvent.click(screen.getByRole("button", { name: "Limits, fees and track record" }));
    expect(screen.getByText(/40 paper trades since .*; 9 positions closed; 6 of 12 calls came true; 3 calls open; 2 backtests\./)).toBeTruthy();
    expect(screen.getByRole("img", { name: /too few calls to tell.*Brier score 0\.240/ })).toBeTruthy();
  });

  it("sit above calls told as counts, with older calls to another question named as left out", async () => {
    const stats = { agent: "momentum_india", scored: 30, hit_rate: 0.7, brier: 0.24 };
    const calls = { key: "momentum_india", stats, agent_stats: null, earlier: 40, trades: { traded: 18, traded_came_true: 12, made_money: 9, not_traded: 12, not_traded_came_true: 9 }, mean_confidence: 0.6, calibration: [{ bucket: "0.4-0.6", n: 30, predicted: 0.55, observed: 0.7 }], items: [], next_cursor: null };
    stubApi(OWNER, { ...api, "/api/v1/strategies/momentum_india/calls*": calls, "/api/v1/calls/facets": { agents: [], strategies: [], statuses: [], directions: [], delayed_until: null }, "/api/v1/calibration*": { status: 404, detail: "none" } });
    renderAt("/strategies/momentum_india?tab=calls");
    const record = await screen.findByRole("region", { name: "Record of its calls" });
    for (const text of ["21 of 30", "it expected about 18", "9 of 18", "12 calls were not traded, 9 of them came true"]) expect(record.textContent).toContain(text);
    expect(screen.getByText(/^40 older calls answered a different question/)).toBeTruthy();
    // The diagram is for those who ask for it.
    expect(screen.queryByRole("img", { name: /Reliability/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /did it happen 70% of the time/ }));
    expect(screen.getByRole("img", { name: /Reliability/ })).toBeTruthy();
  });

  it("are absent for someone who is not an admin, even if the answer carried them", async () => {
    stubApi(FAMILY, api);
    renderAt("/strategies/momentum_india");
    expect(await screen.findByRole("heading", { name: "India momentum, weekly" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Owner controls" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  });

  it("are absent while the owner previews another person", async () => {
    setViewAs(guest.id);
    stubApi({ ...OWNER, viewing_as: guest }, api);
    renderAt("/strategies/momentum_india");
    expect(await screen.findByRole("heading", { name: "India momentum, weekly" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Owner controls" })).toBeNull();
  });

  it("open a pause dialog that states the counts, sends the reason with an Idempotency-Key, and reports what the server did", async () => {
    const sent = stubApi(OWNER, {
      ...api,
      "/api/v1/strategies/momentum_india/pause": { ok: true, audit_id: 41, detail: "momentum_india: paper -> paused", after: { status: "paused", buys_cancelled: 3, buys_left: 1, sells_queued: 3, cancelled_order_ids: ["a", "b", "c"] } },
    });
    renderAt("/strategies/momentum_india");
    const opener = await screen.findByRole("button", { name: "Pause" });
    opener.focus();
    fireEvent.click(opener);
    const dialog = await screen.findByRole("dialog", { name: "Pause momentum_india" });
    expect(within(dialog).getByText(/^Cancels 4 queued buys\. 3 queued sells still fill at the next open\. Open positions stay until you flatten\./)).toBeTruthy();
    expect(sent.some((request) => request.method === "POST")).toBe(false);

    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "results week" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Pause strategy" }));
    expect(await screen.findByText("Paused momentum_india: 3 queued buys cancelled, 3 queued sells still to fill; 1 buy could not be cancelled. Audit entry 41.")).toBeTruthy();
    const post = sent.find((request) => request.method === "POST")!;
    expect(post.path).toBe("/api/v1/strategies/momentum_india/pause");
    expect(post.body).toEqual({ reason: "results week" });
    expect(post.headers["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it("offers Flatten when the server allows it with only queued buys, and reports the result", async () => {
    const queued: StrategyDetail = { ...DETAIL, positions_open: 0, controls: { ...DETAIL.controls!, pending_buys: 2, pending_sells: 0 } };
    stubApi(OWNER, {
      "/api/v1/strategies/momentum_india": queued,
      "/api/v1/strategies/momentum_india/flatten": { ok: true, audit_id: 77, after: { positions: 3, closed: 1, queued: 2, refused: 0, unfilled: 0, already_closing: [], buys_cancelled: 2, buys_left: 1, order_ids: [], decision_ids: [], cancelled_order_ids: [] } },
    });
    renderAt("/strategies/momentum_india");
    fireEvent.click(await screen.findByRole("button", { name: "Flatten" }));
    const dialog = await screen.findByRole("dialog", { name: "Flatten momentum_india" });
    expect(within(dialog).getByText(/^Cancels 2 queued buys\. Then a close is sent/)).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "risk off" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Flatten strategy" }));
    expect(await screen.findByText("Flattened momentum_india: 3 positions closing, 1 closed now, 2 queued for the next open, 2 queued buys cancelled; 1 buy could not be cancelled. Audit entry 77.")).toBeTruthy();
  });

  it("checks a new target against the band it opened on, and shows the server's note", async () => {
    const sent = stubApi(OWNER, { ...api, "/api/v1/portfolio/allocations/momentum_india": { ok: true, audit_id: 60, detail: "every bucket is scaled down pro rata to fit the budget" } });
    renderAt("/strategies/momentum_india");
    fireEvent.click(await screen.findByRole("button", { name: "Set target" }));
    const dialog = await screen.findByRole("dialog", { name: "Set the target of momentum_india" });
    expect(within(dialog).getByText(/counts at once.*by its results/)).toBeTruthy();
    const field = within(dialog).getByLabelText("New target, percent of equity");
    const submit = within(dialog).getByRole("button", { name: "Set target" });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "more room" } });
    for (const refused of ["12", "-1", "5", "abc"]) {
      fireEvent.change(field, { target: { value: refused } });
      expect(submit).toHaveProperty("disabled", true);
    }
    fireEvent.change(field, { target: { value: "7.125" } });
    expect(submit).toHaveProperty("disabled", false);
    fireEvent.click(submit);
    expect(await screen.findByText("Set the target of momentum_india to 7.1%. every bucket is scaled down pro rata to fit the budget. Audit entry 60.")).toBeTruthy();
    expect(sent.find((request) => request.method === "PUT")!.body).toEqual({ target_pct: 7.125, reason: "more room" });
  });
});

describe("the guarded bounds dialog", () => {
  it("is two steps away, waits for the typed key, and sends the values the screen showed as expected", async () => {
    const sent = stubApi(OWNER, {
      "/api/v1/portfolio/allocations": ALLOCATIONS,
      "/api/v1/portfolio/allocations/history": [],
      "/api/v1/portfolio/allocations/momentum_india/bounds": { ok: true, audit_id: 52, before: { max_pct: 10 }, after: { max_pct: 15 } },
    });
    renderAt("/portfolio?tab=allocation");
    expect(await screen.findByRole("table", { name: "Allocations" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Change bounds" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show bounds and limits" }));
    fireEvent.click(screen.getByRole("button", { name: "Change bounds" }));

    const dialog = await screen.findByRole("dialog", { name: "Change the bounds of momentum_india" });
    expect(within(dialog).getByText("This changes a safety limit.")).toBeTruthy();
    const submit = within(dialog).getByRole("button", { name: "Change bounds" });
    fireEvent.change(within(dialog).getByLabelText("Maximum, percent of equity"), { target: { value: "15" } });
    expect(within(dialog).getByLabelText("What will change").textContent).toContain("Maximum: 10% → changes to  15%");
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "room to grow" } });
    expect(submit).toHaveProperty("disabled", true);
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "momentum_india" } });
    expect(submit).toHaveProperty("disabled", false);
    fireEvent.click(submit);

    await waitFor(() => expect(sent.some((request) => request.method === "PUT")).toBe(true));
    const put = sent.find((request) => request.method === "PUT")!;
    expect(put.path).toBe("/api/v1/portfolio/allocations/momentum_india/bounds");
    expect(put.body).toEqual({
      min_pct: 0,
      max_pct: 15,
      loss_limit_pct: null,
      profit_limit_pct: null,
      expected: { min_pct: 0, max_pct: 10, loss_limit_pct: null, profit_limit_pct: null },
      confirm: "momentum_india",
      reason: "room to grow",
    });
    expect(put.headers["Idempotency-Key"]).toBeTruthy();
  });

  it("is not offered to a family member, and neither is the risk limits tab", async () => {
    stubApi(FAMILY, { "/api/v1/portfolio/allocations": ALLOCATIONS, "/api/v1/portfolio/allocations/history": [] });
    renderAt("/portfolio?tab=allocation");
    expect(await screen.findByRole("table", { name: "Allocations" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show bounds and limits" }));
    expect(screen.queryByRole("button", { name: "Change bounds" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Set target" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "Risk limits" })).toBeNull();
  });
});

describe("the positions grid", () => {
  it("says when the call behind a holding ends, and leaves the column out where nothing was bought on a call", async () => {
    const followed: PositionRow = { ...TECHM, calls: 2, call_ends_at: "2099-01-05T21:00:00Z", last_call_ends_at: "2099-01-09T21:00:00Z" };
    stubApi(OWNER, { "/api/v1/portfolio/positions?group=market": positions(followed) });
    renderAt("/portfolio?tab=positions&group=market");
    const grid = await screen.findByRole("table", { name: "Positions" });
    expect(within(grid).getByText("Call ends")).toBeTruthy();
    expect(within(grid).getByText(/^in \d+d .*, last of 2 on /)).toBeTruthy();
  });

  it("reads an India row native side first, with the dollar value beside it and both clocks", async () => {
    stubApi(OWNER, { "/api/v1/portfolio/positions?group=market": positions(TECHM) });
    renderAt("/portfolio?tab=positions&group=market");
    const grid = await screen.findByRole("table", { name: "Positions" });
    const row = within(grid).getByText("TECHM.NS").closest("tr")!;
    const cells = within(row);
    fireEvent.click(cells.getByRole("button", { name: "Show quantity, fees and first purchase" }));
    const more = within(row.nextElementSibling as HTMLElement);
    expect(more.getByText("62")).toBeTruthy();
    expect(cells.getByText(/₹900\.60/)).toBeTruthy();
    expect(cells.getByText("₹934.10")).toBeTruthy();
    expect(cells.getByText("▲ +3.72%")).toBeTruthy();
    expect(cells.getByText("in ₹")).toBeTruthy();
    expect(cells.getByText("₹57,914")).toBeTruthy();
    expect(cells.getByText("$643.00")).toBeTruthy();
    expect(cells.getByText("0.64%")).toBeTruthy();
    expect(cells.getByText("▲ +₹2,077")).toBeTruthy();
    expect(cells.getByText("▲ +$23.06")).toBeTruthy();
    expect(more.getByText("₹71.00")).toBeTruthy();
    expect(more.getByText("1 USD = 90.07 INR")).toBeTruthy();
    expect(within(grid).queryByText("Call ends")).toBeNull();
    expect(more.getByText("USDINR=X at the last bar")).toBeTruthy();
    expect(more.getByText(/Nov.*09:15 IST$/)).toBeTruthy(); // 03:45 UTC is 09:15 in Kolkata
    expect(more.getByText(/your time$/)).toBeTruthy();
    expect(within(grid).queryByText(/FX effect/i)).toBeNull();
    // The market subtotal carries rupees and dollars.
    expect(within(grid).getByText("India (NSE)")).toBeTruthy();
  });

  it("hides quantity, value and P&L when amounts are null, and still shows prices and the return", async () => {
    const hidden: PositionRow = { ...TECHM, quantity: null, value: inr(null), value_base: usd(null), unrealized: inr(null), unrealized_base: usd(null), fees: inr(null) };
    stubApi(FAMILY, { "/api/v1/portfolio/positions?group=market": positions(hidden) });
    renderAt("/portfolio?tab=positions&group=market");
    const grid = await screen.findByRole("table", { name: "Positions" });
    const row = within(grid).getByText("TECHM.NS").closest("tr")!;
    const cells = within(row);
    fireEvent.click(cells.getByRole("button", { name: "Show quantity, fees and first purchase" }));
    const more = within(row.nextElementSibling as HTMLElement);
    expect(cells.getByText(/₹900\.60/)).toBeTruthy();
    expect(cells.getByText("₹934.10")).toBeTruthy();
    expect(cells.getByText("▲ +3.72%")).toBeTruthy();
    expect(more.queryByText("62")).toBeNull();
    expect(within(grid).queryByText(/57,914|643|2,077|71\.00/)).toBeNull();
    expect(cells.getAllByText("amount hidden").length + more.getAllByText("amount hidden").length).toBeGreaterThanOrEqual(5);
  });
});

describe("the decisions tab", () => {
  it("expands a row to every risk check, passed and failed, with the reason", async () => {
    const page: DecisionPage = {
      items: [
        {
          id: "d1",
          created_at: "2026-12-19T14:35:00Z",
          strategy: "momentum_india",
          symbol: "INFY.NS",
          exchange: "NSE",
          market: "NSE",
          exchange_tz: "Asia/Kolkata",
          currency: "INR",
          action: "buy",
          status: "rejected",
          quantity: "10",
          notional: inr("15000.00"),
          reason: "liquidity: order is 7.2% of average volume", recorded_reason: "",
          risk_checks: [
            { check: "max_position_pct", passed: true, detail: "1.5% of capital, cap 10%" },
            { check: "liquidity_pct_adv", passed: false, detail: "7.2% of 20-day volume, cap 5%" },
          ],
          failed_checks: ["liquidity_pct_adv"],
          decided_by: "risk_engine",
          signal_id: "s1",
          order_ids: [],
        },
      ],
      next_cursor: null,
    };
    stubApi(OWNER, { "/api/v1/strategies/momentum_india": DETAIL, "/api/v1/strategies/momentum_india/decisions": page });
    renderAt("/strategies/momentum_india?tab=decisions");
    const table = await screen.findByRole("table", { name: "Decisions" });
    expect(within(table).getByText("failed: liquidity pct adv")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Risk checks" })).toBeNull();

    fireEvent.click(within(table).getByRole("button", { name: "Show risk checks" }));
    const checks = within(screen.getByRole("list", { name: "Risk checks" })).getAllByRole("listitem").map((item) => item.textContent);
    expect(checks).toEqual(["failed: liquidity pct adv 7.2% of 20-day volume, cap 5%", "passed: max position pct 1.5% of capital, cap 10%"]);
    expect(screen.getByText("1 of 2 risk checks failed")).toBeTruthy();
    expect(screen.getByText("1 decisions shown, that is all of them")).toBeTruthy();
  });
});

describe("the calls tab", () => {
  it("reads a call exactly as the Calls ledger does, and takes the Brier reference from the API", async () => {
    const call = (id: string, patch: object) => ({ id, registered_at: "2026-12-18T13:30:00Z", agent: "index_calls", strategy: "momentum_india", symbol: "IWM", market: "US", direction: "up", confidence: 0.54, horizon_end: "2026-12-18T21:00:00Z", status: "scored", mode: "live", claim: "IWM closes up", hit: true, brier: 0.2116, skill_version_id: null, ...patch });
    const calls = { key: "momentum_india", stats: { agent: "index_calls", scored: 1, hit_rate: 1, brier: 0.2116 }, mean_confidence: 0.54, calibration: [], items: [call("p1", {}), call("p2", { status: "open", hit: null, brier: null, horizon_end: "2020-01-01T00:00:00Z" })], next_cursor: null };
    const calibration = { by: "strategy", key: "momentum_india", since: null, market: null, scored: 1, hit_rate: 1, brier: 0.2116, mean_confidence: 0.54, bins: [], reference_brier: 0.31 };
    const sent = stubApi(OWNER, { "/api/v1/strategies/momentum_india": DETAIL, "/api/v1/strategies/momentum_india/calls": calls, "/api/v1/calibration*": calibration });
    renderAt("/strategies/momentum_india?tab=calls");
    const table = await screen.findByRole("table", { name: "Calls" });
    // The ledger's words: an open call past its horizon says so instead of "ago".
    expect(table.textContent).toMatch(/was due \d+d \d+h ago/);
    expect(within(table).getByText("Came true").closest("[title]")?.getAttribute("title")).toContain("Brier score of this call: 0.212");
    expect(await within(screen.getByRole("region", { name: "Record of its calls" })).findByRole("img", { name: /Brier score 0\.212 \(lower is better; always saying 50% scores 0\.31\)/ })).toBeTruthy();
    expect(sent.some((request) => request.path === "/api/v1/calibration?strategy=momentum_india")).toBe(true);
  });
});

describe("the reports tab", () => {
  it("lists the reports the strategy wrote, by kind, each linking to the viewer", async () => {
    const report = (date: string) => ({ id: `long_term_screen/${date}`, kind: "long_term_screen", date, market: null, variant: null, title: `Weekly screen ${date}`, strategy: "momentum_india", size_bytes: 2048, modified_at: "2026-12-20T03:10:00Z" });
    const sent = stubApi(OWNER, { "/api/v1/strategies/momentum_india": DETAIL, "/api/v1/strategies/momentum_india/reports": { kinds: [{ kind: "long_term_screen", count: 2, latest_date: "2026-12-20", strategy: "momentum_india" }], items: [report("2026-12-20"), report("2026-12-13")] } });
    renderAt("/strategies/momentum_india?tab=reports");
    const links = within(await screen.findByRole("list", { name: "Long term screen reports" })).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual(["/reports/long_term_screen/2026-12-20", "/reports/long_term_screen/2026-12-13"]);
    expect(links[0]!.textContent).toContain("Weekly screen 2026-12-20");
    expect(sent.some((request) => request.path === "/api/v1/strategies/momentum_india/reports")).toBe(true);
  });

  it("is not offered without the reports section", async () => {
    stubApi({ ...OWNER, sections: ["performance", "positions"] }, { "/api/v1/strategies/momentum_india": DETAIL, "/api/v1/strategies/momentum_india/performance*": { status: 503, detail: "not needed here" } });
    renderAt("/strategies/momentum_india");
    await screen.findByRole("tab", { name: "Performance" });
    expect(screen.queryByRole("tab", { name: "Reports" })).toBeNull();
  });
});

describe("the audit drawer", () => {
  const CHAIN: AuditChain = {
    start: { kind: "fill", id: "f1" },
    documents: [{ id: "doc1", title: '<img src=x onerror="window.pwned=1"><b>Fed holds</b>', url: "https://news.example.test/a", source: "wire", published_at: null }],
    claims: [],
    events: [{ id: "e1", title: "Fed holds rates <script>window.pwned=1</script>", event_type: "macro", occurred_at: null, importance: 0.72, needs_human_review: false }],
    predictions: [],
    signals: [{ id: "s1", created_at: "2026-12-19T14:30:00Z", strategy: "momentum_india", symbol: "INFY.NS", action: "buy", strength: 0.6, horizon: "5d", rationale: "", prediction_id: null, skill_version_id: "sk1" }],
    decisions: [],
    orders: [],
    fills: [{ id: "f1", filled_at: "2026-12-19T14:35:00Z", order_id: "o1", strategy: "momentum_india", symbol: "INFY.NS", exchange: "NSE", market: "NSE", exchange_tz: "Asia/Kolkata", currency: "INR", side: "buy", quantity: "10", price: inr("1500.25"), notional: inr("15002.50"), fee: inr("18.00") }],
    lots: [],
    positions: [],
    skill_versions: [{ id: "sk1", skill: "momentum_ranker", version: 3, status: "active" }],
    withheld: ["predictions"],
    notes: [],
  };

  it("opens from the address over any page, shows the hops in order, names a withheld hop, and keeps fetched text as text", async () => {
    stubApi({ ...OWNER, sections: ["performance", "portfolio", "positions"] }, { "/api/v1/audit-chain/fill/f1": CHAIN, "/api/v1/portfolio/summary": { status: 503, detail: "not needed here" } });
    const { router } = renderAt("/portfolio?chain=fill:f1");
    const drawer = await screen.findByRole("dialog", { name: "Why this fill exists" });
    await within(drawer).findByText("Document");
    const hops = [...drawer.querySelectorAll("[data-hop]")].map((step) => step.getAttribute("data-hop"));
    expect(hops).toEqual(["documents", "events", "predictions", "signals", "fills"]);

    const calls = drawer.querySelector('[data-hop="predictions"]')!;
    expect(calls.textContent).toContain("Not part of your access.");
    expect(within(drawer).getByText('<img src=x onerror="window.pwned=1"><b>Fed holds</b>')).toBeTruthy();
    expect(within(drawer).getByText("Fed holds rates <script>window.pwned=1</script>")).toBeTruthy();
    expect(drawer.querySelector("img, script, b")).toBeNull();
    expect((window as unknown as { pwned?: number }).pwned).toBeUndefined();
    // A fetched address is text, not a link.
    expect(within(drawer).getByText("https://news.example.test/a").closest("a")).toBeNull();
    expect(within(drawer).getByText("Skill momentum_ranker, version 3 (active)")).toBeTruthy();
    expect(within(drawer).getByText("Opened from this row")).toBeTruthy();
    expect(within(drawer).getByText(/at ₹1,500\.25/)).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Why this fill exists" })).toBeNull());
    expect(router.state.location.search).toEqual({});
  });
});

describe("the search bar", () => {
  const RESULT: SearchOut = {
    q: "tech",
    mode: "text",
    groups: [
      { kind: "instrument", hits: [{ label: "TECHM.NS", sublabel: "Tech Mahindra, NSE", ref: { kind: "instrument", id: "i1" }, needs_human_review: false, model_written: false }] },
      { kind: "strategy", hits: [{ label: "tech_rotation", sublabel: "Sector rotation, paper", ref: { kind: "strategy", id: "tech_rotation" }, needs_human_review: false, model_written: false }] },
      { kind: "theme", hits: [{ label: "AI buildout financing", sublabel: "active", ref: { kind: "theme", id: "t1" }, needs_human_review: false, model_written: false }] },
    ],
    searched: ["instrument", "strategy", "theme"],
    notes: [],
  };
  const searches = (sent: { path: string }[]) => sent.filter((request) => request.path.startsWith("/api/v1/search")).map((request) => request.path);

  async function open() {
    await screen.findByRole("button", { name: "Search and commands" });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    return screen.findByRole("combobox", { name: "Search Sova" });
  }

  it("waits for two characters and a pause, asks once, groups the hits, and opens the instrument", async () => {
    const sent = stubApi(OWNER, { "/api/v1/search*": RESULT, "/api/v1/strategies": [] });
    renderAt("/settings/display");
    const input = await open();
    fireEvent.change(input, { target: { value: "t" } });
    fireEvent.change(input, { target: { value: "te" } });
    fireEvent.change(input, { target: { value: "tech" } });
    expect(searches(sent)).toEqual([]);

    const palette = screen.getByRole("dialog", { name: "Search and commands" });
    expect(await within(palette).findByText("TECHM.NS")).toBeTruthy();
    expect(searches(sent)).toEqual(["/api/v1/search?q=tech&limit=6"]);
    expect(within(palette).getByText("Instruments")).toBeTruthy();
    expect(within(palette).getByText("Strategies")).toBeTruthy();
    // A theme hit is a real destination since M2 (src/test/reports.test.tsx opens each kind).
    const theme = within(palette).getByText("AI buildout financing").closest('[role="option"]')!;
    expect(theme.getAttribute("aria-disabled")).not.toBe("true");

    fireEvent.click(within(palette).getByText("TECHM.NS"));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Search and commands" })).toBeNull());
    await waitFor(() => expect(sent.some((request) => request.path === "/api/v1/instruments/TECHM.NS")).toBe(true));
  });

  it("limits to instruments with $, to themes with #, and never asks the server for > actions", async () => {
    const sent = stubApi(OWNER, { "/api/v1/search*": (request: { path: string }) => ({ ...RESULT, q: new URL(request.path, "http://x").searchParams.get("q") }), "/api/v1/strategies": [] });
    renderAt("/settings/display");
    const input = await open();
    const palette = screen.getByRole("dialog", { name: "Search and commands" });

    fireEvent.change(input, { target: { value: "$tech" } });
    await waitFor(() => expect(searches(sent)).toEqual(["/api/v1/search?q=tech&kinds=instrument&limit=6"]));
    expect(within(palette).queryByText("Pages")).toBeNull();

    fireEvent.change(input, { target: { value: "#rates" } });
    await waitFor(() => expect(searches(sent)).toContain("/api/v1/search?q=rates&kinds=theme&limit=6"));

    const before = searches(sent).length;
    fireEvent.change(input, { target: { value: ">port" } });
    expect(await within(palette).findByText("Portfolio")).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(searches(sent)).toHaveLength(before);
    expect(within(palette).queryByText("TECHM.NS")).toBeNull();
  });

  it("offers the owner Pause and Flatten, which open the confirm dialog instead of acting", async () => {
    const row = { key: "momentum_india", name: "India momentum, weekly", family: "momentum", markets: ["NSE"], status: "paper", target_pct: 5, min_pct: 0, max_pct: 10, used_pct: 4, exposure: usd("1"), total_pnl: usd("1"), return_on_bucket_pct: 0, positions_open: 6, pending_orders: 0, flags: [] };
    const sent = stubApi(OWNER, { "/api/v1/strategies": [row] });
    renderAt("/settings/display");
    const input = await open();
    const palette = screen.getByRole("dialog", { name: "Search and commands" });
    fireEvent.change(input, { target: { value: ">flatten" } });
    fireEvent.click(await within(palette).findByText("Flatten momentum_india"));
    const dialog = await screen.findByRole("dialog", { name: "Flatten momentum_india" });
    expect(within(dialog).getByText(/^Cancels the strategy's queued buys\. Then a close is sent/)).toBeTruthy();
    expect(sent.some((request) => request.method !== "GET")).toBe(false);
  });
});

describe("a guarded dialog and a change made elsewhere", () => {
  it("keeps a paused strategy that still holds positions in the book and in the table", async () => {
    const paused = { ...ALLOCATIONS.rows[0]!, strategy: "old_one", name: "Old one", status: "paused", allocation: { ...ALLOCATION, virtual: true, target_pct: 0, effective_pct: 0, used_pct: 8 } };
    stubApi(OWNER, { "/api/v1/portfolio/allocations": { ...ALLOCATIONS, rows: [...ALLOCATIONS.rows, paused] }, "/api/v1/portfolio/allocations/history": [] });
    renderAt("/portfolio?tab=allocation");
    const table = await screen.findByRole("table", { name: "Allocations" });
    expect(within(table).getByText("8%")).toBeTruthy();
    expect(within(table).queryByText("no money assigned")).toBeNull();
    expect(screen.getByRole("img", { name: /^Invested 12\.4%/ })).toBeTruthy();
    expect(screen.queryByText(/not trading and use no money/)).toBeNull();
  });

  const moved: AllocationsOut = { ...ALLOCATIONS, rows: [{ ...ALLOCATIONS.rows[0]!, allocation: { ...ALLOCATION, max_pct: 40 } }] };

  async function openBounds() {
    fireEvent.click(await screen.findByRole("button", { name: "Show bounds and limits" }));
    fireEvent.click(screen.getByRole("button", { name: "Change bounds" }));
    return screen.findByRole("dialog", { name: "Change the bounds of momentum_india" });
  }

  it("keeps the values it opened on when the list refetches, says what changed, and will not submit", async () => {
    let answer = ALLOCATIONS;
    const sent = stubApi(OWNER, { "/api/v1/portfolio/allocations": () => answer, "/api/v1/portfolio/allocations/history": [] });
    const { queryClient } = renderAt("/portfolio?tab=allocation");
    const dialog = await openBounds();
    fireEvent.change(within(dialog).getByLabelText("Maximum, percent of equity"), { target: { value: "15" } });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "room to grow" } });
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "momentum_india" } });
    const submit = within(dialog).getByRole("button", { name: "Change bounds" });
    expect(submit).toHaveProperty("disabled", false);

    // Someone else raises the maximum to 40; a window-focus refetch brings it in.
    answer = moved;
    await queryClient.invalidateQueries({ queryKey: ["portfolio"] });
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain("This changed since you opened the dialog.");
    expect(alert.textContent).toContain("maximum 40%");
    // The diff still reads from what the dialog opened on, not from the refetched row.
    expect(within(dialog).getByLabelText("What will change").textContent).toContain("Maximum: 10% → changes to  15%");
    expect(submit).toHaveProperty("disabled", true);
    fireEvent.submit(submit.closest("form")!);
    expect(sent.some((request) => request.method === "PUT")).toBe(false);
  });

  it("on a 409 keeps the dialog, explains it, refetches, and had sent the values it opened on", async () => {
    let answer = ALLOCATIONS;
    const sent = stubApi(OWNER, {
      "/api/v1/portfolio/allocations": () => answer,
      "/api/v1/portfolio/allocations/history": [],
      "/api/v1/portfolio/allocations/momentum_india/bounds": () => {
        answer = moved; // the server already holds someone else's change
        return { status: 409, detail: "the bounds are 0..40 now, not what this screen showed" };
      },
    });
    renderAt("/portfolio?tab=allocation");
    const dialog = await openBounds();
    fireEvent.change(within(dialog).getByLabelText("Maximum, percent of equity"), { target: { value: "15" } });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "room to grow" } });
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "momentum_india" } });
    const before = sent.filter((request) => request.path === "/api/v1/portfolio/allocations").length;
    fireEvent.click(within(dialog).getByRole("button", { name: "Change bounds" }));

    expect(await within(dialog).findByText(/Nothing was changed, because the state is no longer what this screen showed.*the bounds are 0\.\.40 now/)).toBeTruthy();
    const put = sent.find((request) => request.method === "PUT")!;
    expect((put.body as { expected: unknown }).expected).toEqual({ min_pct: 0, max_pct: 10, loss_limit_pct: null, profit_limit_pct: null });
    await waitFor(() => expect(sent.filter((request) => request.path === "/api/v1/portfolio/allocations").length).toBeGreaterThan(before));
    expect(await within(dialog).findByText(/This changed since you opened the dialog\./)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Change bounds" })).toHaveProperty("disabled", true);
  });

  it("takes the profit and loss limit ranges from the API", async () => {
    stubApi(OWNER, { "/api/v1/portfolio/allocations": ALLOCATIONS, "/api/v1/portfolio/allocations/history": [] });
    renderAt("/portfolio?tab=allocation");
    const dialog = await openBounds();
    const profit = within(dialog).getByLabelText("Profit limit, percent of bucket");
    expect(profit.getAttribute("max")).toBe("999");
    expect(profit.getAttribute("step")).toBe("any");
    fireEvent.change(profit, { target: { value: "1000" } });
    expect(within(dialog).getByLabelText("What will change").textContent).toContain("a profit limit is 0.001 to 999");
    fireEvent.change(profit, { target: { value: "999" } });
    expect(within(dialog).getByLabelText("What will change").textContent).toContain("Profit limit: not set → changes to  999%");
  });
});

describe("the risk limit dialog", () => {
  const LIMITS: RiskLimitsOut = {
    portfolio: "paper-main",
    limits: [
      {
        key: "max_position_pct",
        label: "Largest single position",
        field: "pct",
        unit: "pct",
        min: 1,
        max: 40,
        default: 10,
        effective: 12,
        source: "portfolio",
        global_row: { id: "g1", value: 15, raw: { pct: 15 }, set_by_kind: "user", set_by: "owner", set_at: "2026-12-01T00:00:00Z" },
        portfolio_row: { id: "p1", value: 12, raw: { pct: 12 }, set_by_kind: "user", set_by: "owner", set_at: "2026-12-02T00:00:00Z" },
        global_shadowed: true,
        overridden_by: [{ strategy: "long_term", value: 20 }],
      },
    ],
    history: [],
    not_editable: ["paper_mode: the paper-only gate"],
  };

  it("shows the band and the overrides, validates against the band, and sends the value of the chosen scope as expected", async () => {
    const sent = stubApi(OWNER, { "/api/v1/risk-limits": LIMITS, "/api/v1/risk-limits/max_position_pct": { ok: true, audit_id: 90, after: { effective: 12, shadowed: true } } });
    renderAt("/portfolio?tab=limits");
    const table = await screen.findByRole("table", { name: "Risk limits" });
    expect(within(table).getByText("a portfolio row overrides the global value")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Change limit" })).toBeNull();
    fireEvent.click(within(table).getByRole("button", { name: "Show scopes and the change control" }));
    expect(within(table).getByText("long_term 20%")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change limit" }));

    const dialog = await screen.findByRole("dialog", { name: "Change max_position_pct" });
    expect(within(dialog).getByText("The enforced band is 1 to 40.")).toBeTruthy();
    const field = within(dialog).getByLabelText("New value, pct");
    const submit = within(dialog).getByRole("button", { name: "Change limit" });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "tighter" } });
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "max_position_pct" } });
    for (const refused of ["0.5", "41", "15", ""]) {
      fireEvent.change(field, { target: { value: refused } }); // 15 is the global value already
      expect(submit).toHaveProperty("disabled", true);
    }
    fireEvent.change(field, { target: { value: "8" } });
    expect(submit).toHaveProperty("disabled", false);
    fireEvent.click(submit);
    await waitFor(() => expect(sent.some((request) => request.method === "PUT")).toBe(true));
    expect(sent.find((request) => request.method === "PUT")!.body).toEqual({ value: 8, portfolio_scope: "global", expected: 15, confirm: "max_position_pct", reason: "tighter" });
    expect(await screen.findByText(/Changed max_position_pct to 8%, but a portfolio row overrides the global value: 12% stays in force here/)).toBeTruthy();
  });

  it("expects the portfolio's own value when that scope is chosen", async () => {
    const sent = stubApi(OWNER, { "/api/v1/risk-limits": LIMITS, "/api/v1/risk-limits/max_position_pct": { ok: true, audit_id: 91, after: { effective: 9, shadowed: false } } });
    renderAt("/portfolio?tab=limits");
    fireEvent.click(await screen.findByRole("button", { name: "Show scopes and the change control" }));
    fireEvent.click(screen.getByRole("button", { name: "Change limit" }));
    const dialog = await screen.findByRole("dialog", { name: "Change max_position_pct" });
    await choose("Applies to", "This portfolio only");
    fireEvent.change(within(dialog).getByLabelText("New value, pct"), { target: { value: "9" } });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "tighter" } });
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "max_position_pct" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Change limit" }));
    await waitFor(() => expect(sent.some((request) => request.method === "PUT")).toBe(true));
    expect(sent.find((request) => request.method === "PUT")!.body).toMatchObject({ value: 9, portfolio_scope: "portfolio", expected: 12 });
  });
});

describe("the portfolio overview for a viewer who may not see amounts", () => {
  const SUMMARY: PortfolioSummary = {
    as_of: "2026-12-20T03:00:00Z",
    portfolio: "paper-main",
    base_currency: "USD",
    equity: usd(null),
    cash: usd(null),
    cash_free: usd(null),
    reserve: usd(null),
    initial_capital: usd(null),
    deployable: usd(null),
    deployed: usd(null),
    deployed_pct: 14.1,
    reserve_pct: 20.3,
    budget_pct: 79.7,
    day_pnl: usd(null),
    day_pnl_pct: -0.01,
    total_pnl: usd(null),
    total_return_pct: -1.22,
    realized: usd(null),
    unrealized: usd(null),
    fees: usd(null),
    positions_open: 19,
    strategies_trading: 9,
    by_currency: [],
    benchmark: null,
    notes: [],
  };
  const leaf = (id: string, label: string, weight: number, change: number): TreemapNode => ({ id, label, kind: "position", weight_pct: weight, value: usd(null), return_pct: change, children: [] });
  const TREE: TreemapNode = {
    id: "pf",
    label: "paper-main",
    kind: "capital",
    weight_pct: 100,
    value: usd(null),
    return_pct: null,
    children: [
      { id: "momentum_us", label: "momentum_us", kind: "strategy", weight_pct: 14.1, value: usd(null), return_pct: null, children: [{ id: "momentum_us:US", label: "US", kind: "market", weight_pct: 14.1, value: usd(null), return_pct: null, children: [leaf("p1", "AMD", 9, 13.03), leaf("p2", "XOM", 5.1, -6.35)] }] },
      { id: "cash", label: "Free cash (after the reserve)", kind: "cash", weight_pct: 65.6, value: usd(null), return_pct: null, children: [] },
    ],
  };

  it("hides every amount in the figures and the map titles, keeps percentages, and names both cash figures", async () => {
    stubApi(FAMILY, { "/api/v1/portfolio/summary": SUMMARY, "/api/v1/portfolio/treemap": TREE, "/api/v1/portfolio/exposure?by=strategy": { status: 503, detail: "not needed" }, "/api/v1/portfolio/equity*": { status: 503, detail: "not needed" } });
    const { container } = renderAt("/portfolio");
    const figures = await screen.findByRole("region", { name: "Portfolio summary" });
    expect(within(figures).getByText("Cash")).toBeTruthy();
    fireEvent.click(within(figures).getByRole("button", { name: "Profit or loss, fees and reserve" }));
    expect(within(figures).getByText("Free cash, after the reserve")).toBeTruthy();
    expect(within(figures).getAllByText("amount hidden").length).toBeGreaterThanOrEqual(8);
    expect(figures.textContent).not.toMatch(/\$\d/);
    expect(within(figures).getByText("▼ \u22121.22%")).toBeTruthy();

    const map = await screen.findByRole("group", { name: "Deployed capital by strategy, market and position" });
    const titles = [...map.querySelectorAll("title")].map((title) => title.textContent);
    expect(titles).toEqual(["AMD: 9.00% of equity, price up 13.03%", "XOM: 5.10% of equity, price down 6.35%"]);
    expect(await screen.findByText("14.1% of equity")).toBeTruthy();
    expect(container.textContent).not.toMatch(/\$\d/);
  });
});

describe("the audit drawer's address", () => {
  it("closing replaces the history entry, and an odd kind gets a plain title", async () => {
    stubApi(OWNER, { "/api/v1/audit-chain/*": { status: 400, detail: "kind must be one of position, lot" } });
    const { router } = renderAt("/settings/display?chain=constructor:x");
    const drawer = await screen.findByRole("dialog", { name: "Why this row exists" });
    expect(drawer.textContent).not.toContain("native code");
    const entries = router.history.length;
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(router.history.length).toBe(entries);
    expect(router.state.location.search).toEqual({});
  });
});

describe("the palette for an owner", () => {
  const row = { key: "momentum_india", name: "India momentum, weekly", family: "momentum", markets: ["NSE"], status: "paper", target_pct: 5, min_pct: 0, max_pct: 10, used_pct: 4, exposure: usd("1"), total_pnl: usd("1"), return_on_bucket_pct: 0, positions_open: 6, pending_orders: 0, flags: [] };
  const people = [
    { ...OWNER.user, access: { sections: [], report_kinds: [], hide_amounts: false, plan_key: "owner" } },
    { ...guest, access: { sections: ["performance"], report_kinds: [], hide_amounts: true, plan_key: "family" } },
  ];

  async function open(text: string) {
    await screen.findByRole("button", { name: "Search and commands" });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = await screen.findByRole("combobox", { name: "Search Sova" });
    fireEvent.change(input, { target: { value: text } });
    return screen.getByRole("dialog", { name: "Search and commands" });
  }

  it("lists Allocation and View as, and gives focus back to the page after a dialog opened from it closes", async () => {
    stubApi(OWNER, { "/api/v1/strategies": [row], "/api/v1/users": people, "/api/v1/strategies/momentum_india": DETAIL });
    renderAt("/settings/display");
    const trigger = await screen.findByRole("button", { name: "Search and commands" });
    trigger.focus();
    let palette = await open(">allocation");
    expect(await within(palette).findByText("Allocation")).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox", { name: "Search Sova" }), { target: { value: ">view as" } });
    expect(await within(palette).findByText("View as Guest Person")).toBeTruthy();
    expect(within(palette).queryByText("View as Owner")).toBeNull();

    fireEvent.change(screen.getByRole("combobox", { name: "Search Sova" }), { target: { value: ">pause" } });
    fireEvent.click(await within(palette).findByText("Pause momentum_india"));
    const dialog = await screen.findByRole("dialog", { name: "Pause momentum_india" });
    await waitFor(() => expect(document.activeElement).toBe(within(dialog).getByLabelText("Reason")));
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    palette = await open(">");
    expect(palette).toBeTruthy();
  });

  it("offers no owner action and no View as while previewing another person", async () => {
    setViewAs(guest.id);
    const sent = stubApi({ ...OWNER, viewing_as: guest }, { "/api/v1/strategies": [row], "/api/v1/users": people });
    renderAt("/settings/display");
    const palette = await open(">momentum");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(within(palette).queryByText("Pause momentum_india")).toBeNull();
    expect(within(palette).queryByText("Flatten momentum_india")).toBeNull();
    fireEvent.change(screen.getByRole("combobox", { name: "Search Sova" }), { target: { value: ">view" } });
    expect(within(palette).queryByText("View as Guest Person")).toBeNull();
    expect(sent.some((request) => request.path === "/api/v1/users")).toBe(false);
  });
});
