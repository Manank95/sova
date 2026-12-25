import { afterEach, describe, expect, it, vi } from "vitest";
import { gedge, gnode, hood } from "../../test/graphFixtures";
import { computeLayout } from "./layout";
import { runLayout } from "./layoutJob";
import { buildGraph, CANVAS_LABEL, canvasLabel, COMMUNITY_COLOURS, communitySlots, edgesOf, layoutInput, truncationWords, withheldWords } from "./model";

describe("building the graph from the API", () => {
  it("keeps to the stated caps, never draws a dangling or repeated edge, and marks inferred edges dashed", () => {
    const data = hood({
      node_cap: 2,
      edge_cap: 2,
      edges: [...hood().edges, gedge("a1", "event:e2", "entity:us"), gedge("x1", "event:gone", "entity:us"), gedge("loop", "entity:us", "entity:us")],
    });
    const { graph, droppedEdges, overCap } = buildGraph(data);
    expect(graph.order).toBe(2);
    expect(graph.nodes()).toEqual(["entity:us", "event:e1"]);
    // a1 and the repeat point at e2, which is over the node cap; x1 at a node not sent; a loop.
    expect(graph.size).toBe(1);
    expect(droppedEdges + overCap).toBe(5);
    expect(graph.getEdgeAttribute("m1", "gap")).toBe(0);
    const full = buildGraph(hood()).graph;
    expect(full.getEdgeAttribute("a1", "gap")).toBeGreaterThan(0);
    expect(full.getNodeAttribute("entity:us", "shape")).toBe("square");
    expect(full.getNodeAttribute("event:e1", "shape")).toBe("circle");
    expect(full.getNodeAttribute("entity:us", "size")).toBeGreaterThan(full.getNodeAttribute("event:e2", "size"));
  });

  it("strips format and control characters from a canvas label, cuts it by code point and marks a flagged headline", () => {
    // sigma draws one code point at a time: an override or an isolate would be a glyph, not a direction.
    expect(canvasLabel(gnode("event:x", { label: "\u202Eabc" }))).toBe("abc");
    expect(canvasLabel(gnode("event:x", { label: "\u2068a\u2069\u200Bb\u00ADc\uFEFF" }))).toBe("abc");
    expect(canvasLabel(gnode("event:x", { label: "line one\r\nline\ttwo\u2028three\u0000" }))).toBe("line one line two three");
    expect(canvasLabel(gnode("event:x", { label: "buy now", needs_human_review: true }))).toBe("\u2691 flagged: buy now");
    expect(canvasLabel(gnode("event:x", { label: "W".repeat(200) }))).toBe(`${"W".repeat(CANVAS_LABEL - 1)}\u2026`);
    // A pair of surrogates straddling the cut stays whole; a lone one is dropped.
    const cut = canvasLabel(gnode("event:x", { label: `${"x".repeat(CANVAS_LABEL - 2)}\u{1F600}\u{1F600}\u{1F600}` }));
    expect(cut).toBe(`${"x".repeat(CANVAS_LABEL - 2)}\u{1F600}\u2026`);
    expect(/[\uD800-\uDFFF]/.test(cut.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g, ""))).toBe(false);
    expect(canvasLabel(gnode("event:x", { label: "a\uD83Db" }))).toBe("ab");
    // That many code points fit as they are, whatever their length in UTF-16.
    expect(canvasLabel(gnode("event:x", { label: "\u{1F600}".repeat(CANVAS_LABEL) }))).toBe("\u{1F600}".repeat(CANVAS_LABEL));
  });

  it("colours communities by size in a fixed order and folds the rest into the muted ink", () => {
    const members: Record<string, number> = {};
    for (let community = 0; community < 8; community += 1) for (let i = 0; i <= community; i += 1) members[`n${community}-${i}`] = community;
    const slots = communitySlots(members);
    expect(slots.get(7)).toBe(0);
    expect(slots.get(2)).toBe(COMMUNITY_COLOURS - 1);
    expect(slots.get(1)).toBe(-1);
    expect(slots.get(0)).toBe(-1);
    // A tie goes to the community with the smaller node key, every time.
    expect(communitySlots({ b: 1, a: 2 })).toEqual(new Map([[2, 0], [1, 1]]));
  });

  it("says what the caps and the access left out, in words", () => {
    expect(truncationWords(hood())).toEqual([]);
    const cut = truncationWords(hood({ truncated: { nodes: 12, edges: 40, unread: 900 } }));
    expect(cut[0]).toContain("12 more nodes and 40 more links that matched were left out");
    expect(cut[1]).toContain("up to 900 more links that were not read");
    expect(withheldWords(hood())).toBeNull();
    expect(withheldWords(hood({ withheld: { nodes: { prediction: 2, theme: 1 }, edges: 3, sections: ["calls", "themes"] } }))).toBe(
      "2 calls and 1 theme linked here are not part of your access (3 links not shown); they need the calls or themes section.",
    );
  });

  it("lists a node's links with the node at the other end, strongest first", () => {
    const links = edgesOf(hood(), "entity:us");
    expect(links.map((link) => link.edge.id)).toEqual(["a1", "m1"]);
    expect(links[0]!.other?.key).toBe("event:e2");
    expect(links[0]!.outgoing).toBe(false);
  });
});

describe("the layout", () => {
  it("is the same for the same graph, and gives every node a position and a community", () => {
    const input = {
      start: "entity:us",
      nodes: ["entity:us", "event:a", "event:b", "event:c", "entity:cn"].map((key) => ({ key, size: 5 })),
      edges: [
        { source: "event:a", target: "entity:us", weight: 0.5 },
        { source: "event:b", target: "entity:us", weight: 0.5 },
        { source: "event:c", target: "entity:cn", weight: 0.9 },
        { source: "event:c", target: "entity:cn", weight: 0.1 },
      ],
    };
    const first = computeLayout(input);
    expect(computeLayout(input)).toEqual(first);
    expect(Object.keys(first.positions).sort()).toEqual(input.nodes.map((node) => node.key).sort());
    expect(Object.keys(first.communities)).toHaveLength(5);
    expect(first.communities["event:c"]).toBe(first.communities["entity:cn"]);
    for (const [x, y] of Object.values(first.positions)) expect(Number.isFinite(x) && Number.isFinite(y)).toBe(true);
  });
});

describe("the layout job", () => {
  afterEach(() => void Reflect.deleteProperty(globalThis, "Worker"));
  const input = layoutInput(hood());

  it("lays the graph out without a worker when the browser has none", async () => {
    const out = await runLayout(input).promise;
    expect(Object.keys(out.positions).sort()).toEqual(["entity:us", "event:e1", "event:e2"]);
  });

  it("falls back to the same function when the browser refuses to start the worker", async () => {
    vi.stubGlobal(
      "Worker",
      class {
        constructor() {
          throw new Error("refused by the content security policy");
        }
      },
    );
    const out = await runLayout(input).promise;
    expect(out).toEqual(computeLayout(input));
  });

  it("rejects when the worker fails, and stops it", async () => {
    let stopped = 0;
    vi.stubGlobal(
      "Worker",
      class {
        onerror: ((event: { message: string }) => void) | null = null;
        postMessage() {
          queueMicrotask(() => this.onerror?.({ message: "boom" }));
        }
        terminate() {
          stopped += 1;
        }
      },
    );
    await expect(runLayout(input).promise).rejects.toThrow("boom");
    expect(stopped).toBe(1);
  });
});
