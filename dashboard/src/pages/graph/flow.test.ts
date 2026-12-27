import { describe, expect, it } from "vitest";
import type { GraphNeighborhood } from "../../api/types";
import { flowOf, pathOf } from "./flow";

const node = (key: string, type: string, importance = 0.5, hop = 1) => ({ key, id: key, type, label: key, hop, degree: 1, importance });
const edge = (source: string, target: string, weight = 0.5) => ({ id: `${source}-${target}`, source, target, weight, inferred: false });
const data = {
  start: "t1",
  nodes: [node("e1", "event", 0.9), node("e2", "event", 0.1, 2), node("n1", "entity"), node("n2", "entity", 0.4), node("n3", "entity"), node("t1", "theme", 0.5, 0), node("c1", "prediction")],
  edges: [edge("n1", "e1"), edge("e2", "n2"), edge("e1", "t1"), edge("t1", "e2"), edge("n2", "n1"), edge("c1", "t1"), edge("e1", "n1", 0.9)],
} as unknown as GraphNeighborhood;
const keys = (flow: ReturnType<typeof flowOf>) => flow.columns.map((column) => column.nodes.map((entry) => entry.key));

describe("the Flow view", () => {
  it("puts each kind in its column and turns every link left to right, once", () => {
    const flow = flowOf(data, 8);
    expect(flow.columns.map((column) => column.type)).toEqual(["entity", "event", "theme", "prediction"]);
    expect(flow.links.map((link) => link.id).sort()).toEqual(["e1>t1", "e2>t1", "n1>e1", "n2>e2", "t1>c1"]);
    expect(flow.links.find((link) => link.id === "n1>e1")!.weight).toBe(0.9);
  });

  it("draws nothing that has no line, and counts it", () => {
    const names = flowOf(data, 8).columns[0]!;
    expect(names.nodes.map((entry) => entry.key)).not.toContain("n3");
    expect(names.total).toBe(3);
  });

  it("near: opens each column on what is closest to the start", () => {
    expect(keys(flowOf(data, 8, { near: true }))).toEqual([["n1"], ["e1"], ["t1"], ["c1"]]);
  });

  it("choosing something already drawn moves nothing; something else is added", () => {
    expect(keys(flowOf(data, 8, { keep: "e2" }))).toEqual(keys(flowOf(data, 8)));
    expect(keys(flowOf(data, 1, { keep: "e2" }))[1]!.sort()).toEqual(["e1", "e2"]);
  });

  it("lights what leads to a node and what it leads to, not its neighbours' other links", () => {
    const { nodes, links } = pathOf(flowOf(data, 8), "n1");
    expect([...nodes].sort()).toEqual(["c1", "e1", "n1", "t1"]);
    expect(links.has("n2>e2")).toBe(false);
  });

  it("stands an empty answer", () => {
    expect(flowOf({ start: "x", nodes: [], edges: [] } as unknown as GraphNeighborhood, 8)).toEqual({ columns: [], links: [] });
  });
});
