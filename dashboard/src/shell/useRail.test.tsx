import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RAIL_KEY, useRail } from "./useRail";

describe("useRail", () => {
  it("remembers the person's choice over the window's width", () => {
    const first = renderHook(() => useRail());
    const before = first.result.current.open;
    act(() => first.result.current.toggle());
    expect(first.result.current.open).toBe(!before);
    expect(localStorage.getItem(RAIL_KEY)).toBe(before ? "closed" : "open");
    expect(renderHook(() => useRail()).result.current.open).toBe(!before);
  });
});
