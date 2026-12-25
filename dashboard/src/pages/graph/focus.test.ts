import { describe, expect, it } from "vitest";
import { gedge, gnode, hood } from "../../test/graphFixtures";
import { AMOUNTS, focusGraph } from "./focus";

const START = gnode("theme:t", { hop: 0, degree: 80 });
const news = Array.from({ length: 80 }, (_, i) => gnode(`event:e${String(i).padStart(2, "0")}`, { importance: 0.5 + i / 200 }));
const calls = Array.from({ length: 20 }, (_, i) => gnode(`prediction:p${i}`));
// Names one step further out, each with many links: they would crowd the start out.
const names = Array.from({ length: 20 }, (_, i) => gnode(`entity:n${i}`, { hop: 2, degree: 200 }));
const DATA = hood({
  start: "theme:t",
  nodes: [START, ...news, ...calls, ...names],
  edges: [
    ...news.map((node) => gedge(`t-${node.id}`, node.key, "theme:t", { weight: 0.2 })),
    ...calls.map((node) => gedge(`t-${node.id}`, node.key, "theme:t")),
    ...news.flatMap((node, i) => [gedge(`a-${node.id}`, node.key, names[i % 20]!.key, { weight: 0.9 }), gedge(`b-${node.id}`, node.key, names[(i + 7) % 20]!.key, { weight: 0.3 })]),
    gedge("twin", news[0]!.key, "theme:t", { weight: 0.1 }),
  ],
});

describe("the part of a graph that is drawn first", () => {
  it("holds a graph to its limit, joined to the start, and leaves a small or a whole one alone", () => {
    const { nodes, edges } = focusGraph(DATA, "key");
    expect(nodes).toHaveLength(AMOUNTS.key);
    const reached = new Set(["theme:t"]);
    for (let grew = true; grew; ) {
      grew = false;
      for (const { source, target } of edges) if (reached.has(source) !== reached.has(target)) grew = Boolean(reached.add(source).add(target));
    }
    expect([...reached].sort()).toEqual(nodes.map((node) => node.key).sort());
    expect(focusGraph(DATA, "all")).toBe(DATA);
    const small = hood();
    expect(focusGraph(small, "key")).toBe(small);
  });

  it("keeps the start in the middle, shows more than news, and draws one link per pair", () => {
    const { nodes, edges } = focusGraph(DATA, "key");
    const direct = edges.filter((edge) => edge.source === "theme:t" || edge.target === "theme:t");
    expect(direct.length).toBeGreaterThanOrEqual(AMOUNTS.key / 3);
    const count = (type: string) => nodes.filter((node) => node.type === type).length;
    expect(count("event")).toBeLessThanOrEqual(AMOUNTS.key / 2);
    expect(count("entity")).toBeGreaterThan(0);
    expect(count("prediction")).toBeGreaterThan(0);
    const pairs = edges.map((edge) => [edge.source, edge.target].sort().join("|"));
    expect(new Set(pairs).size).toBe(pairs.length);
  });

  it("adds the chosen node when it was left out, and moves nothing else", () => {
    const before = focusGraph(DATA, "key").nodes.map((node) => node.key);
    const left = DATA.nodes.find((node) => !before.includes(node.key) && node.type === "event")!.key;
    expect(focusGraph(DATA, "key", left).nodes.map((node) => node.key).sort()).toEqual([...before, left].sort());
  });
});
