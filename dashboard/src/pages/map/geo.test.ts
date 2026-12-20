import { describe, expect, it } from "vitest";
import { countryShapes, GAIN_STEPS, heatBreaks, heatClass, HEAT_STEPS, joinByNumeric, LOSS_STEPS, moveBound, moveFill, NEUTRAL, NO_DATA, signedPct, touchFill, TOUCH_STEPS } from "./geo";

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
    expect(touchFill(0, 5)).toBe(NEUTRAL);
    expect(touchFill(5, 5)).toBe(TOUCH_STEPS[2]);
  });

  it("writes a sign and an arrow on every move, so colour is never the only cue", () => {
    expect(signedPct(1.234)).toBe("\u25B2 +1.23 %");
    expect(signedPct(-0.4)).toBe("\u25BC \u22120.40 %");
    expect(signedPct(0)).toBe("0.00 %");
    expect(signedPct(null)).toBe("no value");
  });
});
