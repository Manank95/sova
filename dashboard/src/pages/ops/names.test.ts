import { describe, expect, it } from "vitest";
import { jobName } from "./names";

describe("jobName", () => {
  it("uses the title a strategy brings for its own job, then ours, then the key", () => {
    expect(jobName({ key: "my_fund.scan", title: "Weekly fund scan" })).toBe("Weekly fund scan");
    expect(jobName({ key: "bars.us", title: "" })).toBe("US prices");
    expect(jobName({ key: "my_fund.scan" })).toMatch(/^My fund/);
  });
});
