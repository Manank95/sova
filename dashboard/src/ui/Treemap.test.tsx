import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { setViewport } from "../test/setup";
import { Treemap, type TreemapDatum } from "./Treemap";

const leaf = (id: string, weight: number): TreemapDatum => ({ id, label: id, weight });
const ROOT: TreemapDatum = {
  id: "book",
  label: "book",
  weight: null,
  children: [
    { id: "call_follower", label: "call_follower", weight: null, children: [{ id: "us", label: "US market", weight: null, children: [leaf("XLE", 30), leaf("XLY", 28), leaf("ITA", 25)] }] },
    { id: "tiny", label: "a_strategy_with_a_long_name", weight: null, children: [{ id: "in", label: "NSE", weight: null, children: [leaf("ADANIPORTS.NS", 0.4)] }] },
  ],
};

const labels = (container: HTMLElement) => [...container.querySelectorAll("text")].map((text) => ({ text: text.textContent, size: Number(text.getAttribute("font-size")) }));
const viewBox = (container: HTMLElement) => container.querySelector("svg")!.getAttribute("viewBox")!.split(" ").map(Number);

describe("Treemap", () => {
  it("labels the market where its tile has room, and leaves out labels that do not fit", () => {
    const { container } = render(<Treemap root={ROOT} label="Capital" />);
    const drawn = labels(container).map((label) => label.text);
    expect(drawn).toContain("call_follower");
    expect(drawn).toContain("US market");
    expect(drawn).toContain("XLE");
    // The sliver of a strategy gets no squeezed text.
    expect(drawn).not.toContain("ADANIPORTS.NS");
    expect(drawn).not.toContain("a_strategy_with_a_long_name");
    expect(container.querySelectorAll('[data-role="leaf"]').length).toBeGreaterThanOrEqual(3);
  });

  it("uses a taller drawing on a phone so text stays at a readable size", () => {
    setViewport("phone");
    const { container } = render(<Treemap root={ROOT} label="Capital" />);
    const [, , width, height] = viewBox(container);
    expect(height! / width!).toBeGreaterThan(1.2);
    // Drawn about 350 px across: every label is at least 12 px on screen.
    for (const label of labels(container)) expect(label.size * (350 / width!)).toBeGreaterThanOrEqual(12);
    expect(labels(container).length).toBeGreaterThan(0);
  });
});
