import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Me } from "../api/types";
import { hasIntelligence, withPlan } from "../shell/nav";
import { FAMILY, OWNER, renderAt, stubApi } from "./harness";

// A plan with intelligence switched off (plan §4): the sections are granted, the API refuses
// them, and nothing in the shell offers them.

const GRANTED = ["performance", "portfolio", "calls", "themes", "news", "reports"];
const OFF: Me = { ...FAMILY, sections: GRANTED, capabilities: { intelligence: { enabled: false, limits: {} } } };
const DESK = { "/api/v1/desk/summary": { status: 503, detail: "not needed here" }, "/api/v1/strategies": [], "/api/v1/desk/timeline": [] };
const REFUSED = { status: 403, detail: "your plan does not include intelligence" };
const intel = (sent: { path: string }[]) => sent.map((request) => request.path).filter((path) => /\/(scoreboard|predictions|calls|themes|events|sources)\b/.test(path));

describe("withPlan", () => {
  it("drops calls, themes and news when the plan has no intelligence, and leaves an admin alone", () => {
    expect(withPlan(OFF).sections).toEqual(["performance", "portfolio", "reports"]);
    expect(withPlan({ ...OFF, capabilities: {} }).sections).toEqual(["performance", "portfolio", "reports"]);
    expect(withPlan(FAMILY)).toBe(FAMILY);
    expect(hasIntelligence({ ...OWNER, capabilities: {} })).toBe(true);
  });
});

describe("a viewer whose plan has intelligence switched off", () => {
  it("gets no Intelligence destination, no Desk panels, no ticker and no ticker setting, and nothing is asked for", async () => {
    const sent = stubApi(OFF, DESK);
    renderAt("/");
    await screen.findByText("Strategy board");
    const rail = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(rail).queryByRole("link", { name: "Intelligence" })).toBeNull();
    expect(within(rail).getByRole("link", { name: "Reports" })).toBeTruthy();
    expect(screen.queryByText("Active themes")).toBeNull();
    expect(screen.queryByText("Calls maturing")).toBeNull();
    expect(screen.queryByRole("region", { name: "News ticker" })).toBeNull();
    await waitFor(() => expect(sent.some((request) => request.path === "/api/v1/strategies")).toBe(true));
    expect(intel(sent)).toEqual([]);
  });

  it("is not offered Intelligence in the palette", async () => {
    stubApi(OFF, DESK);
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    expect(screen.queryByRole("group", { name: "News ticker" })).toBeNull();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const palette = await screen.findByRole("dialog", { name: "Search and commands" });
    await within(palette).findByText("Reports");
    expect(within(palette).queryByText("Intelligence")).toBeNull();
  });

  it.each(["/calls", "/themes", "/news", "/themes/t1", "/intelligence"])("is told so in words at %s, without a request the API would refuse", async (path) => {
    const sent = stubApi(OFF, { "/api/v1/scoreboard*": REFUSED, "/api/v1/themes*": REFUSED, "/api/v1/events*": REFUSED });
    renderAt(path);
    expect(await screen.findByText("Your plan does not include intelligence")).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Intelligence" })).toBeNull();
    expect(intel(sent)).toEqual([]);
  });

  it("still reads a delayed theme whose title is only its ref", async () => {
    const delayed: Me = { ...FAMILY, sections: ["themes"], capabilities: { intelligence: { enabled: true, limits: { delay_hours: 24 } } } };
    const row = { id: "t1", ref: "T-0000t1", title: "Theme T-0000t1", summary: null, stage: null, status: "active", first_seen_at: "2026-12-01T00:00:00Z", last_event_at: "2026-12-18T00:00:00Z", last_analysed_at: null, events: 4, events_72h: 0, watch: null, attention: { status: "none", fresh: false, text: "" }, exposure: null, open_calls: null, merged_into: null, analysis_withheld: true };
    stubApi(delayed, { "/api/v1/themes*": { status: "active", as_of: "2026-12-20T06:00:00Z", items: [row], delayed_until: "2026-12-19T06:00:00Z", notes: [] } });
    renderAt("/themes");
    const table = await screen.findByRole("table", { name: "Themes" });
    expect(within(table).getByRole("link", { name: "Theme T-0000t1" })).toBeTruthy();
    expect(table.textContent).toContain("not on your plan yet");
    expect(table.textContent).toContain("never read");
  });
});
