import { describe, expect, it } from "vitest";
import { readStep } from "./chain";

describe("readStep", () => {
  it("takes the leading day off a dated step", () => {
    expect(readStep("2026-12-21 (this week): the EU opens a probe: at last")).toEqual({ day: "2026-12-21", text: "the EU opens a probe: at last" });
    // A remark that is not about age changes what the step claims, so it stays.
    expect(readStep("2026-12-21 (unconfirmed): the EU opens a probe").text).toBe("the EU opens a probe (unconfirmed)");
    expect(readStep("2026-12-21: the EU opens a probe")).toEqual({ day: "2026-12-21", text: "the EU opens a probe" });
  });

  it("leaves any other step as written", () => {
    expect(readStep("Insurers lift premiums on 2026-12-21: rates follow")).toEqual({ day: null, text: "Insurers lift premiums on 2026-12-21: rates follow" });
  });
});
