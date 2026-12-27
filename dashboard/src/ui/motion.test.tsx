import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setReducedMotion } from "../test/setup";
import { Rolling, useLeaving } from "./motion";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  setReducedMotion(false);
});

describe("motion", () => {
  it("rolls only the changed digits, says the figure whole meanwhile, and is plain text at rest", () => {
    const { container, rerender } = render(<Rolling text="$98,728" value={98728} />);
    expect(container.innerHTML).toBe("$98,728");
    rerender(<Rolling text="$98,731" value={98731} />);
    expect(container.querySelector(".sr-only")!.textContent).toBe("$98,731");
    expect([...container.querySelectorAll(".animate-roll-out")].map((digit) => digit.textContent)).toEqual(["2", "8"]);
    act(() => void vi.advanceTimersByTime(400));
    expect(container.innerHTML).toBe("$98,731");
  });

  it("does not roll for someone who asked for less motion", () => {
    setReducedMotion(true);
    const { container, rerender } = render(<Rolling text="1" value={1} />);
    rerender(<Rolling text="2" value={2} />);
    expect(container.innerHTML).toBe("2");
  });

  it("keeps an item that left in its place for a moment, then lets it go", () => {
    const List = ({ items }: { items: string[] }) => <>{useLeaving(items, (item) => item).map((row) => (row.leaving ? `(${row.item})` : row.item)).join(" ")}</>;
    const { container, rerender } = render(<List items={["a", "b", "c"]} />);
    rerender(<List items={["a", "c"]} />);
    expect(container.textContent).toBe("a (b) c");
    act(() => void vi.advanceTimersByTime(300));
    expect(container.textContent).toBe("a c");
  });
});
