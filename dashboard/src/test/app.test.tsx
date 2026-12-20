import { QueryClient } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { setViewAs } from "../api/client";
import type { DeskSummary, Me, StrategyRow } from "../api/types";
import { createAppRouter } from "../router";

// The whole app in jsdom against canned /api/v1 answers: shell, routing, Desk, access rules.

const owner = { id: "u-owner", email: "owner@example.test", display_name: "Owner", role: "owner", is_active: true };
const guest = { id: "u-guest", email: "guest@example.test", display_name: "Guest Person", role: "family", is_active: true };

const ME: Me = {
  user: owner,
  is_admin: true,
  plan: "owner",
  sections: ["performance", "portfolio", "positions", "calls", "themes", "news", "reports"],
  report_kinds: ["*"],
  capabilities: { chat: { enabled: true, limits: {} } },
  hide_amounts: false,
  viewing_as: null,
  base_currency: "USD",
  execution_mode: "paper",
  memory: false,
};

const usd = (amount: string | null) => ({ amount, currency: "USD" });

const SUMMARY: DeskSummary = {
  as_of: "2026-12-20T03:00:00Z",
  portfolio: "paper-main",
  base_currency: "USD",
  equity: usd("98775.22"),
  cash: usd("84883.12"),
  reserve: usd("20000.00"),
  initial_capital: usd("100000.00"),
  day_pnl: usd("-3.25"),
  day_pnl_pct: -0.01,
  total_pnl: usd("-1224.78"),
  total_return_pct: -1.22,
  deployed_pct: 14.06,
  reserve_pct: 20.25,
  positions_open: 19,
  calls_open: 191,
  strategies_trading: 9,
  benchmark: { symbol: "SPY", return_pct: -5.97, since: "2026-09-21T04:00:00Z" },
  notes: ["One position is carried at cost: no FX bar today"],
};

const STRATEGIES: StrategyRow[] = [
  {
    key: "call_follower",
    name: "Call follower (learning mode): one small paper position per scored call",
    family: "ai",
    markets: ["US", "NSE"],
    status: "paper",
    target_pct: 30,
    min_pct: 0,
    max_pct: 60,
    used_pct: 7.21,
    exposure: usd("7124.11"),
    total_pnl: usd("431.26"),
    return_on_bucket_pct: 1.44,
    positions_open: 7,
    pending_orders: 2,
    last_decision: { id: "d1", at: "2026-12-20T02:15:00Z", action: "buy", symbol: "INDA", status: "rejected", failed_checks: ["stale_data"] },
    calls: { agent: "index_calls", scored: 25, hit_rate: 0.64, brier: 0.22 },
    flags: [],
    day_pnl: usd("-3.25"),
    sparkline: [-0.1, 0.4, 1.44],
    next_run: "2099-01-01T21:30:00Z",
  },
];

interface Canned {
  me: Me;
  summary: DeskSummary;
  status?: Record<string, number>;
}

let canned: Canned;
const requests: { path: string; viewAs: string | null }[] = [];

function answer(path: string): unknown {
  if (path === "/api/v1/me") return canned.me;
  if (path === "/api/v1/markets/sessions") {
    return [
      { market: "BSE", label: "BSE India", open: false, next_open: "2099-01-01T03:45:00Z", next_close: null, note: null, error: null },
      { market: "CRYPTO", label: "Crypto (24x7)", open: true, next_open: null, next_close: "2099-01-01T00:00:00Z", note: null, error: null },
      { market: "US", label: "NYSE/NASDAQ regular session", open: false, next_open: "2099-01-01T14:30:00Z", next_close: null, note: null, error: null },
    ];
  }
  if (path === "/api/v1/desk/summary") return canned.summary;
  if (path === "/api/v1/desk/attention") return [];
  if (path === "/api/v1/desk/timeline") return [];
  if (path === "/api/v1/strategies") return STRATEGIES;
  if (path === "/api/v1/ops/health") {
    return {
      version: "0.1.0",
      database: "up",
      worker: { healthy: true, heartbeat_at: "2026-12-20T02:59:45Z", age_seconds: 31, problems: [] },
      llm: { today_usd: 0.07, budget_usd: 3, hard_stop: true },
      running: [],
    };
  }
  if (path.startsWith("/api/v1/activity?")) return { items: [], next_cursor: "c0" };
  return undefined;
}

beforeEach(() => {
  canned = { me: ME, summary: SUMMARY };
  requests.length = 0;
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const headers = (init?.headers ?? {}) as Record<string, string>;
    requests.push({ path: url, viewAs: headers["X-Sova-View-As"] ?? null });
    const status = canned.status?.[url];
    const body = status ? { detail: "refused" } : answer(url);
    if (body === undefined) return new Response("{}", { status: 404 }); // includes the stream: the feed falls back to polling
    return new Response(JSON.stringify(body), { status: status ?? 200, headers: { "Content-Type": "application/json" } });
  });
});

function renderApp(path = "/") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<App router={createAppRouter(createMemoryHistory({ initialEntries: [path] }))} queryClient={queryClient} />);
}

describe("the Desk for the owner", () => {
  it("shows the summary, the strategy board led by the name, and honest empty panels", async () => {
    renderApp();
    const board = await screen.findByRole("table", { name: "Strategies" });
    expect(within(board).getByText("Call follower")).toBeTruthy();
    expect(within(board).getByText("call_follower")).toBeTruthy();
    expect(within(board).getByText("▲ +$431.26")).toBeTruthy();
    expect(within(board).getByText("refused: stale data")).toBeTruthy();
    fireEvent.click(within(board).getByRole("button", { name: "Show strategy details" }));
    expect(within(board).getByText("16 of 25 came true")).toBeTruthy();
    expect(within(board).getByRole("img", { name: /better than guessing.*Brier score 0\.220/ })).toBeTruthy();

    const summary = screen.getByRole("region", { name: "Book summary" });
    expect(within(summary).getByText("$98,775")).toBeTruthy();
    expect(within(summary).getByText("▼ \u22121.22%")).toBeTruthy();
    expect(within(summary).getByText("One position is carried at cost: no FX bar today")).toBeTruthy();

    expect(await screen.findByText("Nothing needs you")).toBeTruthy();
    expect(await screen.findByText("Nothing is running")).toBeTruthy();
    expect(screen.getByText("Paper")).toBeTruthy();
  });

  it("says how many markets are open, and lists them US first with the next change of each", async () => {
    renderApp();
    fireEvent.pointerDown(await screen.findByRole("button", { name: /^Market hours: \d+ of 3 markets open$/ }), { button: 0, ctrlKey: false });
    const list = await screen.findByRole("list", { name: "Market sessions" });
    const items = within(list).getAllByRole("listitem").map((item) => item.textContent ?? "");
    expect(items).toHaveLength(3);
    expect(items[0]).toMatch(/^closedUSopens in /);
    expect(items[1]).toMatch(/^openCryptoalways open/);
  });

  it("shows today's move, the trend and the next run on the board, and a row opens the strategy page", async () => {
    renderApp();
    const board = await screen.findByRole("table", { name: "Strategies" });
    expect(within(board).getByText("▼ \u2212$3.25")).toBeTruthy();
    expect(within(board).getByRole("img", { name: /Cumulative return on the bucket, 3 days/ })).toBeTruthy();
    fireEvent.click(within(board).getByRole("button", { name: "Show strategy details" }));
    expect(within(board).getByText(/^in \d+d/)).toBeTruthy();
    fireEvent.click(within(board).getByText("call_follower"));
    // The canned API has no /strategies/call_follower, so the page says so instead of a drawer.
    expect(await screen.findByText("There is no strategy called call_follower")).toBeTruthy();
  });

  it("keeps the owner's base target on the board and names the adjusted figure only when it differs", async () => {
    renderApp();
    const board = await screen.findByRole("table", { name: "Strategies" });
    // No `effective_pct` in the canned row: the target stands alone.
    expect(within(board).getByRole("img", { name: "7.2% of the book is invested. Target 30%, limits 0% to 60%" })).toBeTruthy();
    fireEvent.click(within(board).getByRole("button", { name: "Show strategy details" }));
    expect(within(board).getByText("30%")).toBeTruthy();
    expect(board.querySelector("[data-effective]")).toBeNull();
    cleanup();
    STRATEGIES[0]!.effective_pct = 33.4;
    try {
      renderApp();
      const tilted = await screen.findByRole("table", { name: "Strategies" });
      fireEvent.click(within(tilted).getByRole("button", { name: "Show strategy details" }));
      expect(tilted.querySelector("[data-effective]")!.parentElement!.textContent).toBe("30% adjusted to 33.4%");
      expect(within(tilted).getByRole("img", { name: "7.2% of the book is invested. Target 30%, adjusted to 33.4% by the allocator, limits 0% to 60%" })).toBeTruthy();
      cleanup();
      // Equal to the target: nothing is added.
      STRATEGIES[0]!.effective_pct = 30;
      renderApp();
      const level = await screen.findByRole("table", { name: "Strategies" });
      fireEvent.click(within(level).getByRole("button", { name: "Show strategy details" }));
      expect(level.querySelector("[data-effective]")).toBeNull();
    } finally {
      delete STRATEGIES[0]!.effective_pct;
    }
  });

  it("lists every flag of a strategy in its details, past the two the row has room for", async () => {
    const before = STRATEGIES[0]!.flags;
    STRATEGIES[0]!.flags = ["stale_mark", "loss_limit", "no_bounds"];
    try {
      renderApp();
      const board = await screen.findByRole("table", { name: "Strategies" });
      expect(within(board).getByText("+1")).toBeTruthy();
      fireEvent.click(within(board).getByRole("button", { name: "Show strategy details" }));
      expect(within(board).getByText("Flags").nextElementSibling!.textContent).toMatch(/,.*,/);
    } finally {
      STRATEGIES[0]!.flags = before;
    }
  });

  it("opens Operations for the owner (its screens are tested in ops.test.tsx)", async () => {
    renderApp("/ops");
    expect(await screen.findByRole("heading", { name: "Operations", level: 1 })).toBeTruthy();
  });
});

describe("the command palette", () => {
  it("opens on Ctrl+K, filters as you type, and Enter goes to the page", async () => {
    renderApp();
    await screen.findByRole("table", { name: "Strategies" });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = await screen.findByRole("combobox", { name: "Search Sova" });
    const palette = screen.getByRole("dialog", { name: "Search and commands" });
    expect(within(palette).getByText("Operations")).toBeTruthy();

    fireEvent.change(input, { target: { value: ">review" } });
    await waitFor(() => expect(within(palette).queryByText("Operations")).toBeNull());
    expect(within(palette).getByText("Review")).toBeTruthy();

    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByRole("heading", { name: "Review", level: 1 })).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Search and commands" })).toBeNull();
  });

  it("offers a family member only their own pages", async () => {
    canned = { me: { ...ME, user: guest, is_admin: false, sections: ["performance"], capabilities: {} }, summary: SUMMARY };
    renderApp();
    await screen.findByRole("table", { name: "Strategies" });
    fireEvent.click(screen.getByRole("button", { name: "Search and commands" }));
    const palette = await screen.findByRole("dialog", { name: "Search and commands" });
    const options = (await within(palette).findAllByRole("option")).map((option) => option.textContent);
    // The map opens with `performance` alone: its market layer is market data (M6).
    expect(options).toEqual(["Desk", "Strategies", "Display settings", "Map", "Switch to day"]);
  });
});

describe("a family member", () => {
  const family: Me = { ...ME, user: guest, is_admin: false, plan: "family", sections: ["performance"], capabilities: {}, hide_amounts: true };

  it("sees only the destinations their sections unlock, no ops requests, and hidden amounts", async () => {
    canned = { me: family, summary: { ...SUMMARY, equity: usd(null), day_pnl: usd(null), reserve: usd(null), notes: [] } };
    renderApp();
    const summary = await screen.findByRole("region", { name: "Book summary" });
    expect(within(summary).getAllByText("amount hidden").length).toBeGreaterThan(0);
    expect(within(summary).getByText("▼ \u22121.22%")).toBeTruthy();

    const rail = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(rail).getAllByRole("link").map((link) => link.getAttribute("aria-label") ?? link.textContent)).toEqual([
      "Desk",
      "Strategies",
      "Settings",
    ]);
    expect(screen.queryByText("Now running")).toBeNull();
    expect(screen.queryByRole("button", { name: "Open chat" })).toBeNull();
    expect(requests.some((request) => request.path.includes("/ops/"))).toBe(false);
  });

  it("is told when the Desk is not part of their access", async () => {
    canned = { me: { ...family, sections: ["portfolio"] }, summary: SUMMARY };
    renderApp();
    expect(await screen.findByText("The Desk is not part of your access")).toBeTruthy();
    expect(requests.some((request) => request.path.includes("/desk/"))).toBe(false);
  });
});

describe("view as", () => {
  it("sends the header on every request, shows the banner, and Exit preview clears both", async () => {
    setViewAs(guest.id);
    canned = { me: { ...ME, viewing_as: guest }, summary: SUMMARY };
    renderApp();
    // The name sits in its own direction-isolated element, so the sentence is matched whole.
    const banner = (_: string, node: Element | null) => node?.textContent === "Previewing as Guest Person.";
    expect(await screen.findByText(banner)).toBeTruthy();
    expect(requests.length).toBeGreaterThan(0);
    expect(requests.every((request) => request.viewAs === guest.id)).toBe(true);

    canned = { me: ME, summary: SUMMARY };
    requests.length = 0;
    fireEvent.click(screen.getByRole("button", { name: "Exit preview" }));
    await waitFor(() => expect(screen.queryByText(banner)).toBeNull());
    expect(requests.length).toBeGreaterThan(0);
    expect(requests.every((request) => request.viewAs === null)).toBe(true);
  });
});

describe("when the API is down", () => {
  it("says so and how to start it", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("fetch failed");
    });
    renderApp();
    expect(await screen.findByText("The Sova API is not reachable")).toBeTruthy();
    expect(screen.getByText("sova gateway")).toBeTruthy();
  });

  it("asks for the token on a 401", async () => {
    canned = { me: ME, summary: SUMMARY, status: { "/api/v1/me": 401 } };
    renderApp();
    expect(await screen.findByText("The API needs a token")).toBeTruthy();
    expect(screen.getByLabelText("API token")).toBeTruthy();
  });
});
