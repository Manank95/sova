import type { GraphEdge, GraphNeighborhood, GraphNode } from "../../api/types";

// Which part of a neighbourhood is drawn first (the whole of it reads as noise): the most
// important things that hang together with the start. Pure, for the page and the tests.

/** How much to draw. "all" is everything the server sent. */
export type Amount = "key" | "more" | "all";
export const AMOUNTS: Record<Exclude<Amount, "all">, number> = { key: 30, more: 90 };

const KIND_RANK: Record<GraphNode["type"], number> = { theme: 0.7, prediction: 0.55, entity: 0.5, event: 0.25 };

/** How much a node matters here: its importance, how connected it is, how near the start. */
function worth(node: GraphNode): number {
  return (node.importance ?? KIND_RANK[node.type]) + 0.12 * Math.log2(1 + node.degree) - 0.3 * node.hop;
}

const strength = (edge: GraphEdge) => edge.weight ?? 0.5;

/**
 * At most `limit` nodes, grown outwards from the start, so every node drawn is linked to
 * another one drawn. A third of them are linked to the start itself, no kind taking more than
 * half of that share, so the start stays the middle of its own picture. News is at most half
 * of all: a theme's hundred headlines would otherwise leave out what they are about. `keep` (the chosen node) is always in.
 * Between two nodes one link is drawn, the strongest, and beyond the links that hold the
 * picture together only the strongest of the rest.
 */
export function focusGraph(data: GraphNeighborhood, amount: Amount, keep?: string): GraphNeighborhood {
  if (amount === "all" || data.nodes.length <= AMOUNTS[amount]) return data;
  const limit = AMOUNTS[amount];
  const nodes = new Map(data.nodes.map((node) => [node.key, node]));
  const links = new Map<string, Map<string, GraphEdge>>();
  const join = (from: string, to: string, edge: GraphEdge) => {
    const held = links.get(from) ?? new Map<string, GraphEdge>();
    const other = held.get(to);
    if (!other || strength(edge) > strength(other)) held.set(to, edge);
    links.set(from, held);
  };
  for (const edge of data.edges) {
    if (edge.source === edge.target || !nodes.has(edge.source) || !nodes.has(edge.target)) continue;
    join(edge.source, edge.target, edge);
    join(edge.target, edge.source, edge);
  }

  const chosen = new Set<string>();
  const holding = new Set<GraphEdge>();
  /** The best link from each node not chosen yet to one that is. */
  const edge = new Map<string, GraphEdge>();
  let news = 0;
  const take = (key: string) => {
    chosen.add(key);
    const by = edge.get(key);
    if (by) holding.add(by);
    edge.delete(key);
    if (nodes.get(key)!.type === "event") news += 1;
    for (const [other, link] of links.get(key) ?? []) {
      if (chosen.has(other)) continue;
      const held = edge.get(other);
      if (!held || strength(link) > strength(held)) edge.set(other, link);
    }
  };
  const best = (allowed: (node: GraphNode) => boolean) => {
    let found: string | undefined;
    let most = -Infinity;
    for (const [key, link] of edge) {
      const node = nodes.get(key)!;
      if (!allowed(node)) continue;
      const value = worth(node) + 0.3 * strength(link);
      if (value > most || (value === most && key < found!)) [found, most] = [key, value];
    }
    return found;
  };
  if (nodes.has(data.start)) take(data.start);
  const near = links.get(data.start);
  const share = Math.round(limit / 3);
  const kinds = new Map<GraphNode["type"], number>();
  while (near && chosen.size <= share) {
    const next = best((node) => near.has(node.key) && (kinds.get(node.type) ?? 0) < share / 2);
    if (!next) break;
    const kind = nodes.get(next)!.type;
    kinds.set(kind, (kinds.get(kind) ?? 0) + 1);
    edge.set(next, near.get(next)!);
    take(next);
  }
  while (chosen.size < limit) {
    const next = best((node) => node.type !== "event" || news < limit / 2) ?? best(() => true);
    if (!next) break;
    take(next);
  }
  if (keep && nodes.has(keep) && !chosen.has(keep)) take(keep);

  const pairs = new Set<GraphEdge>(holding);
  const rest = new Set<GraphEdge>();
  for (const key of chosen) for (const [other, link] of links.get(key) ?? []) if (chosen.has(other) && !pairs.has(link)) rest.add(link);
  const spare = Math.round(chosen.size * 0.6);
  for (const link of [...rest].sort((a, b) => strength(b) - strength(a) || a.id.localeCompare(b.id)).slice(0, spare)) pairs.add(link);
  return { ...data, nodes: data.nodes.filter((node) => chosen.has(node.key)), edges: data.edges.filter((link) => pairs.has(link)) };
}
