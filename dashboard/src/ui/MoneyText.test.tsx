import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MoneyText } from "./MoneyText";
import { Pct } from "./Pct";

describe("MoneyText", () => {
  it("shows a hidden mark, never a number, when the amount is null", () => {
    const { container } = render(<MoneyText value={{ amount: null, currency: "USD" }} signed />);
    expect(screen.getByText("amount hidden")).toBeTruthy();
    expect(container.textContent).toContain("•••");
    expect(container.textContent).not.toMatch(/\d/);
  });

  it("marks a gain with an arrow and a plus sign as well as colour", () => {
    const { container } = render(<MoneyText value={{ amount: "431.26", currency: "USD" }} signed />);
    expect(container.textContent).toBe("▲ +$431.26");
    expect(container.firstElementChild?.className).toContain("text-gain");
  });

  it("marks a loss with an arrow and a minus sign as well as colour", () => {
    const { container } = render(<MoneyText value={{ amount: "-1224.78", currency: "USD" }} signed />);
    expect(container.textContent).toBe("▼ \u2212$1,225");
    expect(container.firstElementChild?.className).toContain("text-loss");
  });

  it("gives zero no arrow and no tint of gain or loss", () => {
    const { container } = render(<MoneyText value={{ amount: "0.00", currency: "USD" }} signed />);
    expect(container.textContent).toBe("$0.00");
    expect(container.firstElementChild?.className).toContain("text-muted");
  });

  it("shows a level without a sign, in its own currency", () => {
    const { container } = render(<MoneyText value={{ amount: "57914", currency: "INR" }} />);
    expect(container.textContent).toMatch(/₹\s?57,914/);
  });
});

describe("Pct", () => {
  it("still renders when amounts are hidden, with arrow and sign", () => {
    const { container } = render(<Pct value={-1.22} signed />);
    expect(container.textContent).toBe("▼ \u22121.22%");
  });

  it("renders a dash for a missing value", () => {
    render(<Pct value={null} signed />);
    expect(screen.getByText("no value")).toBeTruthy();
  });
});
