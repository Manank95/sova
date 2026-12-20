import { describe, expect, it } from "vitest";
import { withoutSection, withoutTitle } from "./reportBody";

const BODY = "# Weekly screen\n\nIntro.\n\n## What changed this week\n\n- A enters\n\n### Detail\n\nmore\n\n## Shortlist\n\n| a |\n|---|\n| 1 |\n";

describe("withoutTitle", () => {
  it("drops the opening top-level heading and nothing else", () => {
    expect(withoutTitle(BODY).startsWith("Intro.")).toBe(true);
    expect(withoutTitle("Intro.\n\n# Later heading\n")).toBe("Intro.\n\n# Later heading\n");
    expect(withoutTitle("## Not a title\n")).toBe("## Not a title\n");
  });
});

describe("withoutSection", () => {
  it("removes the named section with its sub-sections, up to the next heading of its level", () => {
    const out = withoutSection(BODY, "What changed this week");
    expect(out).not.toContain("What changed this week");
    expect(out).not.toContain("A enters");
    expect(out).not.toContain("Detail");
    expect(out).toContain("Intro.");
    expect(out).toContain("## Shortlist");
  });

  it("leaves the body alone when the heading is absent or not given", () => {
    expect(withoutSection(BODY, "Nothing like this")).toBe(BODY);
    expect(withoutSection(BODY, null)).toBe(BODY);
  });
});
