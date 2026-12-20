import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { setViewAs } from "../api/client";
import type { ActivityItem, AuditLogRow, OpsBudgetOut, OpsCostOut, OpsDataQualityOut, OpsDoctorOut, OpsJobRun, OpsJobsOut, SearchHit } from "../api/types";
import { hitTarget, parseQuery } from "../shell/search";
import { choose, FAMILY, guest, OWNER, renderAt, stubApi, type Sent } from "./harness";
import { setViewport } from "./setup";

// Operations (M7) against canned answers. Everything a job, a check or an audit row says is
// treated as text the server passed on: the hostile strings below must reach the screen as
// characters, never as elements or links.

const HOSTILE = '<img src=x onerror="alert(1)"> see www.evil.example \u202Eesrever';
const LONG = "W".repeat(600);

const run = (patch: Partial<OpsJobRun> = {}): OpsJobRun => ({ run_id: "r-1", agent: "ingest_news", trigger: "schedule", status: "succeeded", started_at: "2026-12-20T05:00:00Z", finished_at: "2026-12-20T05:00:42Z", seconds: 42, error: "", skipped: "", cost_usd: null, ...patch });
const JOBS: OpsJobsOut = {
  as_of: "2026-12-20T06:00:00Z",
  worker: { healthy: true, heartbeat_at: "2026-12-20T05:59:40Z", age_seconds: 20, problems: [] },
  jobs: [
    { key: "ingest_news", title: "", schedule: "*/15 * * * *", agents: ["ingest_news"], registered: true, next_fire: "2099-01-01T00:00:00Z", last_run: run({ skipped_count: 4 }), last_runs: [run({ skipped_count: 4 })], pass_started_at: "2026-12-20T05:00:00Z", pass_seconds: 42 },
    {
      key: "theme_map",
      title: "",
      schedule: "5 */2 * * *",
      agents: ["theme.mapper", "theme.analyst"],
      registered: true,
      next_fire: "2099-01-01T02:05:00Z",
      // The worst run of the latest pass, and every step of it in order.
      last_run: run({ run_id: "r-2", agent: "theme.mapper", status: "failed", seconds: 3.2, error: HOSTILE, cost_usd: 0.0123 }),
      last_runs: [run({ run_id: "r-2", agent: "theme.mapper", status: "failed", seconds: 3.2, error: HOSTILE, cost_usd: 0.0123 }), run({ run_id: "r-2b", agent: "theme.analyst" })],
      // The pass: started when its first agent did, and took both agents' time together.
      pass_started_at: "2026-12-20T04:58:00Z",
      pass_seconds: 45.2,
      shared_with: ["theme_map_weekend"],
    },
    { key: "weekly_review", title: "", schedule: "0 6 * * 0", agents: ["review.weekly"], registered: false, next_fire: null, last_run: null },
  ],
  unknown: ["old_job"],
  notes: ["not in the running worker (it was built from older code): weekly_review"],
};
const RUNS_1 = { key: "theme_map", agents: ["theme.mapper", "theme.analyst"], items: [run({ run_id: "r-2", agent: "theme.mapper", status: "failed", seconds: 3.2, error: HOSTILE, cost_usd: 0.0123 }), run({ run_id: "r-3", agent: "theme.analyst", trigger: "manual", skipped: LONG })], next_cursor: "c-older" };
const RUNS_2 = { key: "theme_map", agents: ["theme.mapper", "theme.analyst"], items: [run({ run_id: "r-4", agent: "theme.mapper", started_at: "2026-12-19T05:00:00Z" })], next_cursor: null };

const DOCTOR: OpsDoctorOut = {
  checked_at: "2026-12-20T06:00:00Z",
  cached: true,
  ttl_seconds: 60,
  counts: { OK: 1, WARN: 1, FAIL: 1, SKIP: 1 },
  checks: [
    { name: "database", status: "OK", detail: "reachable, migration 0018", hint: "" },
    { name: "worker", status: "FAIL", detail: HOSTILE, hint: "make worker-up" },
    { name: "calendars", status: "WARN", detail: "NSE ends 2026-12-31", hint: "" },
    { name: "llm", status: "SKIP", detail: "not called from the API", hint: "" },
  ],
  notes: ["the data directory is checked for permissions only"],
};

const HARD_STOP = "Hard stop is on: at the budget the worker skips its model jobs, chat and research launches are refused; embeddings are not stopped.";
const BUDGET: OpsBudgetOut = { as_of: "2026-12-20T06:00:00Z", today_usd: 2.55, budget_usd: 3, hard_stop: true, used_pct: 85, state: "warn", resets_at: "2099-01-01T00:00:00Z", month_usd: 41.2, month_since: "2026-12-01T00:00:00Z", research_today: 1, research_daily_cap: 3, chat_month_usd: 1.25, chat_month_allowance_usd: 5, hard_stop_effect: HARD_STOP };
const cost = (range: OpsCostOut["range"], by: OpsCostOut["by"]): OpsCostOut => ({
  range,
  by,
  since: "2026-12-20T00:00:00Z",
  until: "2026-12-20T06:00:00Z",
  total_usd: 2.55,
  runs: 40,
  rows: [
    { key: "theme.analyst", label: "theme.analyst", runs: 30, input: 1_200_000, output: 40_000, cache_read: 900_000, cache_write: 20_000, cost_usd: 2.04 },
    { key: "chat.default", label: "chat.default", runs: 10, input: 80_000, output: 9_000, cache_read: 0, cache_write: 0, cost_usd: 0.51 },
  ],
  unknown_models: ["made-up-model"],
  note: "List prices; verify against your provider's bill.",
});

const day = (key: string, runs: number, cost_usd: number) => ({ key, label: key, runs, input: 0, output: 0, cache_read: 0, cache_write: 0, cost_usd });
const BY_DAY: OpsCostOut = { ...cost("30d", "day"), since: "2026-12-18T00:00:00Z", total_usd: 3, runs: 13, rows: [day("2026-12-20", 9, 2), day("2026-12-18", 4, 1)], unknown_models: [] };

const QUALITY: OpsDataQualityOut = {
  as_of: "2026-12-20T06:00:00Z",
  bars_days: 150,
  bars_threshold_pct: 35,
  bar_gaps: [{ symbol: "UVXY", ts: "2026-11-03T00:00:00Z", session_date: "2026-11-02", prev_close: 20, close: 29.4, change_pct: 47 }],
  splits: [{ symbol: "NVDA", ex_date: "2026-06-10", ratio: "10", applied_at: null }],
  calendars: [{ name: "calendar NSE", status: "WARN", detail: "sessions end 2026-12-31", hint: "update exchange_calendars" }],
  call_coverage_days: 30,
  call_coverage: [
    { agent: "index_calls", symbol: "SPY", direction: "up", n: 12, target: "SPY", via: null, reason: "direct" },
    { agent: "theme.analyst", symbol: HOSTILE, direction: "down", n: 2, target: null, via: null, reason: "no instrument is mapped to this entity" },
  ],
  notes: ["volatility indices and 3x ETFs can move this much for real"],
};

const audit = (patch: Partial<AuditLogRow> = {}): AuditLogRow => ({ id: 901, ts: "2026-12-20T05:30:00Z", actor_kind: "user", actor_id: "owner@example.test", action: "strategy.paused", object_type: "strategy", object_id: "call_follower", before: { status: "paper" }, after: { status: "paused", reason: HOSTILE }, context: { idempotency_key: "k-1" }, needs_human_review: false, ...patch });
const AUDIT_1 = { items: [audit(), audit({ id: 900, action: "event.research_queued", actor_kind: "agent", actor_id: "chat.default", object_type: "event", object_id: "e-1", before: null, after: { title: HOSTILE }, context: {}, needs_human_review: true })], next_cursor: "c-900" };
const AUDIT_2 = { items: [audit({ id: 12, ts: "2026-12-01T05:30:00Z", action: "user.created" })], next_cursor: null };

const item = (patch: Partial<ActivityItem>): ActivityItem => ({ id: "a-1", cursor: "c1", at: "2026-12-20T05:00:00Z", kind: "run.finished", title: "ingest_news finished", detail: "", status: "succeeded", refs: {}, topics: ["jobs"], needs_human_review: false, ...patch });
const FEED = { items: [item({ id: "a-0", at: "2026-12-20T04:59:00Z", kind: "run.started", title: "ingest_news started", status: "succeeded" }), item({}), item({ id: "a-2", at: "2026-12-20T05:10:00Z", kind: "event.triaged", title: HOSTILE, detail: LONG, status: null, refs: { event: "e-1" }, needs_human_review: true })], next_cursor: "c2" };

/** Every Operations read, by path prefix. */
const api = (over: Record<string, unknown> = {}) => ({
  "/api/v1/ops/jobs": JOBS,
  "/api/v1/ops/jobs/theme_map/runs?limit=25": RUNS_1,
  "/api/v1/ops/jobs/theme_map/runs?cursor=c-older&limit=25": RUNS_2,
  "/api/v1/ops/doctor": DOCTOR,
  "/api/v1/ops/budget": BUDGET,
  "/api/v1/ops/cost?range=today&by=agent": cost("today", "agent"),
  "/api/v1/ops/cost?range=7d&by=agent": cost("7d", "agent"),
  "/api/v1/ops/cost?range=7d&by=model": { ...cost("7d", "model"), rows: [], total_usd: 0, runs: 0, unknown_models: [] },
  "/api/v1/ops/cost?range=30d&by=day": BY_DAY,
  "/api/v1/ops/data-quality": QUALITY,
  "/api/v1/ops/audit-log?limit=50": AUDIT_1,
  "/api/v1/ops/audit-log?cursor=c-900&limit=50": AUDIT_2,
  "/api/v1/ops/audit-log?id=900&limit=50": { items: [AUDIT_1.items[1]], next_cursor: null },
  "/api/v1/ops/audit-log?id=5&limit=50": { items: [], next_cursor: null },
  // Stored JSON of other shapes: a list before, a bare string after.
  "/api/v1/ops/audit-log?id=77&limit=50": { items: [audit({ id: 77, before: ["a", { b: HOSTILE }], after: HOSTILE, context: {} })], next_cursor: null },
  ...over,
});

/** The hostile string is on screen as characters and made no element or link of its own. */
function expectInert(scope: HTMLElement) {
  expect(scope.textContent).toContain('<img src=x onerror="alert(1)">');
  expect(scope.querySelector("img[src='x']")).toBeNull();
  expect([...scope.querySelectorAll("a")].some((link) => (link.getAttribute("href") ?? "").includes("evil"))).toBe(false);
}

describe("Operations: who may open it", () => {
  it("is the owner's: an invited person gets a plain refusal, no Operations link and no ops request", async () => {
    const sent = stubApi(FAMILY, api());
    renderAt("/ops?tab=audit");
    expect(await screen.findByText("Operations is the owner's")).toBeTruthy();
    expect(screen.queryByRole("tablist", { name: "Operations" })).toBeNull();
    const rail = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(rail).queryByRole("link", { name: "Operations" })).toBeNull();
    expect(sent.some((request) => request.path.includes("/ops/"))).toBe(false);
  });

  it("is not shown while the owner previews someone, even when /me still says admin", async () => {
    setViewAs(guest.id);
    const sent = stubApi({ ...OWNER, viewing_as: guest }, api());
    renderAt("/ops");
    expect(await screen.findByText("Operations is not shown while previewing another person")).toBeTruthy();
    const rail = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(rail).queryByRole("link", { name: "Operations" })).toBeNull();
    expect(sent.some((request) => request.path.includes("/ops/jobs") || request.path.includes("/ops/audit"))).toBe(false);
  });
});

describe("Operations: jobs", () => {
  it("lists every job with its schedule, last run and next fire, and a failed run's error as text", async () => {
    const sent = stubApi(OWNER, api());
    renderAt("/ops");
    const table = await screen.findByRole("table", { name: "Jobs" });
    const row = (key: string) => within(table).getAllByText(key)[0]!.closest("tr")!;
    expect(row("ingest_news").textContent).toContain("Ingest news");
    expect(row("ingest_news").querySelector("[data-status]")!.getAttribute("data-status")).toBe("succeeded");
    expect(row("ingest_news").textContent).toContain("42s");
    // The arrow has the schedule, and a count of skipped items said as a count, not as a reason.
    fireEvent.click(within(row("ingest_news")).getByRole("button", { name: "Show the schedule and the newest runs" }));
    const opened = row("ingest_news").nextElementSibling as HTMLElement;
    expect(opened.textContent).toContain("*/15 * * * *");
    expect(opened.querySelector("[data-skipped-count]")!.textContent).toBe("4 skipped");
    expect(opened.textContent).not.toContain("skipped:");
    fireEvent.click(within(row("ingest_news")).getByRole("button", { name: "Hide the schedule and the newest runs" }));
    // Started and Took are the pass's (45s over both agents), not the worst run's own 3.2s.
    expect(row("theme_map").textContent).toContain("45s");
    expect(row("theme_map").textContent).not.toContain("3.2s");
    expect(row("theme_map").querySelector("[data-status]")!.textContent).toBe("failedfailed");
    // What is wrong comes first, with the failed run's error as text and a way to its runs.
    const wrong = screen.getByRole("list", { name: "What needs attention" });
    expect(screen.getByText("2 things need attention")).toBeTruthy();
    expect([...wrong.querySelectorAll("[data-failed-job]")].map((node) => node.getAttribute("data-failed-job"))).toEqual(["theme_map"]);
    expectInert(wrong);
    expect(within(wrong).getByRole("button", { name: "Show its runs" })).toBeTruthy();
    expect(row("weekly_review").textContent).toContain("never ran");
    expect(row("weekly_review").textContent).toContain("not in the running worker");
    expect(row("weekly_review").textContent).toContain("not known");
    const health = screen.getByRole("region", { name: "Health" });
    expect(within(health).getByText("Healthy")).toBeTruthy();
    expect(within(health).getByText("last heartbeat 20s ago")).toBeTruthy();
    expect(within(health).getByText("1 failed")).toBeTruthy();
    // Two agents: the arrow lists each, says the row's status is the worst of their newest
    // runs, and names the job that shares an agent.
    fireEvent.click(within(row("theme_map")).getByRole("button", { name: "Show the schedule and the newest runs" }));
    expect(row("theme_map").nextElementSibling!.textContent).toContain("theme.mapper, theme.analyst");
    expect(screen.getByText("Shared with theme_map_weekend: they record runs under the same agent.")).toBeTruthy();
    const steps = await screen.findByRole("table", { name: "Newest scheduled runs of theme_map" });
    expect(within(steps).getAllByRole("row").slice(1).map((step) => step.querySelector("[data-status]")!.getAttribute("data-status"))).toEqual(["failed", "succeeded"]);
    expect(within(steps).getByText("theme.analyst")).toBeTruthy();
    expect(steps.textContent).toContain("3.2s");
    expect(screen.getByText("The newest scheduled run of each of this job's 2 agents, in the job's order. The row's status is the worst of them.")).toBeTruthy();
    // Clock times are the viewer's, and say so beside the UTC schedule.
    expect(screen.getByText("Schedule (cron, UTC)")).toBeTruthy();
    expect(screen.getByText("Last started, your time")).toBeTruthy();
    expect(screen.getByText("Next run, your time")).toBeTruthy();
    expect(screen.getByText("The running worker also has jobs this code does not register: old_job.")).toBeTruthy();
    // Only the Jobs tab's reads were made.
    expect(sent.some((request) => request.path.includes("/ops/doctor") || request.path.includes("/ops/audit-log"))).toBe(false);
  });

  it("opens a job's run history from its row, pages it by cursor, and keeps the address", async () => {
    const sent = stubApi(OWNER, api());
    const { router } = renderAt("/ops");
    const table = await screen.findByRole("table", { name: "Jobs" });
    fireEvent.click(within(table).getByText("theme_map"));
    const drawer = await screen.findByRole("dialog", { name: "Runs of \u2068theme_map\u2069" });
    expect(router.state.location.search).toMatchObject({ job: "theme_map" });
    expect(within(drawer).getByText(/^Shared with theme_map_weekend: those jobs record their runs under the same agent/)).toBeTruthy();
    const runs = await within(drawer).findByRole("table", { name: "Runs of theme_map" });
    expect(within(runs).getAllByRole("row")).toHaveLength(3);
    expect(runs.textContent).toContain("manual");
    expect(runs.textContent).toContain("$0.0123");
    expectInert(runs);
    // An unbroken 600-character reason is allowed to break anywhere.
    expect(within(runs).getByText("W".repeat(600)).closest("[class*='overflow-wrap']")).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("button", { name: "Load older runs" }));
    await waitFor(() => expect(within(runs).getAllByRole("row")).toHaveLength(4));
    expect(sent.some((request) => request.path === "/api/v1/ops/jobs/theme_map/runs?cursor=c-older&limit=25")).toBe(true);
    expect(within(drawer).queryByRole("button", { name: "Load older runs" })).toBeNull();
    expect(within(drawer).getByText("That is every recorded run (3).")).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(router.state.location.search).not.toHaveProperty("job"));
  });

  it("says so when the address names a job this code does not register", async () => {
    stubApi(OWNER, api());
    renderAt("/ops?job=gone");
    expect(await screen.findByText("This code registers no job with that key")).toBeTruthy();
  });
});

describe("Operations: what counts as well", () => {
  it("does not call it all running while a job is missing from the worker, and counts only runs that succeeded", async () => {
    const jobs = [JOBS.jobs[0]!, { ...JOBS.jobs[0]!, key: "theme_map", last_run: run({ skipped: "over budget" }) }, JOBS.jobs[2]!];
    stubApi(OWNER, { ...api(), "/api/v1/ops/jobs": { ...JOBS, jobs } });
    renderAt("/ops");
    const list = await screen.findByRole("list", { name: "What needs attention" });
    expect(within(list).getByText("1 job is not in the running worker")).toBeTruthy();
    expect(screen.getByText("1 of 2 fine")).toBeTruthy();
  });

  it("does not say every check passed when one was not run", async () => {
    stubApi(OWNER, { ...api(), "/api/v1/ops/doctor": { ...DOCTOR, counts: { OK: 1, SKIP: 1 }, checks: [DOCTOR.checks[0]!, DOCTOR.checks[3]!] } });
    renderAt("/ops?tab=doctor");
    expect(await screen.findByText("Nothing failed, 1 not run")).toBeTruthy();
  });
});

describe("Operations: doctor, cost, data quality", () => {
  it("shows the doctor's checks failures first, says the answer is the server's kept one, and re-reads on request", async () => {
    const sent = stubApi(OWNER, api());
    renderAt("/ops?tab=doctor");
    const list = await screen.findByRole("list", { name: "Checks that need a look" });
    const checks = (scope: HTMLElement) => [...scope.querySelectorAll("[data-check]")].map((node) => node.getAttribute("data-check"));
    expect(checks(list)).toEqual(["FAIL", "WARN"]);
    fireEvent.click(screen.getByRole("button", { name: "The other 2 checks" }));
    expect(checks(await screen.findByRole("list", { name: "Other checks" }))).toEqual(["OK", "SKIP"]);
    expectInert(list);
    expect(within(list).getByText("make worker-up").parentElement!.textContent).toBe("To fix: make worker-up");
    expect(screen.getByText(/This is the server's kept answer: it runs the checks at most once every 60 seconds\./)).toBeTruthy();
    expect(document.querySelector("[data-counts]")!.textContent).toBe("1 failed1 warnings1 passed1 not run");
    const before = sent.filter((request) => request.path === "/api/v1/ops/doctor").length;
    fireEvent.click(screen.getByRole("button", { name: "Run the checks again" }));
    await waitFor(() => expect(sent.filter((request) => request.path === "/api/v1/ops/doctor").length).toBe(before + 1));
  });

  it("shows spend against the budget, and the range and the split are requests and an address", async () => {
    const sent = stubApi(OWNER, api());
    const { router } = renderAt("/ops?tab=cost");
    const table = await screen.findByRole("table", { name: "Model spend by agent" });
    expect(within(table).getByText("theme.analyst").closest("tr")!.textContent).toContain("$2.04");
    expect(within(table).getByText("theme.analyst").closest("tr")!.textContent).toContain("80.0%");
    expect(within(table).getByText("theme.analyst").closest("tr")!.textContent).toContain("1,200,000");
    const budget = await waitFor(() => {
      const node = document.querySelector("[data-budget]");
      expect(node).toBeTruthy();
      return node!;
    });
    expect(budget.textContent).toContain("85% of today's budget used.");
    // What the stop does is the server's sentence, shown as it came; none of ours stands beside it.
    fireEvent.click(screen.getByRole("button", { name: "What happens when it is used up" }));
    expect(document.querySelector("[data-hard-stop]")!.textContent).toBe(HARD_STOP);
    expect(budget.textContent).not.toContain("Hard stop");
    expect(screen.getByText("of $3.00: over 80% of the budget")).toBeTruthy();
    expect(screen.getByText("of your $5.00 allowance")).toBeTruthy();
    expect(screen.getByText(/No list price is known for: made-up-model\./)).toBeTruthy();
    // A column for each UTC day of the read, a day without a run included, against the budget.
    const chart = await screen.findByRole("img", { name: "Model spend per day over 3 days: $3.00 in total, $2.00 on the highest day, against a budget of $3.00 a day" });
    fireEvent.pointerEnter(chart.children[0]!);
    expect(chart.parentElement!.textContent).toContain("Dec 18: $1.00, 4 runs");
    fireEvent.pointerEnter(chart.children[1]!);
    expect(chart.parentElement!.textContent).toContain("Dec 19: $0.00, no model run");
    // The note is the server's finished sentence, unchanged.
    expect(screen.getByText("List prices; verify against your provider's bill.")).toBeTruthy();

    fireEvent.click(within(screen.getByRole("group", { name: "Range" })).getByRole("button", { name: "7 days" }));
    await waitFor(() => expect(sent.some((request) => request.path === "/api/v1/ops/cost?range=7d&by=agent")).toBe(true));
    expect(router.state.location.search).toMatchObject({ tab: "cost", range: "7d" });
    fireEvent.click(within(screen.getByRole("group", { name: "Split by" })).getByRole("button", { name: "Model" }));
    expect(await screen.findByText("No model run is recorded in this range")).toBeTruthy();
    expect(router.state.location.search).toMatchObject({ range: "7d", by: "model" });
  });

  it("shows the data-quality reads with an entity's name as text", async () => {
    stubApi(OWNER, api());
    renderAt("/ops?tab=quality");
    const gaps = await screen.findByRole("table", { name: "Bar gaps" });
    expect(within(gaps).getByText("UVXY").closest("tr")!.textContent).toContain("▲ +47.0%");
    // The session's date as its exchange has it, not the bar's instant in the viewer's zone.
    expect(within(gaps).getByText("2026-11-02")).toBeTruthy();
    expect(within(gaps).getByRole("columnheader", { name: /Session, exchange date/ })).toBeTruthy();
    expect(screen.getByText(/close-to-close moves beyond 35% in 150 days of daily bars/)).toBeTruthy();
    expect(within(screen.getByRole("table", { name: "Splits" })).getByText("not applied yet")).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Calendar checks" })).getByText("sessions end 2026-12-31")).toBeTruthy();
    const blocked = screen.getByRole("table", { name: "Calls that cannot be traded" });
    expectInert(blocked);
    expect(within(blocked).getAllByRole("row")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "1 that can be traded, and what they are traded as" }));
    expect((await screen.findByRole("table", { name: "Calls that can be traded" })).textContent).toContain("index_calls");
    expect(screen.getByText(/1 of 2 listed have none/)).toBeTruthy();
  });
});

/** Opens the filters and gives back the form. */
async function openFilters(): Promise<HTMLElement> {
  fireEvent.click(screen.getByRole("button", { name: /^Filters/ }));
  return screen.findByRole("form", { name: "Audit log filters" });
}

/** Picks a day of the month the field's calendar opens on. */
async function pickDay(field: string, name: RegExp) {
  fireEvent.click(screen.getByLabelText(field, { selector: "button" }));
  fireEvent.click(await screen.findByRole("button", { name }));
  await waitFor(() => expect(screen.queryByRole("grid")).toBeNull());
}

describe("Operations: audit log", () => {
  it("lists rows newest first with the flag on a flagged one, pages by cursor, and opens a row's before and after as text", async () => {
    const sent = stubApi(OWNER, api());
    const { router } = renderAt("/ops?tab=audit");
    const table = await screen.findByRole("table", { name: "Audit log" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    const flagged = within(table).getByText("event.research_queued").closest("tr")!;
    expect(flagged.querySelector('[data-flag="injection"]')).toBeTruthy();
    expect(within(table).getByText("strategy.paused").closest("tr")!.querySelector('[data-flag="injection"]')).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Load older rows" }));
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(4));
    expect(sent.some((request) => request.path === "/api/v1/ops/audit-log?cursor=c-900&limit=50")).toBe(true);
    expect(screen.getByText("That is every matching row.")).toBeTruthy();

    fireEvent.click(within(table).getByText("event.research_queued"));
    const drawer = await screen.findByRole("dialog", { name: "Audit row 900" });
    expect(router.state.location.search).toMatchObject({ tab: "audit", row: 900 });
    const after = await within(drawer).findByRole("region", { name: "After" });
    expectInert(after);
    expect(drawer.querySelector('[data-flag="injection"]')).toBeTruthy();
    expect(within(drawer).getByText("Nothing was recorded as the earlier state (a new row, or an action that replaces nothing).")).toBeTruthy();
    expect(within(drawer).getByText("No context was recorded.")).toBeTruthy();
  });

  it("sends the filters as the API takes them: exact values, whole UTC days, a pasted row id", async () => {
    const sent = stubApi(OWNER, api({ "/api/v1/ops/audit-log?*": { items: [], next_cursor: null } }));
    const { router } = renderAt("/ops?tab=audit&since=2026-12-05&until=2026-12-25");
    // With a filter in the address the form is open already.
    const form = await screen.findByRole("form", { name: "Audit log filters" });
    const type = (label: string, value: string) => fireEvent.change(within(form).getByLabelText(label), { target: { value } });
    type("Who", " agent ");
    type("Action", "user.*");
    type("Kind of thing", "strategy");
    type("Its id", "call_follower");
    await pickDay("From day", /December 1st, 2026/);
    await pickDay("To day", /December 20th, 2026/);
    type("Row number", "12");
    fireEvent.click(within(form).getByRole("button", { name: "Apply filters" }));
    const wanted = "/api/v1/ops/audit-log?actor=agent&action=user.*&object_type=strategy&object_id=call_follower&since=2026-12-01T00%3A00%3A00Z&until=2026-12-21T00%3A00%3A00.000Z&id=12&limit=50";
    await waitFor(() => expect(sent.some((request) => request.path === wanted)).toBe(true));
    expect(router.state.location.search).toMatchObject({ tab: "audit", actor: "agent", action: "user.*", since: "2026-12-01", until: "2026-12-20", id: 12 });
    expect(await screen.findByText("No audit row matches these filters")).toBeTruthy();
    expect(screen.getByText(/7 applied: who, action, kind of thing, its id, from day, to day, row number/)).toBeTruthy();

    fireEvent.click(within(form).getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(router.state.location.search).toEqual({ tab: "audit" }));
    expect(within(form).getByLabelText<HTMLInputElement>("Action").value).toBe("");
  });

  it("does not apply a row id that is not a number, or a last day before the first", async () => {
    const sent = stubApi(OWNER, api());
    renderAt("/ops?tab=audit");
    await screen.findByRole("table", { name: "Audit log" });
    const form = await openFilters();
    fireEvent.change(within(form).getByLabelText("Row number"), { target: { value: "abc" } });
    expect(within(form).getByText("A row number is a whole number above zero.")).toBeTruthy();
    expect(within(form).getByRole<HTMLButtonElement>("button", { name: "Apply filters" }).disabled).toBe(true);
    fireEvent.change(within(form).getByLabelText("Row number"), { target: { value: "" } });
    // Both calendars open on this month, whichever it is.
    await pickDay("From day", / 20th, /);
    await pickDay("To day", / 10th, /);
    expect(within(form).getByText("The last day is before the first: nothing can match.")).toBeTruthy();
    expect(within(form).getByRole<HTMLButtonElement>("button", { name: "Apply filters" }).disabled).toBe(true);
    expect(sent.filter((request) => request.path.includes("/ops/audit-log")).length).toBe(1);
  });

  it("shows a before or after that is not an object as JSON text, and reads the opened row whole by its id", async () => {
    // The list row names the parts that were too large to list; the row read by id has them.
    const cut = { items: [audit({ id: 77, before: null, after: null, truncated: ["before", "after"] })], next_cursor: null };
    const sent = stubApi(OWNER, api({ "/api/v1/ops/audit-log?limit=50": cut }));
    renderAt("/ops?tab=audit");
    const table = await screen.findByRole("table", { name: "Audit log" });
    expect(table.querySelector("[data-cut-note]")!.textContent).toBe("before, after too large to list; open the row");
    fireEvent.click(within(table).getByText("strategy.paused"));
    const drawer = await screen.findByRole("dialog", { name: "Audit row 77" });
    const before = await within(drawer).findByRole("region", { name: "Before" });
    expect(sent.some((request) => request.path === "/api/v1/ops/audit-log?id=77&limit=50")).toBe(true);
    expect(before.querySelector("[data-json]")!.textContent).toBe(JSON.stringify(["a", { b: HOSTILE }], null, 2));
    const after = within(drawer).getByRole("region", { name: "After" });
    expect(after.querySelector("[data-json]")!.textContent).toBe(JSON.stringify(HOSTILE));
    // JSON text escapes the quotes, so the string is compared above; no element or link was made of it.
    expect(drawer.querySelector("img")).toBeNull();
    expect(drawer.querySelector("a")).toBeNull();
    expect(drawer.querySelector("[data-cut]")).toBeNull();
  });

  it("says so when the row read by id still names a part as left out, and treats a stored value shaped like the old marker as data", async () => {
    stubApi(OWNER, api({ "/api/v1/ops/audit-log?id=77&limit=50": { items: [audit({ id: 77, before: null, after: { _truncated: true, _chars: 5 }, truncated: ["before"], object_type: "prediction", needs_human_review: true })], next_cursor: null } }));
    renderAt("/ops?tab=audit&row=77");
    const drawer = await screen.findByRole("dialog", { name: "Audit row 77" });
    expect((await within(drawer).findByRole("region", { name: "Before" })).querySelector("[data-cut]")!.textContent).toBe("Too large to show: the server left this value out of its answer. It is stored whole in the audit log.");
    // `{_truncated: ...}` is no longer a marker: it is shown as the stored names and values.
    const after = within(drawer).getByRole("region", { name: "After" });
    expect(after.querySelector("[data-cut]")).toBeNull();
    expect(after.textContent).toContain("truncated");
    // The flag on a row that is not about an event itself says what it rests on.
    expect(within(drawer).getByText(/^This row rests on an event whose headline triage flagged\. The values below may quote it\./)).toBeTruthy();
  });

  it("opens the row a link names, and says so when no row has that id", async () => {
    stubApi(OWNER, api());
    renderAt("/ops?tab=audit&id=5&row=5");
    const drawer = await screen.findByRole("dialog", { name: "Audit row 5" });
    expect(await within(drawer).findByText("No audit row has this id")).toBeTruthy();
  });
});

describe("Operations: narrow widths and figures at an edge", () => {
  it("shows the jobs as cards below 1024 px, with a failed run's error above them", async () => {
    setViewport("phone");
    stubApi(OWNER, api());
    renderAt("/ops");
    const list = await screen.findByRole("list", { name: "Jobs" });
    expect(screen.queryByRole("table", { name: "Jobs" })).toBeNull();
    const card = within(list).getByText("theme_map").closest("li")!;
    expect(card.querySelector("[data-status]")!.getAttribute("data-status")).toBe("failed");
    expectInert(screen.getByRole("list", { name: "What needs attention" }));
  });

  it("rounds the share of the budget down, so the figure never runs ahead of the state", async () => {
    stubApi(OWNER, api({ "/api/v1/ops/budget": { ...BUDGET, today_usd: 2.399, used_pct: 79.97, state: "ok" } }));
    renderAt("/ops?tab=cost");
    const budget = await waitFor(() => {
      const node = document.querySelector("[data-budget]");
      expect(node).toBeTruthy();
      return node!;
    });
    expect(budget.textContent).toContain("79% of today's budget used.");
    expect(screen.getByText("of $3.00: inside the budget")).toBeTruthy();
    expect(screen.getByRole("img", { name: "79% of today's $3.00 budget used" })).toBeTruthy();
  });
});

describe("Operations: activity", () => {
  it("lists the feed newest first with a flagged headline marked, and the filter asks for that group's kinds", async () => {
    // One entry for every activity read (the harness matches its `/activity*` first): the
    // page's list, the page's filtered list, and the shell's own cursor poll.
    const RUNS_ONLY = "/api/v1/activity?limit=200&kinds=run.started%2Crun.finished%2Crun.failed";
    const feed = (request: Sent) => (request.path === "/api/v1/activity?limit=200" ? FEED : request.path === RUNS_ONLY ? { items: [FEED.items[1]], next_cursor: "c2" } : { items: [], next_cursor: "c0" });
    const sent = stubApi(OWNER, api({ "/api/v1/activity*": feed }));
    const { router } = renderAt("/ops?tab=activity");
    const panel = (await screen.findByRole("heading", { name: "Activity", level: 2 })).closest("section")!;
    const entries = [...panel.querySelectorAll("li[data-kind]")];
    expect(entries.map((entry) => entry.getAttribute("data-kind"))).toEqual(["event.triaged", "run.finished", "run.started"]);
    // A finished run says how it ended. "Run started" of a run that has since succeeded does
    // not: the feed's status there is the run's now, not that item's.
    expect(entries[1]!.textContent).toContain("Run finished, succeeded");
    expect(entries[2]!.textContent).toContain("Run started");
    expect(entries[2]!.textContent).not.toContain("succeeded");
    expect(within(panel).getByText("everything")).toBeTruthy();
    expectInert(entries[0] as HTMLElement);
    expect(entries[0]!.querySelector('[data-flag="injection"]')).toBeTruthy();
    expect(within(entries[0] as HTMLElement).getByRole("button", { name: "Show the audit chain" })).toBeTruthy();
    expect(screen.getByText(/3 items of the last 24 hours, newest first\. New items are not added until you read again\./)).toBeTruthy();

    await choose("Show", /run/i);
    // The list is re-read for the new filter: the panel is replaced, so it is looked up again.
    await waitFor(() => expect([...document.querySelectorAll("#page li[data-kind]")].map((entry) => entry.getAttribute("data-kind"))).toEqual(["run.finished"]), { timeout: 3000 });
    expect(router.state.location.search).toMatchObject({ tab: "activity", kinds: "runs" });
    expect(sent.some((request) => request.path === RUNS_ONLY)).toBe(true);
  });
});

describe("search hits of the admin kinds", () => {
  const hit = (kind: string, id: string, subkind: string | null = null, status: string | null = null): SearchHit => ({ label: "x", sublabel: "words that are not parsed · accepted · param", ref: { kind, id }, needs_human_review: false, model_written: false, subkind, status });

  it("opens a job's run history, an audit row, and the Review tab that holds a note, a skill or a proposal", () => {
    expect(hitTarget("job", hit("job", "theme_map"))).toEqual({ type: "job", key: "theme_map" });
    expect(hitTarget("audit", hit("audit", "901"))).toEqual({ type: "audit", id: 901 });
    expect(hitTarget("audit", hit("audit", "not-a-number")).type).toBe("later");
    expect(hitTarget("memory", hit("memory", "m-1", "preference", "active"))).toEqual({ type: "review", tab: "notes" });
    expect(hitTarget("memory", hit("memory", "m-2", "preference", "proposed"))).toEqual({ type: "review", tab: "waiting" });
    expect(hitTarget("skill", hit("skill", "theme.analyst"))).toEqual({ type: "review", tab: "skills" });
    expect(hitTarget("proposal", hit("proposal", "p-1", "action", "proposed"))).toEqual({ type: "review", tab: "waiting" });
    expect(hitTarget("proposal", hit("proposal", "p-2", "param", "proposed"))).toEqual({ type: "review", tab: "tuning" });
    expect(hitTarget("proposal", hit("proposal", "p-3", "allocation", "rejected"))).toEqual({ type: "review", tab: "history" });
    expect(hitTarget("proposal", hit("proposal", "p-4"))).toEqual({ type: "review", tab: "waiting" });
  });

  it("keeps @ an ordinary character for anyone but the owner acting as themselves", async () => {
    expect(parseQuery("@fed")).toEqual({ scope: "all", text: "@fed" });
    expect(parseQuery("@fed", { audit: true })).toEqual({ scope: "audit", text: "fed", kinds: "audit" });
    const sent = stubApi({ ...FAMILY, sections: ["performance", "news"] }, { "/api/v1/search*": { q: "@fed", mode: "text", groups: [], searched: [], notes: [] } });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = await screen.findByRole("combobox", { name: "Search Sova" });
    fireEvent.change(input, { target: { value: "@fed" } });
    await waitFor(() => expect(sent.some((request) => request.path === "/api/v1/search?q=%40fed&limit=6")).toBe(true));
    expect(sent.some((request) => request.path.includes("kinds=audit"))).toBe(false);
    expect(screen.getByRole("dialog", { name: "Search and commands" }).textContent).not.toContain("audit log");
  });

  it("goes from the palette's job and audit hits to Operations", async () => {
    const jobs = { kind: "job", hits: [{ label: "theme_map", sublabel: "5 */2 * * *", ref: { kind: "job", id: "theme_map" }, needs_human_review: false, model_written: false }] };
    const proposals = { kind: "proposal", hits: [{ label: "Pause theme_follow", sublabel: "action · proposed", ref: { kind: "proposal", id: "p-1" }, needs_human_review: false, model_written: true }] };
    const audits = { kind: "audit", hits: [{ label: "event.research_queued · event:e-1", sublabel: "row 900 · chat.default", ref: { kind: "audit", id: "900" }, needs_human_review: true, model_written: false, at: "2026-12-20T05:30:00Z" }] };
    // The server searches the audit log only when asked for it: `@` sends `kinds=audit`.
    const search = (request: Sent) => (request.path.includes("kinds=audit") ? { q: "research", mode: "text", groups: [audits], searched: ["audit"], notes: [] } : { q: "theme", mode: "text", groups: [jobs, proposals], searched: ["job", "proposal"], notes: [] });
    const sent = stubApi(OWNER, api({ "/api/v1/search*": search }));
    const { router } = renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = await screen.findByRole("combobox", { name: "Search Sova" });
    const palette = screen.getByRole("dialog", { name: "Search and commands" });
    expect(within(palette).getByText(/@ for the audit log\./)).toBeTruthy();
    fireEvent.change(input, { target: { value: "@research" } });
    const audit = await within(palette).findByRole("option", { name: /event\.research_queued/ });
    expect(sent.some((request) => request.path === "/api/v1/search?q=research&kinds=audit&limit=6")).toBe(true);
    // A flagged audit hit carries the flag in the list.
    expect(audit.querySelector('[data-flag="injection"]')).toBeTruthy();
    // The hit's time is an instant, shown in the viewer's time and labelled.
    expect(audit.textContent).toMatch(/row 900 · chat\.default · .*2026.* your time/);
    expect(within(palette).getByText("Audit log")).toBeTruthy();
    expect(within(palette).getByText("The audit log only: an action, an actor, an object id or a row id.")).toBeTruthy();

    fireEvent.change(input, { target: { value: "theme" } });
    // A proposal's summary is a model's wording, and the list says so beside it.
    expect((await within(palette).findByRole("option", { name: /Pause theme_follow/ })).textContent).toContain("model-written text · action · proposed");
    expect(within(palette).getByRole("option", { name: /theme_map/ }).textContent).not.toContain("model-written");
    fireEvent.click(within(palette).getByRole("option", { name: /theme_map/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/ops"));
    expect(router.state.location.search).toMatchObject({ tab: "jobs", job: "theme_map" });
    expect(await screen.findByRole("dialog", { name: "Runs of \u2068theme_map\u2069" })).toBeTruthy();
  });
});
