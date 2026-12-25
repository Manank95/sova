import { describe, expect, it } from "vitest";
import { horizonText } from "./horizon";

const NOW = Date.parse("2026-12-20T12:00:00Z");

describe("horizonText", () => {
  it("counts down to the horizon", () => {
    expect(horizonText("2026-12-20T15:05:00Z", NOW)).toBe("in 3h 05m");
    expect(horizonText("2026-12-23T16:00:00Z", NOW)).toBe("in 3d 4h");
    expect(horizonText("2026-12-20T12:00:42Z", NOW)).toBe("in 42s");
  });

  it("says how long an open call has been past its horizon instead of counting below zero", () => {
    expect(horizonText("2026-12-20T09:50:00Z", NOW)).toBe("was due 2h 10m ago");
    expect(horizonText("2026-12-18T12:00:00Z", NOW)).toBe("was due 2d 0h ago");
    expect(horizonText("2026-12-20T12:00:00Z", NOW)).toBe("due now");
  });
});
