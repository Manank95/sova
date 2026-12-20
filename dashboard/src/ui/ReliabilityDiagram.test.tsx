import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReliabilityDiagram } from "./ReliabilityDiagram";

describe("ReliabilityDiagram", () => {
  it("draws the diagonal and one dot with its count per filled bin, and lists empty bins without placing them", () => {
    const { container } = render(
      <ReliabilityDiagram
        subject="index_calls"
        bins={[
          { bucket: "0.4-0.6", n: 12, predicted: 0.55, observed: 0.5 },
          { bucket: "0.6-0.8", n: 0, predicted: 0, observed: 0 },
          { bucket: "0.8-1.0", n: 3, predicted: 0.85, observed: 0.67 },
        ]}
      />,
    );
    expect(container.querySelectorAll('[data-role="diagonal"]')).toHaveLength(1);
    expect(container.querySelectorAll('[data-role="bin"]')).toHaveLength(2);
    expect(screen.getByText("n 12")).toBeTruthy();
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("0.8-1.0: predicted 0.85, observed 0.67, 3 calls");

    const empty = screen.getByRole("row", { name: /0\.6-0\.8/ });
    expect(within(empty).getAllByText("none")).toHaveLength(2);
  });

  it("says so when no bin has a scored call", () => {
    render(<ReliabilityDiagram subject="x" bins={[{ bucket: "0.4-0.6", n: 0, predicted: 0, observed: 0 }]} />);
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("No scored calls yet.");
  });
});
