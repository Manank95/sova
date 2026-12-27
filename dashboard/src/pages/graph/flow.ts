import type { GraphEdge, GraphNeighborhood, GraphNode, GraphNodeType } from "../../api/types";

// The Flow view's arrangement (on trial, 2026-12-27; to remove it revert its commit). The same
// nodes and links as the canvas, in columns read from left to right: who and what is involved,
// the news about them, the theme it adds up to, the calls made on it. Names come before stories
// because that is how the links run: a theme is made of stories, seldom of names.

export const FLOW_ORDER = ["entity", "event", "theme", "prediction"] as const satisfies readonly GraphNodeType[];

export interface FlowColumn {
  type: GraphNodeType;
  nodes: GraphNode[];
  /** How many of this kind there are, drawn or not. */
  total: number;
}

export interface FlowLink {
  id: string;
  /** The end in the column further left. */
  from: string;
  to: string;
  inferred: boolean;
  weight: number;
}

export interface Flow {
  columns: FlowColumn[];
  links: FlowLink[];
}

const strength = (edge: GraphEdge) => edge.weight ?? 0.5;
const rank = (node: GraphNode) => (node.importance ?? 0.5) + 0.1 * Math.log2(1 + node.degree) - 0.25 * node.hop;

/**
 * At most `rows` of each kind, those that matter most. Columns are filled outwards from the
 * start's own, each with things linked to something already chosen, so no card stands without a
 * line. `near` keeps only the ones of each kind closest to the start (a theme opens on its own
 * stories and calls, not on the other themes those lead to). `keep` (the chosen node) is added
 * when it is not among them, and otherwise changes nothing. Each column is then ordered by where
 * its links end in the others (three sweeps), which keeps most lines from crossing.
 */
export function flowOf(data: GraphNeighborhood, rows: number, { near = false, keep }: { near?: boolean; keep?: string } = {}): Flow {
  const kind = new Map(data.nodes.map((node) => [node.key, FLOW_ORDER.indexOf(node.type)]));
  const beside = new Map<string, Set<string>>();
  const join = (a: string, b: string) => beside.set(a, (beside.get(a) ?? new Set()).add(b));
  const edges = data.edges.filter((edge) => kind.has(edge.source) && kind.has(edge.target) && kind.get(edge.source) !== kind.get(edge.target));
  for (const edge of edges) {
    join(edge.source, edge.target);
    join(edge.target, edge.source);
  }

  const chosen = new Set(kind.has(data.start) ? [data.start] : []);
  const home = kind.get(data.start) ?? 0;
  const picked = new Map<GraphNodeType, GraphNode[]>();
  for (const type of [...FLOW_ORDER].sort((a, b) => Math.abs(FLOW_ORDER.indexOf(a) - home) - Math.abs(FLOW_ORDER.indexOf(b) - home))) {
    const linked = data.nodes.filter((node) => node.type === type && (node.key === data.start || [...(beside.get(node.key) ?? [])].some((key) => chosen.has(key))));
    const closest = Math.min(...linked.map((node) => node.hop));
    const nodes = linked
      .filter((node) => !near || node.hop === closest)
      .sort((a, b) => Number(b.key === data.start) - Number(a.key === data.start) || rank(b) - rank(a) || a.key.localeCompare(b.key))
      .slice(0, rows);
    const kept = data.nodes.find((node) => node.key === keep && node.type === type);
    if (kept && !nodes.includes(kept)) nodes.push(kept);
    nodes.forEach((node) => chosen.add(node.key));
    picked.set(type, nodes);
  }
  const columns: FlowColumn[] = FLOW_ORDER.map((type) => ({ type, nodes: picked.get(type)!, total: data.nodes.filter((node) => node.type === type).length })).filter((column) => column.nodes.length > 0);

  const best = new Map<string, FlowLink>();
  for (const edge of edges) {
    if (!chosen.has(edge.source) || !chosen.has(edge.target)) continue;
    const [from, to] = kind.get(edge.source)! < kind.get(edge.target)! ? [edge.source, edge.target] : [edge.target, edge.source];
    const id = `${from}>${to}`;
    const held = best.get(id);
    if (!held || strength(edge) > held.weight) best.set(id, { id, from, to, inferred: edge.inferred, weight: strength(edge) });
  }

  const height = new Map<string, number>();
  const settle = (column: FlowColumn) => column.nodes.forEach((node, index) => height.set(node.key, (index + 0.5) / column.nodes.length));
  columns.forEach(settle);
  for (const order of [columns, [...columns].reverse(), columns]) {
    for (const column of order) {
      const middle = new Map(
        column.nodes.map((node) => {
          const ends = [...(beside.get(node.key) ?? [])].filter((key) => chosen.has(key));
          return [node.key, ends.length ? ends.reduce((sum, key) => sum + height.get(key)!, 0) / ends.length : height.get(node.key)!];
        }),
      );
      column.nodes.sort((a, b) => middle.get(a.key)! - middle.get(b.key)!);
      settle(column);
    }
  }
  return { columns, links: [...best.values()] };
}

/**
 * The path through a node: everything that leads to it, and everything that it or what leads to
 * it goes on to in the columns after its own.
 */
export function pathOf(flow: Flow, key: string): { nodes: ReadonlySet<string>; links: ReadonlySet<string> } {
  const place = new Map(flow.columns.flatMap((column, index) => column.nodes.map((node) => [node.key, index] as const)));
  const own = place.get(key) ?? 0;
  const nodes = new Set([key]);
  const links = new Set<string>();
  // A set visits what is added while it is walked, so each pass follows the links to their end.
  for (const at of nodes)
    for (const link of flow.links)
      if (link.to === at) {
        links.add(link.id);
        nodes.add(link.from);
      }
  for (const at of nodes)
    for (const link of flow.links)
      if (link.from === at && place.get(link.to)! > own) {
        links.add(link.id);
        nodes.add(link.to);
      }
  return { nodes, links };
}
