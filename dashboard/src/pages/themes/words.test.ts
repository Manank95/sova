import { describe, expect, it } from "vitest";
import type { AttentionOut, WatchItemOut } from "../../api/types";
import { attentionLabel, attentionWords, groupWatch, watchWords } from "./words";

const reading = (patch: Partial<AttentionOut>): AttentionOut => ({ status: "ok", fresh: true, text: "", ...patch });
const item = (id: string, status: WatchItemOut["status"], counts_as: WatchItemOut["counts_as"] = status === "retired" ? "open" : status): WatchItemOut => ({
  id,
  what: `watch ${id}`,
  by_when: null,
  issued_at: "2026-12-10T00:00:00Z",
  expires_at: "2026-12-24T00:00:00Z",
  retired_at: null,
  steered: false,
  status,
  counts_as,
  hits: [],
});

describe("attentionWords", () => {
  it("says each stored state in its own words, never as missing data", () => {
    const words = (["none", "empty", "throttled", "error"] as const).map((status) => attentionWords(reading({ status })));
    expect(words).toEqual([
      "never read: GDELT has not been asked about this theme yet",
      "GDELT answered, with no matching coverage",
      "GDELT throttled the last reading, so there is no number",
      "the last GDELT reading failed",
    ]);
    expect(new Set(words).size).toBe(4);
    for (const text of words) expect(text).not.toMatch(/no data/i);
    expect((["none", "empty", "throttled", "error"] as const).map((status) => attentionLabel(reading({ status })))).toEqual(["never read", "no coverage matched", "throttled", "reading failed"]);
  });

  it("gives a real reading as the server worded it, and says when it is old", () => {
    expect(attentionWords(reading({ text: "coverage 2.1x its 7-day average" }))).toBe("coverage 2.1x its 7-day average");
    expect(attentionWords(reading({ text: "coverage 2.1x its 7-day average", fresh: false }))).toBe("coverage 2.1x its 7-day average (read more than 36 hours ago)");
    expect(attentionLabel(reading({ coverage_ratio: 2.06 }))).toBe("2.1x usual coverage");
    expect(attentionWords(reading({ status: "queued" }))).toBe("reading status: queued");
  });
});

describe("watchWords", () => {
  it("leads with the resolved rate and keeps the open count beside it", () => {
    expect(watchWords({ issued: 38, hit: 14, missed: 13, open: 11, rate: 0.368, rate_resolved: 0.519 })).toEqual({ headline: "52% hit, 14 of 27 resolved", open: "11 still open" });
    expect(watchWords({ issued: 3, hit: 0, missed: 0, open: 3, rate: 0, rate_resolved: null })).toEqual({ headline: "none resolved yet", open: "3 still open" });
    expect(watchWords(null)).toBeNull();
  });
});

describe("groupWatch", () => {
  it("files each item under how the rate counts it, so a retired item that still scores is in Open", () => {
    const items = [item("a", "open"), item("b", "hit"), item("c", "miss"), item("d", "retired"), item("e", "hit"), item("f", "retired", "miss")];
    const groups = groupWatch(items);
    expect(groups.hit.map((entry) => entry.id)).toEqual(["b", "e"]);
    expect(groups.open.map((entry) => entry.id)).toEqual(["a", "d"]);
    expect(groups.miss.map((entry) => entry.id)).toEqual(["c", "f"]);
    // The group sizes are the numbers a rate over the same items states.
    expect(groups.hit.length + groups.open.length + groups.miss.length).toBe(items.length);
  });
});
