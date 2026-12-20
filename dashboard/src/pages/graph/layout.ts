import Graph from "graphology";
import louvain from "graphology-communities-louvain";
import forceAtlas2 from "graphology-layout-forceatlas2";

// The graph's layout and its communities, computed in one go (in a web worker, layout.worker.ts)
// and drawn once: nothing moves on screen, which is also what reduced motion asks for. The
// random parts (start positions, Louvain's order) use a generator seeded from the input, so
// the same graph is laid out and coloured the same way every time.

export interface LayoutInput {
  start: string;
  nodes: { key: string; size: number }[];
  edges: { source: string; target: string; weight: number }[];
}

export interface LayoutOutput {
  positions: Record<string, [number, number]>;
  communities: Record<string, number>;
}

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** mulberry32: a small seeded generator. */
export function seeded(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function computeLayout(input: LayoutInput): LayoutOutput {
  const graph = new Graph({ type: "undirected" });
  const rng = seeded(hash(`${input.start}|${input.nodes.length}|${input.edges.length}`));
  const n = input.nodes.length;
  input.nodes.forEach((node, index) => {
    // A spiral by order of the response (hop, then rank): near nodes start near the centre.
    const angle = index * 2.399963 + rng() * 0.2;
    const radius = node.key === input.start ? 0 : 10 * Math.sqrt(index + 1);
    graph.addNode(node.key, { x: radius * Math.cos(angle), y: radius * Math.sin(angle), size: node.size });
  });
  for (const edge of input.edges) {
    if (edge.source === edge.target || !graph.hasNode(edge.source) || !graph.hasNode(edge.target)) continue;
    // Parallel links between two nodes pull as one, by their combined weight.
    if (graph.hasEdge(edge.source, edge.target)) graph.updateEdgeAttribute(edge.source, edge.target, "weight", (w: number) => w + edge.weight);
    else graph.addEdge(edge.source, edge.target, { weight: edge.weight });
  }
  const communities = graph.size > 0 ? louvain(graph, { getEdgeWeight: "weight", rng }) : Object.fromEntries(graph.nodes().map((key, index) => [key, index]));
  if (n > 1) {
    forceAtlas2.assign(graph, {
      iterations: n > 200 ? 220 : n > 60 ? 300 : 400,
      getEdgeWeight: "weight",
      settings: { ...forceAtlas2.inferSettings(graph), adjustSizes: false, barnesHutOptimize: n > 120, gravity: 0.6, scalingRatio: 12, slowDown: 2 },
    });
  }
  const positions: Record<string, [number, number]> = {};
  graph.forEachNode((key, attrs) => {
    positions[key] = [Number.isFinite(attrs.x) ? attrs.x : 0, Number.isFinite(attrs.y) ? attrs.y : 0];
  });
  return { positions, communities };
}
