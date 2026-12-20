import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { AttentionOut } from "../../api/types";
import { AttentionPanel } from "./AttentionPanel";

const reading = (day: number, ratio: number): AttentionOut => ({ status: "ok", fresh: true, text: "", fetched_at: `2026-12-${String(day).padStart(2, "0")}T01:00:00Z`, coverage_ratio: ratio });

describe("AttentionPanel axis labels", () => {
  it("keeps the 1x label while it has room and drops it when the scale is tall enough to crowd it onto 0", () => {
    const usual = render(<AttentionPanel attention={reading(3, 1.4)} series={[reading(1, 0.8), reading(2, 2.1), reading(3, 1.4)]} />);
    expect(usual.container.querySelector('[data-role="one"]')).not.toBeNull();
    usual.unmount();
    const spike = render(<AttentionPanel attention={reading(3, 14.2)} series={[reading(1, 0.8), reading(2, 14.2), reading(3, 1.4)]} />);
    expect(spike.container.querySelector('[data-role="one"]')).toBeNull();
    expect(spike.container.querySelector('[data-role="top"]')!.textContent).toBe("16x");
  });
});
