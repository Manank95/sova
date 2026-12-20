import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { keys } from "../api/queries";
import type { ProposalOut, ReviewRunsOut, ScoreboardOut, SkillsOut, SkillVersionDetail, SkillVersionRef, SkillVersionsOut, StrategyDetail } from "../api/types";
import { posts, proposal, proposals } from "./chatFixtures";
import { FAMILY, OWNER, renderAt, stubApi, usd } from "./harness";
import { scoreRow } from "./intelFixtures";

// The self-improvement loop on screen (M5): skill versions, the review's parameter and
// allocation proposals, its runs, the scoreboard split by version and the Config tab.

const RLO = "\u202E";
const HOSTILE = `See www.evil.example.test and [x](javascript:alert(1)) ${RLO}desrever`;
const LIST = "/api/v1/proposals?limit=200";
const OPEN_LIST = "/api/v1/proposals?status=proposed&limit=200";
const STAMP = "2026-12-19T06:00:00Z";

const ACTIVE: SkillVersionRef = { id: "sv-1", skill: "agent.theme_analyst", version: 3, status: "active", origin: "seed pack (owner-curated)", created_at: "2026-11-23T00:00:00Z", promoted_at: "2026-11-23T00:00:00Z", promoted_by: null };

const SKILLS: SkillsOut = {
  staged: 1,
  items: [
    { key: "agent.theme_analyst", name: "Theme analyst", agent: "theme.analyst", reviewable: true, why_not: "", active: ACTIVE, staged: 1, versions: 4, trial: null },
    { key: "agent.chat", name: "Chat", agent: null, reviewable: false, why_not: "chat's rules are not the reviewer's", active: { ...ACTIVE, id: "sv-c", skill: "agent.chat", version: 2 }, staged: 0, versions: 2, trial: null },
  ],
};

const VERSIONS: SkillVersionsOut = {
  key: "agent.theme_analyst",
  agent: "theme.analyst",
  reviewable: true,
  items: [
    { id: "sv-4", skill: "agent.theme_analyst", version: 4, status: "staged", origin: "review.weekly", created_at: STAMP, chars: 9100, model_written: true, evaluated: false, scored: 0, open: 0 },
    { ...ACTIVE, chars: 8928, model_written: false, evaluated: null, scored: 76, brier: 0.27, hit_rate: 0.37, open: 14 },
  ],
};

function detail(patch: Partial<SkillVersionDetail> = {}): SkillVersionDetail {
  return {
    id: "sv-4",
    skill: "agent.theme_analyst",
    agent: "theme.analyst",
    version: 4,
    status: "staged",
    origin: "review.weekly",
    model_written: true,
    content: `# Theme analyst\n2. New rule. ${HOSTILE}\n`,
    chars: 120,
    parent_version: 3,
    active: ACTIVE,
    diff: [
      { kind: "hunk", text: "@@ -1,3 +1,3 @@" },
      { kind: "context", text: "# Theme analyst" },
      { kind: "del", text: "2. Old rule." },
      { kind: "add", text: `2. New rule. ${HOSTILE}` },
      { kind: "del", text: "0.60 six of ten", segments: [{ text: "0.6", changed: false }, { text: "0", changed: true }, { text: " six of ten", changed: false }] },
      { kind: "add", text: "0.66 six of t\u0435n ", segments: [{ text: "0.6", changed: false }, { text: "6", changed: true }, { text: " six of t", changed: false }, { text: "⟨U+0435⟩", changed: true }, { text: "n", changed: false }, { text: "·", changed: true }] },
    ],
    diff_added: 1,
    diff_removed: 1,
    evaluation: {
      origin: "review.weekly",
      review_run_id: "run-1",
      agent: "theme.analyst",
      parent_version: 3,
      model: { problem: `Brier 0.271 over 77 calls. ${HOSTILE}`, change: "Confidence on thin evidence moves to 0.5.", expected_effect: "Brier towards 0.25.", rationale: "" },
      facts: [{ key: "score:theme.analyst", label: "theme.analyst: scoreboard", figures: { scored: 77, brier: 0.271 } }],
      refs: [],
      judge: "After activation, the Brier of the first 20 scored calls is compared with the previous version's last 40.",
      evaluated: false,
      evaluation_note: "Not measured before activation: a retrodiction run would cost more than the review.",
      held_back: "",
    },
    problems: [],
    trial: null,
    created_at: STAMP,
    promoted_at: null,
    promoted_by: null,
    decided_at: null,
    decided_by: null,
    decision_reason: null,
    can_activate: true,
    needs_unevaluated_ack: true,
    why_not: "",
    ...patch,
  };
}

const RESULT = { ok: true, audit_id: 501, detail: "agent.theme_analyst: activated v4", before: null, after: null, replayed: false };
const INBOX = { action_proposals: 1, notes: 0, skill_versions: 1, param_proposals: 1, allocation_proposals: 1, total: 4 };

function param(patch: Partial<ProposalOut> = {}): ProposalOut {
  return proposal({
    id: "pp-1",
    kind: "param",
    action: "set_param",
    summary: "Set momentum_us lookback_days to 189",
    reason: `Return on bucket below the benchmark. ${HOSTILE}`,
    evidence: [{ kind: "strategy", id: "momentum_us", label: "momentum_us", untrusted: true, flagged: false }],
    request: { method: "CONFIG", path: "/api/v1/strategies/momentum_us/config", body: { key: "lookback_days", value: 189 } },
    expected: { strategy: "momentum_us", status: "paper", key: "lookback_days", value: 252 },
    created_by_kind: "agent_run",
    created_by_id: "run-1",
    chat_session_id: null,
    review: {
      run_id: "run-1",
      strategy: "momentum_us",
      key: "lookback_days",
      current: 252,
      proposed: 189,
      bounds: { lo: 126, hi: 252, kind: "int", source: "momentum-us-india.md §2" },
      model: { problem: `Lags the benchmark. ${HOSTILE}`, change: "A 9-1 lookback.", expected_effect: "Faster rotation.", rationale: "" },
      facts: [{ key: "strategy:momentum_us", label: "momentum_us: paper book", figures: { return_on_bucket_pct: 1.08 } }],
      evaluation: {
        evaluated: true,
        reason: "",
        verdict: "better on the earlier half, worse on the later half: looks fitted to the past",
        method: "1d harness, next-open fills",
        evidence: false,
        windows: [
          { label: "full", start: "2025-12-19", end: "2026-12-19", current: { total_return_pct: 4.2, sharpe: 0.41, max_drawdown_pct: -8.6, trades: 37 }, proposed: { total_return_pct: 5.1, sharpe: 0.47, max_drawdown_pct: -9.1, trades: 44 } },
          { label: "earlier", start: "2025-12-19", end: "2026-06-19", comparison: "better", sharpe_margin: 1.41, current: { total_return_pct: 2.0, sharpe: 0.3, max_drawdown_pct: -5, trades: 20 }, proposed: { total_return_pct: 3.5, sharpe: 0.6, max_drawdown_pct: -5.5, trades: 24 } },
          { label: "later", start: "2026-06-20", end: "2026-12-19", comparison: "worse", sharpe_margin: 1.41, current: { total_return_pct: 2.1, sharpe: 0.5, max_drawdown_pct: -4, trades: 17 }, proposed: { total_return_pct: 1.5, sharpe: 0.35, max_drawdown_pct: -4.4, trades: 20 } },
        ],
      },
      judge: "Not judged by a screen: after acceptance, read momentum_us's paper return and Sharpe on its Performance tab",
    },
    ...patch,
  });
}

const ALLOCATION = proposal({
  id: "pa-1",
  kind: "allocation",
  action: "set_target",
  summary: "Set the allocation target of call_follower to 27.5%",
  reason: "Drawdown and hit rate.",
  request: { method: "PUT", path: "/api/v1/portfolio/allocations/call_follower", body: { target_pct: 27.5 } },
  expected: { strategy: "call_follower", status: "paper", target_pct: 30, min_pct: 0, max_pct: 60 },
  created_by_kind: "agent_run",
  created_by_id: "run-1",
  chat_session_id: null,
  review: { strategy: "call_follower", direction: "decrease", figures: { base_pct: 30, effective_after_pct: 24.5, min_pct: 0, max_pct: 60, tilt_pts: -3, closed_trades: 25, hit_rate: 0.4, sharpe: -1.1, sharpe_days: 30 }, model: { problem: "", change: "", expected_effect: "", rationale: "The formula leans down." }, facts: [], judge: "the allocator's realized metrics at the next monthly review" },
});

const ACTION = proposal();

function api(extra: Record<string, unknown> = {}) {
  return {
    [LIST]: proposals([ACTION, param(), ALLOCATION]),
    "/api/v1/review/inbox": INBOX,
    "/api/v1/skills": SKILLS,
    "/api/v1/skills/agent.theme_analyst/versions": VERSIONS,
    "/api/v1/skill-versions/sv-4": detail(),
    ...extra,
  };
}

const dialogOf = (name: RegExp) => screen.findByRole("dialog", { name });
const cardOf = (id: string) =>
  waitFor(() => {
    const node = document.querySelector<HTMLElement>(`[data-proposal="${id}"]`);
    expect(node).not.toBeNull();
    return node!;
  });

describe("skill versions", () => {
  it("lists the staged version and opens its page; the inbox counts name each queue", async () => {
    stubApi(OWNER, api());
    const { router } = renderAt("/review?tab=skills");
    expect(await screen.findByRole("tab", { name: /^Skill versions\s*1$/ })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /^Parameters & allocation\s*2$/ })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Weekly review" })).toBeTruthy();
    const link = await screen.findByRole("link", { name: "Open agent.theme_analyst v4" });
    expect(document.querySelector('[data-staged="sv-4"]')!.textContent).toContain("Never measured");
    fireEvent.click(link);
    await waitFor(() => expect(router.state.location.pathname).toBe("/review/skill-versions/sv-4"));
    expect(await screen.findByRole("heading", { level: 1, name: /agent\.theme_analyst v4/ })).toBeTruthy();
    // The nav counts what waits, staged versions included.
    for (const nav of screen.getAllByRole("navigation", { name: "Main" }).slice(0, 1)) expect(await within(nav).findByRole("link", { name: /Review, \d+ waiting/ })).toBeTruthy();
  });

  it("shows the diff and the reviewer's words as inert text: no link, direction isolated", async () => {
    stubApi(OWNER, api());
    const { container } = renderAt("/review/skill-versions/sv-4");
    const diff = await screen.findByRole("region", { name: "Changes of agent.theme_analyst v4" });
    const added = diff.querySelector('[data-diff="add"]')!;
    expect(added.textContent).toContain("+");
    expect(added.textContent).toContain("added:");
    expect(added.textContent).toContain("www.evil.example.test");
    expect(added.querySelector("bdi")!.textContent).toContain(RLO);
    expect(diff.querySelector('[data-diff="del"]')!.textContent).toContain("removed:");
    // A one-character change and a hidden character inside a long line are marked as changed.
    const marked = [...diff.querySelectorAll('[data-diff="add"] [data-changed]')].map((node) => node.textContent);
    expect(marked).toEqual(["[changed: 6]", "[changed: ⟨U+0435⟩]", "[changed: ·]"]);
    expect(container.querySelector("#page a[href*='javascript'], #page a[href*='evil']")).toBeNull();
    expect(container.querySelectorAll("a[href*='evil'], a[href^='javascript']")).toHaveLength(0);
    expect(screen.getByText(/written by the weekly reviewer model\. They are shown as plain text/)).toBeTruthy();
    const words = screen.getByRole("region", { name: "The reviewer's words" });
    expect(words.querySelector("bdi")!.textContent).toContain("Brier 0.271 over 77 calls.");
    expect(screen.getByText(/the Brier of the first 20 scored calls/)).toBeTruthy();
  });

  it("activates only with the unevaluated tick, sending the version in force the dialog opened on", async () => {
    const sent = stubApi(OWNER, api({ "/api/v1/skill-versions/sv-4/activate": RESULT }));
    renderAt("/review/skill-versions/sv-4");
    fireEvent.click(await screen.findByRole("button", { name: "Review and activate" }));
    const dialog = await dialogOf(/Activate agent\.theme_analyst v4/);
    expect(dialog.textContent).toContain("theme.analyst reads agent.theme_analyst v4 instead of v3 from its next call.");
    expect(dialog.textContent).toContain("To undo, open v3 from the skill's versions and activate it");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Try the draft" } });
    const confirm = within(dialog).getByRole("button", { name: "Activate version" });
    expect(confirm).toHaveProperty("disabled", true); // not ticked yet
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /without a measured comparison/ }));
    expect(confirm).toHaveProperty("disabled", false);
    fireEvent.click(confirm);
    await waitFor(() => expect(posts(sent, "/api/v1/skill-versions/sv-4/activate")).toHaveLength(1));
    const request = posts(sent, "/api/v1/skill-versions/sv-4/activate")[0]!;
    expect(request.body).toEqual({ reason: "Try the draft", expected_active_id: "sv-1", unevaluated_ack: true });
    expect(request.headers["Idempotency-Key"]).toBeTruthy();
    expect(await screen.findByText(/agent\.theme_analyst v4 is in force\. agent\.theme_analyst: activated v4\. Audit entry 501\./)).toBeTruthy();
  });

  it("blocks the submit when another version goes into force while the dialog is open", async () => {
    let active = ACTIVE;
    const sent = stubApi(OWNER, api({ "/api/v1/skill-versions/sv-4": () => detail({ active }) }));
    const { queryClient } = renderAt("/review/skill-versions/sv-4");
    fireEvent.click(await screen.findByRole("button", { name: "Review and activate" }));
    const dialog = await dialogOf(/Activate agent\.theme_analyst v4/);
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Try it" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /without a measured comparison/ }));
    active = { ...ACTIVE, id: "sv-9", version: 9 };
    await queryClient.invalidateQueries({ queryKey: keys.skills });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("v9 is in force now, not v3");
    expect(within(dialog).getByRole("button", { name: "Activate version" })).toHaveProperty("disabled", true);
    expect(posts(sent, "/api/v1/skill-versions/sv-4/activate")).toHaveLength(0);
  });

  it("rolls a retired version back through the same dialog, without the tick", async () => {
    const retired = detail({ id: "sv-2", version: 2, status: "retired", model_written: false, origin: "seed pack (owner-curated)", needs_unevaluated_ack: false, evaluation: { ...detail().evaluation, origin: "seed pack (owner-curated)", model: { problem: "", change: "", expected_effect: "", rationale: "" }, evaluated: null } });
    const sent = stubApi(OWNER, api({ "/api/v1/skill-versions/sv-2": retired, "/api/v1/skill-versions/sv-2/activate": RESULT }));
    renderAt("/review/skill-versions/sv-2");
    fireEvent.click(await screen.findByRole("button", { name: "Activate (roll back)" }));
    const dialog = await dialogOf(/Roll back agent\.theme_analyst to v2/);
    expect(within(dialog).queryByRole("checkbox")).toBeNull();
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Back to v2" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Roll back" }));
    await waitFor(() => expect(posts(sent, "/api/v1/skill-versions/sv-2/activate")).toHaveLength(1));
    expect(posts(sent, "/api/v1/skill-versions/sv-2/activate")[0]!.body).toEqual({ reason: "Back to v2", expected_active_id: "sv-1", unevaluated_ack: false });
  });

  it("rejects with a reason, and a version the policy refuses cannot be activated", async () => {
    const sent = stubApi(OWNER, api({ "/api/v1/skill-versions/sv-4/reject": { ...RESULT, audit_id: 502, detail: "rejected" } }));
    renderAt("/review/skill-versions/sv-4");
    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await dialogOf(/Reject agent\.theme_analyst v4/);
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Not now" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reject version" }));
    await waitFor(() => expect(posts(sent, "/api/v1/skill-versions/sv-4/reject")).toHaveLength(1));
    expect(posts(sent, "/api/v1/skill-versions/sv-4/reject")[0]!.body).toEqual({ reason: "Not now" });
  });

  it("says why a refused draft cannot go into force and disables Activate", async () => {
    stubApi(OWNER, api({ "/api/v1/skill-versions/sv-4": detail({ can_activate: false, why_not: "1 protected line(s) of the active version are changed or removed", problems: ["1 protected line(s)"] }) }));
    renderAt("/review/skill-versions/sv-4");
    expect(await screen.findByText(/It cannot go into force: 1 protected line/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Review and activate" })).toHaveProperty("disabled", true);
  });

  it("shows the trial line of a version the owner put into force, and how many calls notes steered", async () => {
    const trial = { agent: "theme.analyst", started_at: STAMP, scored: 12, open: 1, brier: 0.231, hit_rate: 0.58, previous_version: 3, previous_scored: 40, previous_brier: 0.244, previous_hit_rate: 0.55, judge_after: 20, previous_last: 40, ready: false, steered: 3, diff: -0.013, ci90: [-0.05, 0.03], paired: false, line: "12 scored since activation: Brier 0.231 vs 0.244 for v3 over its last 40 (judge after 20)." };
    stubApi(OWNER, api({ "/api/v1/skill-versions/sv-4": detail({ status: "active", promoted_by: "u-owner", promoted_at: STAMP, active: { ...ACTIVE, id: "sv-4", version: 4 }, needs_unevaluated_ack: false, trial }) }));
    renderAt("/review/skill-versions/sv-4");
    const block = await screen.findByRole("region", { name: "Trial" });
    expect(block.textContent).toContain("12 scored since activation: Brier 0.231 vs 0.244 for v3 over its last 40 (judge after 20).");
    expect(block.textContent).toContain("3 of its scored calls were made with owner notes in the prompt");
    expect(screen.queryByRole("button", { name: "Review and activate" })).toBeNull();
  });

  it("is the owner's: a family member sees no version page and no review tabs", async () => {
    stubApi(FAMILY, api());
    renderAt("/review/skill-versions/sv-4");
    expect(await screen.findByText("Skill versions are the owner's")).toBeTruthy();
  });
});

describe("parameters and allocation", () => {
  it("keeps the Waiting tab to chat's action proposals", async () => {
    stubApi(OWNER, api());
    renderAt("/review");
    const queue = await screen.findByRole("region", { name: "Action proposals" });
    await waitFor(() => expect([...queue.querySelectorAll("[data-proposal]")].map((card) => card.getAttribute("data-proposal"))).toEqual(["pr-1"]));
  });

  it("shows a parameter proposal with its range, backtest and untrusted words", async () => {
    stubApi(OWNER, api());
    renderAt("/review?tab=tuning");
    const card = await waitFor(() => {
      const node = document.querySelector<HTMLElement>('[data-proposal="pp-1"]');
      expect(node).not.toBeNull();
      return node!;
    });
    expect(card.textContent).toContain("252 → 189");
    expect(card.textContent).toContain("126 to 252 (whole numbers), from momentum-us-india.md §2");
    const table = within(card).getByRole("table", { name: /Backtest of momentum_us lookback_days/ });
    expect(within(table).getByRole("rowheader", { name: /Earlier half/ })).toBeTruthy();
    expect(table.textContent).toContain("proposed worse, beyond the noise margin (noise ±1.41 Sharpe)");
    expect(table.textContent).toContain("+5.10");
    expect(card.textContent).toContain("Verdict: better on the earlier half, worse on the later half");
    expect(card.textContent).toContain("Not evidence");
    expect(within(card).getByRole("region", { name: "The reviewer's words" }).querySelector("bdi")!.textContent).toContain(RLO);
    expect(card.querySelector("a[href*='evil'], a[href^='javascript']")).toBeNull();
  });

  it("accepts with the value in force captured when the dialog opened", async () => {
    const sent = stubApi(OWNER, api({ "/api/v1/proposals/pp-1/accept": { ...RESULT, audit_id: 610, detail: "proposal accepted: momentum_us: lookback_days 252 -> 189" } }));
    renderAt("/review?tab=tuning");
    const card = await cardOf("pp-1");
    fireEvent.click(within(card).getByRole("button", { name: "Review and accept" }));
    const dialog = await dialogOf(/Set momentum_us lookback_days to 189/);
    expect(dialog.textContent).toContain("momentum_us runs with lookback_days = 189 instead of 252 from its next run");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Apply it" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply parameter" }));
    await waitFor(() => expect(posts(sent, "/api/v1/proposals/pp-1/accept")).toHaveLength(1));
    const request = posts(sent, "/api/v1/proposals/pp-1/accept")[0]!;
    expect(request.body).toEqual({ reason: "Apply it", expected: { value: 252 } });
    expect(request.headers["Idempotency-Key"]).toBeTruthy();
  });

  it("blocks a stale parameter proposal, and one that goes stale while its dialog is open", async () => {
    let stale = false;
    const sent = stubApi(OWNER, api({ [LIST]: () => proposals([param(stale ? { stale: true, stale_detail: "the state it was drafted against has changed (value: 252 -> 200)" } : {})]) }));
    const { queryClient } = renderAt("/review?tab=tuning");
    const card = await cardOf("pp-1");
    fireEvent.click(within(card).getByRole("button", { name: "Review and accept" }));
    const dialog = await dialogOf(/Set momentum_us lookback_days to 189/);
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "Apply it" } });
    stale = true;
    await queryClient.invalidateQueries({ queryKey: keys.proposals });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("value: 252 -> 200");
    expect(within(dialog).getByRole("button", { name: "Apply parameter" })).toHaveProperty("disabled", true);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(within(card).getByRole("button", { name: "Review and accept" })).toHaveProperty("disabled", true));
    expect(card.textContent).toContain("Stale: accepting it is refused");
    expect(posts(sent, "/api/v1/proposals/pp-1/accept")).toHaveLength(0);
  });

  it("shows an allocation proposal with the allocator's figures and the reviewer named", async () => {
    stubApi(OWNER, api());
    renderAt("/review?tab=tuning");
    const card = await waitFor(() => {
      const node = document.querySelector<HTMLElement>('[data-proposal="pa-1"]');
      expect(node).not.toBeNull();
      return node!;
    });
    const figures = within(card).getByRole("region", { name: "The allocator's figures" });
    expect(figures.textContent).toContain("The allocator's own formula says decrease");
    expect(figures.textContent).toContain("Closed trades25");
    // The card agrees with the accept dialog and the server: the bucket is sized from the new
    // base plus the live tilt on every run (risk/allocation.py target_report).
    expect(figures.textContent).toContain("Once accepted, the new target counts at once; the allocator may still move it a little up or down by results.");
    expect(figures.textContent).toContain("With today's tilt that is about 24.5% in force, an estimate.");
    expect(figures.textContent).toContain("In force after accepting, estimated24.5%");
    expect(figures.textContent).not.toContain("share in force afterwards");
    expect(figures.textContent).not.toContain("Effective after accepting");
    expect(card.textContent).toContain("The weekly reviewer's reason (model-written)");
    expect(card.textContent).toContain("by the weekly review");
    expect(within(card).getByRole("button", { name: "Review and confirm" })).toHaveProperty("disabled", false);
  });
});

describe("review round on this model (M3-M5 re-review)", () => {
  it("accepts an allocation proposal through a dialog that says the same as the card, and the toast carries the server's note", async () => {
    const note = "targets now sum to 80.4% against 80.0% outside the reserve, so every bucket is scaled down pro rata";
    const sent = stubApi(OWNER, api({ "/api/v1/proposals/pa-1/accept": { ...RESULT, audit_id: 9, detail: `proposal accepted: call_follower: target 30% -> 27.5%; ${note}` } }));
    renderAt("/review?tab=tuning");
    const card = await cardOf("pa-1");
    fireEvent.click(within(card).getByRole("button", { name: "Review and confirm" }));
    const dialog = await dialogOf(/Set the allocation target of call_follower to 27.5%/);
    expect(dialog.textContent).toContain("The allocator may still move what the strategy can use a little up or down from it, by its results.");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Reason" }), { target: { value: "The formula's number" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Set target" }));
    await waitFor(() => expect(posts(sent, "/api/v1/proposals/pa-1/accept")).toHaveLength(1));
    expect(posts(sent, "/api/v1/proposals/pa-1/accept")[0]!.body).toEqual({ reason: "The formula's number" });
    const toast = await screen.findByText(/Audit entry 9\./);
    expect(toast.textContent).toContain("Accepted: Set the allocation target of");
    expect(toast.textContent).toContain(`The server said: call_follower: target 30% -> 27.5%; ${note}. Audit entry 9.`);
  });

  it("shows a parameter proposal's change from the request that would run, and offers no accept when the review detail says otherwise", async () => {
    // The request (what accepting applies) sets 126; the review detail beside it describes 189.
    const divergent = param({ summary: "Set momentum_us lookback_days to 126", request: { method: "CONFIG", path: "/api/v1/strategies/momentum_us/config", body: { key: "lookback_days", value: 126 } } });
    const sent = stubApi(OWNER, api({ [LIST]: proposals([divergent]) }));
    renderAt("/review?tab=tuning");
    const card = await cardOf("pp-1");
    expect(card.textContent).toContain("252 → 126");
    expect(card.textContent).not.toContain("252 → 189");
    const mismatch = card.querySelector("[data-mismatch]")!;
    expect(mismatch.textContent).toContain("The review detail stored with this proposal does not match the request it would run: the detail is for momentum_us lookback_days = 189, the request sets momentum_us lookback_days = 126.");
    expect(within(card).getByRole("button", { name: "Review and accept" })).toHaveProperty("disabled", true);
    expect(within(card).getByRole("button", { name: "Reject" })).toHaveProperty("disabled", false);
    expect(posts(sent, "/api/v1/proposals/pp-1/accept")).toHaveLength(0);
  });

  it("names the request's strategy, key and value in the parameter dialog, and no mismatch on a consistent row", async () => {
    stubApi(OWNER, api());
    renderAt("/review?tab=tuning");
    const card = await cardOf("pp-1");
    expect(card.querySelector("[data-mismatch]")).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Review and accept" }));
    const dialog = await dialogOf(/Set momentum_us lookback_days to 189/);
    expect(dialog.textContent).toContain("momentum_us runs with lookback_days = 189 instead of 252 from its next run");
  });

  it("keeps a parameter dialog open, with the typed reason, when the proposal is decided elsewhere", async () => {
    let decided = false;
    const sent = stubApi(OWNER, api({ [LIST]: () => proposals([decided ? param({ status: "rejected", decided_at: STAMP, decision_reason: "No" }) : param()]) }));
    const { queryClient } = renderAt("/review?tab=tuning");
    const card = await cardOf("pp-1");
    fireEvent.click(within(card).getByRole("button", { name: "Review and accept" }));
    const dialog = await dialogOf(/Set momentum_us lookback_days to 189/);
    const reason = within(dialog).getByRole<HTMLTextAreaElement>("textbox", { name: "Reason" });
    fireEvent.change(reason, { target: { value: "Apply it" } });
    decided = true;
    await queryClient.invalidateQueries({ queryKey: keys.proposals });
    expect((await within(dialog).findByRole("alert")).textContent).toContain("This proposal is now rejected.");
    expect(reason.value).toBe("Apply it");
    expect(within(dialog).getByRole("button", { name: "Apply parameter" })).toHaveProperty("disabled", true);
    expect(posts(sent, "/api/v1/proposals/pp-1/accept")).toHaveLength(0);
  });

  it("says none, not `not set`, for a backtest side with no trade count", async () => {
    const base = param();
    const windows = base.review!.evaluation!.windows!.map((window, index) => (index === 0 ? { ...window, proposed: { ...window.proposed!, trades: null } } : window));
    stubApi(OWNER, api({ [LIST]: proposals([{ ...base, review: { ...base.review!, evaluation: { ...base.review!.evaluation!, windows } } }]) }));
    renderAt("/review?tab=tuning");
    const table = within(await cardOf("pp-1")).getByRole("table", { name: /Backtest of momentum_us lookback_days/ });
    const row = within(table).getAllByRole("row")[2]!;
    expect(row.textContent).toContain("proposed, 189");
    expect(row.textContent).toContain("none");
    expect(table.textContent).not.toContain("not set");
  });
});

describe("the weekly review panel", () => {
  const RUNS: ReviewRunsOut = {
    schedule: "0 6 * * 6",
    next_run: "2026-12-26T06:00:00Z",
    items: [
      { run_id: "run-2", trigger: "manual", status: "succeeded", dry_run: true, started_at: STAMP, finished_at: STAMP, model: "claude-haiku-5-5", tokens_in: 17000, tokens_out: 2100, cost_usd: 0.0028, estimate_usd: 0.0114, summary: `Two drafts. ${HOSTILE}`, would: { skill_versions: 1, params: 1, allocations: 0 }, refused: [{ area: "param", target: "momentum_us.top_n", why: "momentum_us.top_n is not a parameter the review may change" }, { area: "skill", target: `agent.chat${RLO}tahc`, why: `not offered this week: ${HOSTILE}` }], left_out: ["agent.macro_event: 0 scored calls"] },
      { run_id: "run-1", trigger: "schedule", status: "failed", dry_run: false, started_at: "2026-12-12T06:00:00Z", summary: "", error: "weekly review model call failed: truncated" },
    ],
  };

  it("lists runs with cost, what they would have drafted, refusals and the schedule", async () => {
    stubApi(OWNER, api({ "/api/v1/review/runs?limit=20": RUNS }));
    renderAt("/review?tab=runs");
    const panel = await screen.findByRole("region", { name: "Weekly review runs" });
    await waitFor(() => expect(panel.querySelector('[data-run="run-2"]')).not.toBeNull());
    expect(panel.textContent).toContain("Saturdays at 06:00 UTC");
    expect(panel.textContent).toContain("next Dec 26, 2026");
    const run = panel.querySelector<HTMLElement>('[data-run="run-2"]')!;
    expect(run.textContent).toContain("Practice run, nothing written. It would have drafted 1 skill version(s), 1 parameter, 0 allocation proposal(s).");
    // The cost is in view; what it was made of is one click away.
    fireEvent.click(within(run).getByRole("button", { name: "Cost $0.0028" }));
    expect(run.textContent).toContain("at most $0.0114");
    const refusals = within(run).getByRole("list", { name: "Refused drafts" });
    expect(refusals.textContent).toContain("momentum_us.top_n is not a parameter");
    // A refusal can quote what the model named: its target and reason are isolated text.
    const hostile = refusals.querySelectorAll("li")[1]!;
    expect([...hostile.querySelectorAll("bdi")].map((node) => node.textContent)).toEqual([`agent.chat${RLO}tahc`, `not offered this week: ${HOSTILE}`]);
    expect(refusals.querySelector("a")).toBeNull();
    expect(run.querySelector("bdi")!.textContent).toContain(RLO);
    expect(panel.querySelector('[data-run="run-1"]')!.textContent).toContain("weekly review model call failed");
    // The error can quote the model's reply: isolated text too.
    expect(panel.querySelector('[data-run="run-1"] [role="note"] bdi')!.textContent).toContain("weekly review model call failed");
  });
});

describe("the scoreboard by skill version", () => {
  const board = (by: ScoreboardOut["by"]): ScoreboardOut => ({
    by,
    as_of: STAMP,
    since: null,
    market: null,
    reference_brier: 0.25,
    reference_note: "",
    rows:
      by === "skill_version"
        ? [
            { ...scoreRow(), key: "agent.theme_analyst v1", brier: 0.2, skill_version: { ...ACTIVE, id: "sv-0", version: 1, status: "retired" }, agent: "theme.analyst" },
            { ...scoreRow(), key: "agent.stock_ideas v1", brier: 0.21, skill_version: { ...ACTIVE, id: "sv-p", skill: "agent.stock_ideas", version: 1 }, agent: "agent.stock_ideas" },
            { ...scoreRow(), key: "agent.theme_analyst v3", brier: 0.27, skill_version: ACTIVE, agent: "theme.analyst" },
          ]
        : [scoreRow()],
    delayed_until: null,
    notes: [],
    steered: "all",
  });

  it("is offered to the owner and shows the version and its agent", async () => {
    const sent = stubApi(OWNER, { "/api/v1/scoreboard?by=skill_version": board("skill_version"), "/api/v1/scoreboard*": board("agent"), "/api/v1/predictions*": { items: [], next_cursor: null, delayed_until: null } });
    renderAt("/calls?by=skill_version");
    const table = await screen.findByRole("table", { name: "Scoreboard" });
    await waitFor(() => expect(within(table).getByText("agent.theme_analyst v3")).toBeTruthy());
    expect(table.textContent).toContain("in force");
    expect(table.textContent).toContain("calls of theme.analyst");
    expect(within(table).getByRole("columnheader", { name: "Skill version" })).toBeTruthy();
    expect(within(table).queryByRole("button", { name: /Show the calibration/ })).toBeNull();
    // Grouped by skill, newest version first; per-agent columns are not shown.
    expect([...table.querySelectorAll("tbody tr[data-row]")].map((row) => row.getAttribute("data-row"))).toEqual(["agent.stock_ideas v1", "agent.theme_analyst v3", "agent.theme_analyst v1"]);
    expect(within(table).queryByRole("columnheader", { name: "Against its baseline, paired" })).toBeNull();
    expect(within(table).queryByRole("columnheader", { name: "Evidence" })).toBeNull();
    expect(sent.some((request) => request.path === "/api/v1/scoreboard?by=skill_version")).toBe(true);
    expect(screen.getByRole("button", { name: "By skill version" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("is absent for anyone else, who reads by agent even from a pasted address", async () => {
    const sent = stubApi(FAMILY, { "/api/v1/scoreboard*": board("agent"), "/api/v1/predictions*": { items: [], next_cursor: null, delayed_until: null } });
    renderAt("/calls?by=skill_version");
    await screen.findByRole("table", { name: "Scoreboard" });
    expect(screen.queryByRole("button", { name: "By skill version" })).toBeNull();
    expect(sent.some((request) => request.path.includes("by=skill_version"))).toBe(false);
  });
});

describe("the Config tab", () => {
  const STRATEGY: StrategyDetail = {
    key: "momentum_us",
    name: "US momentum",
    family: "quant",
    markets: ["US"],
    status: "paper",
    is_custom: false,
    allocation: null,
    pnl: { realized: usd("1.00"), unrealized: usd("2.00"), fees: usd("0.10"), total: usd("3.00"), return_on_bucket_pct: 0.1 },
    day_pnl: usd("0.10"),
    positions_open: 5,
    pending_orders: 0,
    last_decision: null,
    next_run: null,
    evidence: { scored_calls: 0, open_calls: 0, hit_rate: null, brier: null, paper_trades: 10, closed_lots: 2, first_trade_at: null, backtests: 3 },
    controls: { can_pause: true, can_resume: false, can_flatten: true, pending_buys: 0, pending_sells: 0, paused_from: null, resume_blocked: null },
    flags: [],
    spec_available: false,
  };
  const CONFIG = { key: "momentum_us", config: { lookback_days: 252 }, history: [] };
  const strategyApi = { "/api/v1/strategies/momentum_us": STRATEGY, "/api/v1/strategies/momentum_us/config": CONFIG, [OPEN_LIST]: proposals([param(), ALLOCATION]) };

  it("lists the review's pending parameter changes for this strategy, with a way to Review", async () => {
    stubApi(OWNER, strategyApi);
    renderAt("/strategies/momentum_us?tab=config");
    const pending = await screen.findByRole("region", { name: "Proposed changes waiting in Review" });
    expect(pending.querySelector('[data-pending="pp-1"]')!.textContent).toContain("lookback_days: 252 → 189");
    expect(pending.textContent).toContain("looks fitted to the past");
    expect(within(pending).getByRole("link", { name: /Parameters & allocation/ }).getAttribute("href")).toBe("/review?tab=tuning");
  });

  it("reads the waiting proposals on their own, not the newest-200 list of every state", async () => {
    // The newest-200 list holds only decided rows; the waiting one is in the open list.
    const sent = stubApi(OWNER, { ...strategyApi, [LIST]: proposals([param({ id: "pp-old", status: "rejected" })]) });
    renderAt("/strategies/momentum_us?tab=config");
    const pending = await screen.findByRole("region", { name: "Proposed changes waiting in Review" });
    expect(pending.querySelector('[data-pending="pp-1"]')).not.toBeNull();
    expect(pending.querySelector('[data-pending="pp-old"]')).toBeNull();
    expect(sent.some((request) => request.path === OPEN_LIST)).toBe(true);
  });

  it("shows nothing of it to anyone else", async () => {
    stubApi(FAMILY, strategyApi);
    renderAt("/strategies/momentum_us?tab=config");
    await screen.findByText("Current values");
    expect(screen.queryByRole("region", { name: "Proposed changes waiting in Review" })).toBeNull();
  });
});

describe("review proposals after the server fixes", () => {
  it("shows why an allocation proposal went stale, turns accept off, and lists what earlier proposals already moved", async () => {
    const stale = { ...ALLOCATION, stale: true, stale_detail: "the evidence it rests on has moved (closed_trades: 25 -> 31)", review: { ...ALLOCATION.review!, figures: { ...ALLOCATION.review!.figures, granted_pts: -1.5, step_pts: -2.5, registers_calls: false } } };
    stubApi(OWNER, api({ [LIST]: proposals([stale]) }));
    renderAt("/review?tab=tuning");
    const card = await cardOf("pa-1");
    expect(card.textContent).toContain("Stale: accepting it is refused because the evidence it rests on has moved (closed_trades: 25 -> 31). Reject it and ask again.");
    expect(within(card).getByRole("button", { name: "Review and confirm" })).toHaveProperty("disabled", true);
    expect(within(card).getByRole("button", { name: "Reject" })).toHaveProperty("disabled", false);
    const figures = within(card).getByRole("region", { name: "The allocator's figures" });
    expect(figures.textContent).toContain("Already moved by accepted proposals\u22121.50 points");
    expect(figures.textContent).toContain("This proposal moves the target by\u22122.50 points");
    expect(figures.textContent).toContain("Registers callsno, so its accuracy is not counted");
  });

  it("shows the server's reason on a parameter card the server marks stale, with accept off", async () => {
    stubApi(OWNER, api({ [LIST]: proposals([param({ stale: true, stale_detail: "inconsistent proposal: its review detail does not match its request" })]) }));
    renderAt("/review?tab=tuning");
    const card = await cardOf("pp-1");
    expect(card.textContent).toContain("Inconsistent");
    expect(within(card).getByRole("button", { name: "Review and accept" })).toHaveProperty("disabled", true);
    expect(card.textContent).toContain("This proposal no longer matches what it would do; dismiss it and ask again.");
  });
});
