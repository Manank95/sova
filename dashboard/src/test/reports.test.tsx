import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ReportIndex, ReportOut, SearchOut, ThemesOut } from "../api/types";
import { FAMILY, OWNER, renderAt, stubApi } from "./harness";
import { themeRow } from "./intelFixtures";

// Reports (M2), the palette's new destinations, and the Intelligence entry point.

const entry = (kind: string, date: string, patch: Partial<ReportOut> = {}) => ({ id: `${kind}/${date}`, kind, date, market: null, variant: null, title: `${kind} ${date}`, strategy: "long_term", size_bytes: 26_690, modified_at: "2026-12-20T03:10:00Z", too_large: false, ...patch });
const INDEX: ReportIndex = {
  kinds: [
    { kind: "long_term_screen", count: 2, latest_date: "2026-12-20", strategy: "long_term" },
    { kind: "stock_ideas", count: 1, latest_date: "2026-12-18", strategy: "stock_ideas" },
  ],
  items: [entry("long_term_screen", "2026-12-20"), entry("stock_ideas", "2026-12-18", { id: "stock_ideas/2026-12-18?market=US", market: "US", strategy: "stock_ideas", title: "Stock ideas - US session" }), entry("long_term_screen", "2026-12-13")],
};

const REPORT: ReportOut = {
  ...entry("long_term_screen", "2026-12-20", { title: "Long-term - weekly screen" }),
  markdown: `# Long-term - weekly screen

Screened **412** names. ![chart](https://img.example.test/chart.png)

| Symbol | Score | Why |
|---|---|---|
| ACMECORP.NS | 8.1 | Earnings quality |
| HDFCBANK.NS | 7.4 | Balance sheet |

<script>window.pwned = 1</script>
`,
  previous_date: "2026-12-13",
  next_date: null,
  changes: ["ACMECORP.NS enters the list", "TECHM.NS drops out: score fell <b>below</b> 6"],
  changes_from: "What changed this week",
};

describe("the reports index", () => {
  it("groups reports by kind, newest first, with market where a report has one and a link to the strategy", async () => {
    stubApi(OWNER, { "/api/v1/reports": INDEX });
    renderAt("/reports");
    const long_term = await screen.findByRole("list", { name: "Long term screen reports" });
    const links = within(long_term).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual(["/reports/long_term_screen/2026-12-20", "/reports/long_term_screen/2026-12-13"]);
    const picks = within(screen.getByRole("list", { name: "Stock ideas reports" })).getByRole("link");
    expect(picks.getAttribute("href")).toBe("/reports/stock_ideas/2026-12-18?market=US");
    expect(picks.textContent).toContain(", US");
    expect(screen.getByRole("link", { name: "Written by stock_ideas" }).getAttribute("href")).toBe("/strategies/stock_ideas?tab=reports");
  });

  it("lists a report that is too large to send, says so, and does not link to it", async () => {
    const huge = entry("long_term_screen", "2026-12-06", { size_bytes: 9_000_000, too_large: true, title: "Runaway screen" });
    stubApi(OWNER, { "/api/v1/reports": { kinds: [{ kind: "long_term_screen", count: 2, latest_date: "2026-12-20", strategy: null }], items: [entry("long_term_screen", "2026-12-20"), huge] } });
    renderAt("/reports");
    const list = await screen.findByRole("list", { name: "Long term screen reports" });
    expect(within(list).getAllByRole("link")).toHaveLength(1);
    const row = within(list).getByText("Runaway screen").closest("[data-too-large]")!;
    expect(row.textContent).toContain("too large to show here");
    expect(row.closest("a")).toBeNull();
  });
});

describe("the report viewer", () => {
  it("sets the report for reading with its changes box, a table in its own scroller, and no image, script or file path", async () => {
    const sent = stubApi(OWNER, { "/api/v1/reports/long_term_screen/2026-12-20": REPORT });
    const { container } = renderAt("/reports/long_term_screen/2026-12-20");
    expect(await screen.findByRole("heading", { level: 1, name: "Long-term - weekly screen" })).toBeTruthy();

    const changes = screen.getByRole("complementary", { name: "Changes since the last report" });
    expect(within(changes).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["ACMECORP.NS enters the list", "TECHM.NS drops out: score fell <b>below</b> 6"]);
    expect(changes.querySelector("b")).toBeNull();
    expect(changes.textContent).toContain('"What changed this week"');

    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(within(table).getByText("ACMECORP.NS")).toBeTruthy();
    // A wide table scrolls inside its own box instead of widening the page.
    expect(table.parentElement!.className).toContain("overflow-x-auto");

    const article = container.querySelector("article")!;
    expect(article.querySelector("img, script")).toBeNull();
    expect(article.textContent).toContain("chart");
    expect((window as unknown as { pwned?: number }).pwned).toBeUndefined();
    // Nothing on the page is a filesystem path: the contract carries none and none is built.
    expect(container.textContent).not.toMatch(/(^|[\s(])\/[\w.-]+\/[\w./-]+|\.md\b/);
    expect(sent.every((request) => !request.path.includes("img.example.test"))).toBe(true);

    expect(screen.getByRole("link", { name: /^Previous:/ }).getAttribute("href")).toBe("/reports/long_term_screen/2026-12-13");
    expect(screen.getByText("Next: none")).toBeTruthy();
  });

  it("says a report is too large when the API refuses to send it", async () => {
    stubApi(OWNER, { "/api/v1/reports/long_term_screen/2026-12-06": { status: 413, detail: "this report is too large to show" } });
    renderAt("/reports/long_term_screen/2026-12-06");
    expect(await screen.findByText("This report is too large to show here")).toBeTruthy();
  });

  it("says when a report does not exist instead of an error", async () => {
    stubApi(OWNER, { "/api/v1/reports/long_term_screen/2026-12-21": { status: 404, detail: "no such report" } });
    renderAt("/reports/long_term_screen/2026-12-21");
    expect(await screen.findByText(/^There is no long term screen report for .*2026$/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "See the reports that exist" }).getAttribute("href")).toBe("/reports?kind=long_term_screen");
  });
});

describe("search hits for the M2 kinds", () => {
  const RESULT: SearchOut = {
    q: "rates",
    mode: "text",
    groups: [
      { kind: "theme", hits: [{ label: "Rates path", sublabel: "active", ref: { kind: "theme", id: "t2" }, needs_human_review: false, model_written: false }] },
      { kind: "prediction", hits: [{ label: "TLT up at 60%", sublabel: "open", ref: { kind: "prediction", id: "p7" }, needs_human_review: false, model_written: false }] },
      { kind: "event", hits: [{ label: "Fed holds rates", sublabel: "macro", ref: { kind: "event", id: "e7" }, needs_human_review: true, model_written: false }] },
      { kind: "source", hits: [{ label: "rss.fed", sublabel: "rss", ref: { kind: "source", id: "rss.fed" }, needs_human_review: false, model_written: false }] },
      { kind: "report", hits: [{ label: "Stock ideas - US session", sublabel: "2026-12-18", ref: { kind: "report", id: "stock_ideas/2026-12-18?market=US" }, needs_human_review: false, model_written: false }] },
    ],
    searched: ["theme", "prediction", "event", "source", "report"],
    notes: [],
  };

  async function pick(label: string) {
    stubApi(OWNER, { "/api/v1/search*": RESULT, "/api/v1/strategies": [] });
    const rendered = renderAt("/settings/display");
    await screen.findByRole("button", { name: "Search and commands" });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.change(await screen.findByRole("combobox", { name: "Search Sova" }), { target: { value: "rates" } });
    const palette = screen.getByRole("dialog", { name: "Search and commands" });
    const option = (await within(palette).findByText(label)).closest('[role="option"]')!;
    expect(option.getAttribute("aria-disabled")).not.toBe("true");
    expect(option.textContent).not.toContain("opens in");
    // Only the event hit is flagged in this result, and it carries the stream's marker.
    expect(option.textContent!.includes("flagged: possible injected instruction")).toBe(label === "Fed holds rates");
    fireEvent.click(within(palette).getByText(label));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Search and commands" })).toBeNull());
    return rendered.router;
  }

  it("opens a theme on its page", async () => {
    const router = await pick("Rates path");
    await waitFor(() => expect(router.state.location.pathname).toBe("/themes/t2"));
  });

  it("opens a call in the audit drawer", async () => {
    const router = await pick("TLT up at 60%");
    await waitFor(() => expect(router.state.location.search).toMatchObject({ chain: "prediction:p7" }));
  });

  it("opens an event in the audit drawer", async () => {
    const router = await pick("Fed holds rates");
    await waitFor(() => expect(router.state.location.search).toMatchObject({ chain: "event:e7" }));
  });

  it("opens a report in the viewer, with its market", async () => {
    const router = await pick("Stock ideas - US session");
    await waitFor(() => expect(router.state.location.pathname).toBe("/reports/stock_ideas/2026-12-18"));
    expect(router.state.location.search).toMatchObject({ market: "US" });
  });

  it("opens a source on the Sources tab of News", async () => {
    const router = await pick("rss.fed");
    await waitFor(() => expect(router.state.location.pathname).toBe("/news"));
    expect(router.state.location.search).toMatchObject({ tab: "sources" });
  });
});

describe("the Intelligence destination", () => {
  const themes: ThemesOut = { status: "active", as_of: "2026-12-20T06:00:00Z", items: [themeRow()], total: 1, delayed_until: null, notes: [] };

  it("opens the first sub-page the viewer's sections allow and lists only those", async () => {
    stubApi({ ...FAMILY, sections: ["themes"] }, { "/api/v1/themes*": themes });
    const { router } = renderAt("/intelligence");
    await waitFor(() => expect(router.state.location.pathname).toBe("/themes"));
    const nav = await screen.findByRole("navigation", { name: "Intelligence" });
    expect(within(nav).getAllByRole("link").map((link) => link.textContent)).toEqual(["Themes", "Graph", "Map"]);
    expect(within(nav).getByRole("link", { name: "Themes" }).getAttribute("aria-current")).toBe("page");
  });

  it("refuses a sub-page whose section is not granted, in words", async () => {
    const sent = stubApi({ ...FAMILY, sections: ["themes"] }, { "/api/v1/themes*": themes });
    renderAt("/calls");
    expect(await screen.findByText("Calls is not part of your access")).toBeTruthy();
    expect(sent.some((request) => request.path.includes("scoreboard"))).toBe(false);
  });

  it("opens the graph on its start-node search when no node is named (M6)", async () => {
    stubApi(OWNER, {});
    renderAt("/graph");
    expect(await screen.findByRole("searchbox", { name: /^Search for a story, company/ })).toBeTruthy();
  });
});
