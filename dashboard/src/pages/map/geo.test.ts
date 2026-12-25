import { describe, expect, it } from "vitest";
import { countryShapes, drawableLinks, GAIN_STEPS, heatBreaks, heatClass, heatLabels, HEAT_STEPS, joinByNumeric, LOSS_STEPS, moveBound, moveBreaks, moveFill, moveLegend, NEUTRAL, NO_DATA, signedPct, touchFill, TOUCH_STEPS } from "./geo";

describe("the bundled countries and the join", () => {
  it("has the Natural Earth 110m shapes, ids as ISO numeric codes, three without one", () => {
    const shapes = countryShapes();
    expect(shapes).toHaveLength(177);
    expect(shapes.filter((shape) => shape.numeric === null).map((shape) => shape.name).sort()).toEqual(["Kosovo", "N. Cyprus", "Somaliland"]);
    const byCode = new Map(shapes.map((shape) => [shape.numeric, shape.name]));
    expect(byCode.get("840")).toBe("United States of America");
    expect(byCode.get("356")).toBe("India");
    expect(byCode.get("364")).toBe("Iran");
    expect(byCode.get("004")).toBe("Afghanistan");
  });

  it("joins API rows by their numeric code and returns the ones no shape carries", () => {
    const rows = [
      { code: "US", iso3: "USA", numeric: "840", name: "United States" },
      { code: "AF", iso3: "AFG", numeric: "4", name: "Afghanistan" },
      { code: "BH", iso3: "BHR", numeric: "048", name: "Bahrain" },
    ];
    const { joined, unplaced } = joinByNumeric(rows);
    expect([...joined.keys()]).toEqual(["840", "004"]);
    expect(unplaced.map((row) => row.code)).toEqual(["BH"]); // too small for the 110m map
  });
});

describe("the colour classes", () => {
  it("puts heat on a square-root scale of the largest score, from tokens", () => {
    expect(heatClass(0, 10)).toBe(0);
    expect(heatClass(10, 10)).toBe(HEAT_STEPS.length - 1);
    expect(heatClass(0.4, 10)).toBe(1); // sqrt(0.04) = 0.2
    heatBreaks(100).forEach((value, index) => expect(value).toBeCloseTo([0, 4, 16, 36, 64][index]!, 9));
    for (const fill of [...HEAT_STEPS, ...GAIN_STEPS, ...LOSS_STEPS, ...TOUCH_STEPS]) expect(fill).toMatch(/^color-mix\(in oklab, var\(--sv-[a-z]+\) \d+%, var\(--sv-raised\)\)$/);
  });

  it("diverges around zero with gain above and loss below, and draws no value as no data", () => {
    expect(moveBound([0.3, -2.4, null])).toBe(3);
    expect(moveBound([])).toBe(1);
    expect(moveFill(0, 3)).toBe(NEUTRAL);
    expect(moveFill(null, 3)).toBe(NO_DATA);
    expect(moveFill(2.9, 3)).toBe(GAIN_STEPS[2]);
    expect(moveFill(-0.5, 3)).toBe(LOSS_STEPS[0]);
    expect(touchFill(0, 5)).toBe(NO_DATA);
    expect(touchFill(5, 5)).toBe(TOUCH_STEPS[2]);
  });

  it("words every swatch of the market legend from the breaks the fill uses", () => {
    for (const bound of [1, 2, 3, 7]) {
      const legend = moveLegend(bound);
      // Largest loss first, largest gain last: the order the legend is drawn in.
      expect(legend.map((item) => item.fill)).toEqual([...[...LOSS_STEPS].reverse(), ...GAIN_STEPS]);
      for (const { fill, label } of legend) {
        // The two numbers a label names are the ends of the moves drawn in that swatch.
        const [from, to] = [...label.matchAll(/([+\u2212]?)(\d+(?:\.\d+)?)/g)].map((m) => (m[1] === "\u2212" ? -1 : 1) * Number(m[2]));
        const [low, high] = [Math.min(Math.abs(from!), Math.abs(to!)), Math.max(Math.abs(from!), Math.abs(to!))];
        const sign = fill.includes("--sv-loss") ? -1 : 1;
        expect(label.includes("\u2212")).toBe(sign < 0);
        // Just inside each end, and the middle, are this swatch; the labels round to 2 places.
        for (const size of [low + 0.006, (low + high) / 2, high - 0.006]) expect(moveFill(sign * size, bound)).toBe(fill);
        // Just outside (where there is an outside: 0 is neutral, the bound is the largest move) is not.
        if (low > 0) expect(moveFill(sign * (low - 0.006), bound)).not.toBe(fill);
        if (high < bound) expect(moveFill(sign * (high + 0.006), bound)).not.toBe(fill);
        expect(label).not.toMatch(/or (more|less)/);
      }
      expect(legend[0]!.label.startsWith("\u25BC")).toBe(true);
      expect(legend[5]!.label.startsWith("\u25B2")).toBe(true);
      expect(moveBreaks(bound)[2]).toBe(bound);
    }
    expect(moveLegend(2).map((item) => item.label)).toEqual(["\u25BC \u22121.33 to \u22122%", "\u22120.67 to \u22121.33%", "0 to \u22120.67%", "0 to +0.67%", "+0.67 to +1.33%", "\u25B2 +1.33 to +2%"]);
  });

  it("words the heat legend with enough decimals, and with nothing when no country has heat", () => {
    expect(heatLabels(100)).toEqual(["below 4.0", "4.0 to 16.0", "16.0 to 36.0", "36.0 to 64.0", "64.0 to 100.0"]);
    // A quiet window: the first break is 0.036, which one decimal would print as "below 0.0".
    expect(heatLabels(0.9)).toEqual(["below 0.04", "0.04 to 0.14", "0.14 to 0.32", "0.32 to 0.58", "0.58 to 0.90"]);
    for (const label of heatLabels(0.05)) expect(label).not.toMatch(/below 0\.0+$/);
    expect(heatLabels(0)).toEqual([]);
  });

  it("draws a theme's link only between two different countries the map has shapes for", () => {
    const links = [
      { source: "IR", target: "SA" },
      { source: "IR", target: "SG" },
      { source: "US", target: "US" },
    ];
    expect(drawableLinks(links, new Set(["IR", "SA", "US"]))).toEqual({ drawn: [links[0]], undrawn: 2 });
  });

  it("writes a sign and an arrow on every move, so colour is never the only cue", () => {
    expect(signedPct(1.234)).toBe("\u25B2 +1.23%");
    expect(signedPct(-0.4)).toBe("\u25BC \u22120.40%");
    expect(signedPct(0)).toBe("0.00%");
    expect(signedPct(-0.004)).toBe("0.00%"); // no fall that the figure does not show
    expect(signedPct(null)).toBe("no value");
  });
});
