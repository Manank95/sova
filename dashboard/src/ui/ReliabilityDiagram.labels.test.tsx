import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReliabilityDiagram } from "./ReliabilityDiagram";

describe("ReliabilityDiagram count labels", () => {
  it("does not put the count of one bin on top of its neighbour's", () => {
    // Three bins within a few hundredths of each other.
    const { container } = render(<ReliabilityDiagram subject="index_calls" bins={[{ bucket: "0.4-0.6", n: 25, predicted: 0.56, observed: 0.6 }, { bucket: "0.6-0.8", n: 15, predicted: 0.61, observed: 0.61 }, { bucket: "0.8-1.0", n: 5, predicted: 0.63, observed: 0.59 }]} />);
    const labels = [...container.querySelectorAll('[data-role="count"]')].map((label) => ({ x: Number(label.getAttribute("x")), y: Number(label.getAttribute("y")) }));
    expect(labels).toHaveLength(3);
    for (const [i, a] of labels.entries()) {
      for (const b of labels.slice(i + 1)) expect(Math.abs(a.x - b.x) >= 30 || Math.abs(a.y - b.y) >= 12).toBe(true);
    }
  });
});
