import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { applyActivity, keysForTopics, parseActivityEvent, SeenIds } from "./activity";
import { keys } from "./queries";
import { createSseParser } from "./sse";
import type { ActivityItem } from "./types";

const fill: ActivityItem = {
  id: "fill:1",
  cursor: "c1",
  at: "2026-12-20T02:15:00Z",
  kind: "fill",
  title: "call_follower: BUY 18.9 INDA filled",
  detail: "",
  refs: { fill: "1" },
  topics: ["portfolio", "strategy:call_follower"],
  needs_human_review: false,
};

describe("createSseParser", () => {
  it("reads events split across chunks at any byte", () => {
    const parse = createSseParser();
    const frame = `event: activity\ndata: ${JSON.stringify(fill)}\n\n`;
    const events = [...parse(frame.slice(0, 9)), ...parse(frame.slice(9, 40)), ...parse(frame.slice(40))];
    expect(events).toHaveLength(1);
    expect(parseActivityEvent(events[0]!)).toEqual(fill);
  });

  it("handles CRLF, comments, multi-line data and several events in one chunk", () => {
    const parse = createSseParser();
    const events = parse(": keep-alive\r\nevent: ping\r\ndata: {}\r\n\r\ndata: one\ndata: two\n\nevent: activity\ndata: x\n\n");
    expect(events).toEqual([
      { event: "ping", data: "{}" },
      { event: "message", data: "one\ntwo" },
      { event: "activity", data: "x" },
    ]);
  });

  it("holds an unfinished event until its blank line arrives", () => {
    const parse = createSseParser();
    expect(parse("event: activity\ndata: {}\n")).toEqual([]);
    expect(parse("\n")).toEqual([{ event: "activity", data: "{}" }]);
  });
});

describe("parseActivityEvent", () => {
  it("ignores pings and malformed frames", () => {
    expect(parseActivityEvent({ event: "ping", data: "{}" })).toBeNull();
    expect(parseActivityEvent({ event: "activity", data: "{not json" })).toBeNull();
    expect(parseActivityEvent({ event: "activity", data: '{"title":"no id"}' })).toBeNull();
  });
});

describe("keysForTopics", () => {
  it("maps each topic to the query groups it refreshes", () => {
    expect(keysForTopics(["portfolio"])).toEqual([keys.deskSummary, keys.strategies, ["portfolio"], ["chain"]]);
    expect(keysForTopics(["strategy:oil_events"])).toEqual([keys.strategies, ["strategy", "oil_events"]]);
    expect(keysForTopics(["calls"])).toEqual([["calls"], keys.deskSummary, keys.strategies, ["strategy"]]);
    // A scored call names its strategy: the Calls tab and the evidence line live under that group.
    expect(keysForTopics(["calls", "strategy:call_follower", "desk"])).toEqual([["calls"], keys.deskSummary, keys.strategies, ["strategy"], ["strategy", "call_follower"], ["desk"]]);
    expect(keysForTopics(["themes"])).toEqual([["themes"]]);
    // A triaged event refreshes the ticker, the sources and the stream's "new events" count,
    // all under `news`; the loaded stream has its own key and is left alone.
    expect(keysForTopics(["news"])).toEqual([["news"]]);
    expect(keysForTopics(["news", "themes", "news"])).toEqual([["news"], ["themes"]]);
    expect(keysForTopics(["jobs"])).toEqual([["ops"]]);
    expect(keysForTopics(["review"])).toEqual([["review"], keys.deskAttention, ["risk-limits"]]);
    expect(keysForTopics(["desk"])).toEqual([["desk"]]);
  });

  it("lists a key once when topics overlap, and ignores unknown topics", () => {
    expect(keysForTopics(["portfolio", "strategy:a", "calls", "from-the-future"])).toEqual([
      keys.deskSummary,
      keys.strategies,
      ["portfolio"],
      ["chain"],
      ["strategy", "a"],
      ["calls"],
      ["strategy"],
    ]);
  });
});

describe("SeenIds", () => {
  it("accepts an id once", () => {
    const seen = new SeenIds();
    expect(seen.accept("fill:1")).toBe(true);
    expect(seen.accept("fill:1")).toBe(false);
    expect(seen.accept("fill:2")).toBe(true);
  });

  it("forgets the oldest ids past its limit", () => {
    const seen = new SeenIds(2);
    seen.accept("a");
    seen.accept("b");
    seen.accept("c");
    expect(seen.accept("c")).toBe(false);
    expect(seen.accept("a")).toBe(true);
  });
});

describe("applyActivity", () => {
  it("puts a new item on top of the timeline once and invalidates its topics", () => {
    vi.useFakeTimers();
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    const older: ActivityItem = { ...fill, id: "order:0", kind: "order.placed" };
    client.setQueryData(keys.deskTimeline, [older]);

    applyActivity(client, fill);
    applyActivity(client, fill); // the server repeats items on purpose

    expect(client.getQueryData<ActivityItem[]>(keys.deskTimeline)?.map((item) => item.id)).toEqual(["fill:1", "order:0"]);
    expect(invalidate).not.toHaveBeenCalled(); // one refetch per burst, not one per item
    vi.runAllTimers();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: keys.strategies });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["strategy", "call_follower"] });
    expect(invalidate.mock.calls.filter(([arg]) => JSON.stringify(arg) === JSON.stringify({ queryKey: keys.strategies }))).toHaveLength(1);
    vi.useRealTimers();
  });

  it("keeps run and audit items out of the timeline", () => {
    const client = new QueryClient();
    client.setQueryData(keys.deskTimeline, []);
    applyActivity(client, { ...fill, id: "run:9", kind: "run.finished", topics: ["jobs"] });
    expect(client.getQueryData(keys.deskTimeline)).toEqual([]);
  });
});
