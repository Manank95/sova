import { describe, expect, it } from "vitest";
import type { MapLink } from "../../api/types";
import { ARC_STEPS, arcGroups, arcPath, arcTitle, arcWidth } from "./arcs";
import { pickCountry, ZOOM, zoomFor } from "./globe";
import { toLine, traceLine, turnTo } from "./sphere";

const link = (id: string, source: string, target: string, patch: Partial<MapLink> = {}): MapLink => ({ id, source, target, relation: "affects", kind: "inferred", created_by_kind: "agent", created_by_id: null, via: "event", event_id: "e", weight: 0.5, rationale: "", rationale_truncated: false, created_at: null, flagged: false, ...patch });

describe("a theme's links as arcs", () => {
  it("draws one arc per pair and kind, pointing the way most of its links point", () => {
    const groups = arcGroups([link("1", "US", "IR"), link("2", "US", "IR", { relation: "leads_to" }), link("3", "IR", "US"), link("4", "SA", "IR", { kind: "computed" }), link("5", "US", "IR", { kind: "computed" })]);
    expect(groups.map(({ source, target, kind, count, back }) => [source, target, kind, count, back])).toEqual([
      ["US", "IR", "inferred", 3, 1],
      ["SA", "IR", "computed", 1, 0],
      ["US", "IR", "computed", 1, 0],
    ]);
    expect(arcTitle(groups[0]!, (code) => code)).toBe("US and IR, both ways: 3 inferred links (affects, leads to)");
    expect(arcTitle(groups[1]!, (code) => code)).toBe("SA to IR: 1 computed link (affects)");
  });

  it("rises off the surface between its two ends, higher when longer, and thickens toward its end", () => {
    const top = (path: Float64Array) => Math.max(...Array.from({ length: ARC_STEPS + 1 }, (_, i) => Math.hypot(path[i * 3]!, path[i * 3 + 1]!, path[i * 3 + 2]!)));
    const [near, far] = [arcPath([0, 0], [10, 0]), arcPath([0, 0], [120, 0])];
    expect([...near.points.slice(0, 3)]).toEqual([1, 0, 0]);
    expect(far.length).toBeCloseTo((120 * Math.PI) / 180, 9);
    expect(top(near.points)).toBeGreaterThan(1);
    expect(top(far.points)).toBeGreaterThan(top(near.points));
    expect(arcWidth(3, false, 1)).toBeGreaterThan(arcWidth(3, false, 0));
    expect(arcWidth(3, true, 1)).toBe(arcWidth(3, true, 0));
    expect(arcWidth(9, false, 1)).toBeGreaterThan(arcWidth(1, false, 1));
  });
});

describe("the globe's geometry", () => {
  it("draws the side that faces the viewer, east to the right and north up, and none of the far side", () => {
    const seen: number[][] = [];
    const target = { moveTo: (x: number, y: number) => seen.push([x, y]), lineTo: (x: number, y: number) => seen.push([x, y]), closePath: () => undefined };
    const turn = turnTo(20, 0, 100, 100, 50);
    traceLine(target as never, toLine([[20, 0]]), turn);
    traceLine(target as never, toLine([[50, 0]]), turn);
    traceLine(target as never, toLine([[20, 30]]), turn);
    traceLine(target as never, toLine([[200, 0]]), turn);
    expect(seen.map((point) => point.map(Math.round))).toEqual([[100, 100], [125, 100], [100, 75]]);
  });

  it("picks the country under the pointer, and a small coloured one beside it", () => {
    const all = () => true;
    expect(pickCountry([78, 22], 0.03, all)?.shape.numeric).toBe("356"); // India
    expect(pickCountry([-150, -40], 0.03, all)).toBeUndefined(); // the South Pacific
    // Just off Israel's coast, with only Israel coloured.
    expect(pickCountry([34.2, 31.8], 0.03, (numeric) => numeric === "376")?.shape.numeric).toBe("376");
  });

  it("keeps the zoom for a chosen country inside what the buttons allow", () => {
    for (const radius of [0.001, 0.1, 0.5, 1.5]) {
      expect(zoomFor(radius)).toBeGreaterThanOrEqual(ZOOM.min);
      expect(zoomFor(radius)).toBeLessThanOrEqual(ZOOM.max);
    }
    expect(zoomFor(0.1)).toBeGreaterThan(zoomFor(0.5));
  });
});
