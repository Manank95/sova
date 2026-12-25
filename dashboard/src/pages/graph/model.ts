import Graph from "graphology";
import type { GraphEdge, GraphNeighborhood, GraphNode, GraphNodeType } from "../../api/types";
import { toRgb, tokenReader } from "../map/look";
import type { LayoutInput } from "./layout";

// The graph explorer's data side (M6): the API's ego network as a graphology graph, the
// sizes, shapes and community colours it is drawn with, and the sentences that say what was
// left out. Pure: the canvas, the list view and the tests share it.

/** A shape per node type; sigma 4 draws these four natively. */
export const SHAPES: Record<GraphNodeType, "circle" | "square" | "diamond" | "triangle"> = {
  event: "circle",
  entity: "square",
  theme: "diamond",
  prediction: "triangle",
};

/** In the order the legend and the start page list them. */
export const NODE_TYPES = ["theme", "event", "entity", "prediction"] as const satisfies readonly GraphNodeType[];
export const TYPE_LABEL: Record<GraphNodeType, string> = { event: "Story", entity: "Name", theme: "Theme", prediction: "Call" };
export const TYPE_PLURAL: Record<GraphNodeType, string> = { event: "stories", entity: "names", theme: "themes", prediction: "calls" };
export const TYPE_MEANS: Record<GraphNodeType, string> = {
  theme: "Several stories about one development",
  event: "One piece of news",
  entity: "A company, country, commodity or person",
  prediction: "A prediction the desk wrote down, to be scored later",
};

/** How many communities get a colour of their own; the rest share the muted ink. */
export const COMMUNITY_COLOURS = 6;

export interface NodeAttributes {
  label: string;
  type: GraphNodeType;
  shape: string;
  size: number;
  hop: number;
  flagged: boolean;
  x: number;
  y: number;
  color: string;
  community: number;
  [key: string]: unknown;
}

export interface EdgeAttributes {
  relation: string;
  inferred: boolean;
  weight: number | null;
  size: number;
  color: string;
  /** Dash gap in pixels: 0 for a computed edge (solid), > 0 for an inferred one. */
  gap: number;
  /** The colour of the solid stroke under the dashes: transparent on an inferred edge. */
  solidColor: string;
  [key: string]: unknown;
}

/** A label as the canvas draws it. sigma draws a label one code point at a time, left to
 * right, with no bidirectional algorithm: an override or an isolate would not act, it would be
 * drawn as a glyph of its own (a box, in most fonts). So format characters (Unicode Cf: the
 * direction overrides and isolates, zero-width joiners, soft hyphens) and unpaired surrogates
 * are removed, control characters and line separators become a space, and the text is cut by
 * code point, never through a surrogate pair. A flagged headline is marked. */
export const CANVAS_LABEL = 36;

export function canvasLabel(node: GraphNode): string {
  const clean = node.label
    .replace(/[\p{Cf}\p{Cs}]/gu, "")
    .replace(/[\p{Cc}\p{Zl}\p{Zp}]+/gu, " ")
    .trim();
  // Short on the canvas, where labels compete for room; the panel and the list hold it whole.
  const points = Array.from(clean);
  const text = points.length > CANVAS_LABEL ? `${points.slice(0, CANVAS_LABEL - 1).join("")}\u2026` : clean;
  return node.needs_human_review ? `\u2691 flagged: ${text}` : text;
}

/** Bigger for a more important event and for a node with more links in view. */
export function nodeSize(node: GraphNode, start = false): number {
  const rank = node.importance ?? (node.type === "event" ? 0.25 : 0.5);
  const size = 3 + 8 * Math.sqrt(Math.max(0, Math.min(1, rank))) + Math.min(6, Math.log2(1 + node.degree));
  return start ? size + 4 : size;
}

export function edgeSize(edge: GraphEdge): number {
  return 0.6 + 1.6 * (edge.weight ?? 0.5);
}

export interface BuildResult {
  graph: Graph<NodeAttributes, EdgeAttributes>;
  /** Edges the API sent whose ends are not both in the node list, or repeated: not drawn. */
  droppedEdges: number;
  /** Nodes or edges past the caps the response states: not drawn. */
  overCap: number;
}

/**
 * The response as a graph. The server already applied its caps, collapsed folded copies and
 * dropped nodes the caller may not see; this keeps to the caps it states, skips an edge whose
 * ends are missing (never draws a dangling link) and draws each edge id once.
 */
export function buildGraph(data: GraphNeighborhood): BuildResult {
  const graph = new Graph<NodeAttributes, EdgeAttributes>({ multi: true, type: "directed", allowSelfLoops: false });
  let overCap = 0;
  let droppedEdges = 0;
  for (const node of data.nodes) {
    if (graph.order >= data.node_cap) {
      overCap += 1;
      continue;
    }
    if (graph.hasNode(node.key)) continue;
    graph.addNode(node.key, {
      label: canvasLabel(node),
      type: node.type,
      shape: SHAPES[node.type],
      size: nodeSize(node, node.key === data.start),
      hop: node.hop,
      flagged: Boolean(node.needs_human_review),
      x: 0,
      y: 0,
      color: "",
      community: -1,
    });
  }
  for (const edge of data.edges) {
    if (graph.size >= data.edge_cap) {
      overCap += 1;
      continue;
    }
    if (graph.hasEdge(edge.id) || !graph.hasNode(edge.source) || !graph.hasNode(edge.target) || edge.source === edge.target) {
      droppedEdges += 1;
      continue;
    }
    graph.addDirectedEdgeWithKey(edge.id, edge.source, edge.target, {
      relation: edge.relation,
      inferred: edge.inferred,
      weight: edge.weight ?? null,
      size: edgeSize(edge),
      color: "",
      gap: edge.inferred ? 4 : 0,
      solidColor: "",
    });
  }
  return { graph, droppedEdges, overCap };
}

/** What the layout needs: the nodes and edges `buildGraph` draws, in the same order. */
export function layoutInput(data: GraphNeighborhood): LayoutInput {
  const keys = new Set<string>();
  const nodes: LayoutInput["nodes"] = [];
  for (const node of data.nodes) {
    if (nodes.length >= data.node_cap || keys.has(node.key)) continue;
    keys.add(node.key);
    nodes.push({ key: node.key, size: nodeSize(node, node.key === data.start) });
  }
  const ids = new Set<string>();
  const edges: LayoutInput["edges"] = [];
  for (const edge of data.edges) {
    if (edges.length >= data.edge_cap || ids.has(edge.id) || edge.source === edge.target || !keys.has(edge.source) || !keys.has(edge.target)) continue;
    ids.add(edge.id);
    edges.push({ source: edge.source, target: edge.target, weight: edge.weight ?? 0.5 });
  }
  return { start: data.start, nodes, edges };
}

/**
 * Community id -> colour slot (0 .. COMMUNITY_COLOURS - 1), by size, largest first; ties go
 * to the community holding the smaller node key, so the same graph is coloured the same way.
 * Communities past the slots get -1 (the muted ink). Colour follows the community, never a
 * rank of the data, and the slots are taken in their fixed order.
 */
export function communitySlots(communities: Record<string, number>): Map<number, number> {
  const groups = new Map<number, { n: number; first: string }>();
  for (const [key, id] of Object.entries(communities)) {
    const group = groups.get(id);
    if (!group) groups.set(id, { n: 1, first: key });
    else {
      group.n += 1;
      if (key < group.first) group.first = key;
    }
  }
  const ordered = [...groups.entries()].sort((a, b) => b[1].n - a[1].n || (a[1].first < b[1].first ? -1 : 1));
  return new Map(ordered.map(([id], index) => [id, index < COMMUNITY_COLOURS ? index : -1]));
}

/** The node that names a community in the legend and the list: its most linked member. Its
 * label is untrusted text and may be a flagged headline: callers show the flag with it. */
export function communityNames(data: GraphNeighborhood, communities: Record<string, number>): Map<number, GraphNode> {
  const best = new Map<number, GraphNode>();
  for (const node of data.nodes) {
    const id = communities[node.key];
    if (id === undefined) continue;
    const held = best.get(id);
    if (!held || node.degree > held.degree || (node.degree === held.degree && node.key < held.key)) best.set(id, node);
  }
  return best;
}

/** The colour token of a node's community: one of the six slots, else the muted ink. */
export function communityToken(communities: Record<string, number> | null, slots: Map<number, number> | null, key: string): string {
  const id = communities?.[key];
  const slot = id === undefined ? -1 : (slots?.get(id) ?? -1);
  return slot >= 0 ? `var(--sv-cat-${slot + 1})` : "var(--sv-muted)";
}

export interface Ink {
  text: string;
  muted: string;
  /** Links at rest: seen, but behind the nodes. */
  quiet: string;
  /** What steps back while something else is looked at. */
  faint: string;
  bg: string;
  surface: string;
  signal: string;
  cats: string[];
  font: string;
}

/** WebGL cannot read CSS variables, so their values are read once per theme. */
export function readInk(root: HTMLElement = document.documentElement): Ink {
  const style = getComputedStyle(root);
  const token = (name: string) => style.getPropertyValue(name).trim();
  const colour = tokenReader();
  return {
    text: token("--sv-text"),
    muted: token("--sv-muted"),
    quiet: toRgb(colour("color-mix(in oklab, var(--sv-muted) 50%, var(--sv-surface))")),
    faint: toRgb(colour("color-mix(in oklab, var(--sv-muted) 22%, var(--sv-surface))")),
    bg: token("--sv-bg"),
    surface: token("--sv-surface"),
    signal: token("--sv-signal"),
    cats: Array.from({ length: COMMUNITY_COLOURS }, (_, index) => token(`--sv-cat-${index + 1}`)),
    font: token("--sv-font-ui"),
  };
}

/** Colours, from the communities and the ink: edges in the line ink, inferred ones dashed. */
export function paint(graph: Graph<NodeAttributes, EdgeAttributes>, communities: Record<string, number>, ink: Ink): void {
  const slots = communitySlots(communities);
  graph.forEachNode((key) => {
    const community = communities[key] ?? -1;
    const slot = slots.get(community) ?? -1;
    graph.mergeNodeAttributes(key, { community, color: slot >= 0 ? ink.cats[slot] || ink.muted : ink.muted });
  });
  // Links in a quiet ink, so the nodes carry the colour; the dash pattern tells inferred
  // from computed, and hovering a node draws its own links in the text ink.
  graph.forEachEdge((key, attrs) => {
    graph.mergeEdgeAttributes(key, {
      color: ink.quiet,
      // A computed edge is one solid stroke; an inferred one is dashes over nothing.
      solidColor: attrs.inferred ? TRANSPARENT : ink.quiet,
    });
  });
}

export const TRANSPARENT = "transparent";

// ------------------------------------------------------------------------ in words
const plural = (n: number, one: string, many: string) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** What the caps left out, in a sentence each (none when nothing was). */
export function truncationWords(data: GraphNeighborhood): string[] {
  const out: string[] = [];
  const { nodes, edges, unread } = data.truncated;
  if (nodes > 0 || edges > 0) {
    out.push(
      `Showing ${plural(data.nodes.length, "node", "nodes")} and ${plural(data.edges.length, "link", "links")}: the caps are ${data.node_cap} nodes and ${data.edge_cap} links, so ${plural(nodes, "more node", "more nodes")} and ${plural(edges, "more link", "more links")} that matched were left out, the least important first.`,
    );
  }
  if (unread > 0) out.push(`The busiest nodes have up to ${plural(unread, "more link", "more links")} that were not read. Narrow the relations or the dates, or start from one of them.`);
  return out;
}

/** What the caller's access left out (null when nothing was). */
export function withheldWords(data: GraphNeighborhood): string | null {
  const entries = Object.entries(data.withheld.nodes ?? {}).filter(([, n]) => n > 0);
  if (entries.length === 0) return null;
  const what = entries.map(([type, n]) => plural(n, TYPE_LABEL[type as GraphNodeType]?.toLowerCase() ?? type, TYPE_PLURAL[type as GraphNodeType] ?? type)).join(" and ");
  const sections = data.withheld.sections ?? [];
  return `${what} linked here ${entries.length === 1 && entries[0]![1] === 1 ? "is" : "are"} not part of your access (${plural(data.withheld.edges, "link", "links")} not shown)${sections.length ? `; they need the ${sections.join(" or ")} section` : ""}.`;
}

/** "names", "is an event of": how a relation reads, from the response's own catalogue. */
export function relationLabel(data: GraphNeighborhood, key: string): string {
  return data.relation_catalog.find((relation) => relation.key === key)?.label ?? key.replace(/_/g, " ");
}

/** The edges of one node, with the node at the other end, strongest first. */
export function edgesOf(data: GraphNeighborhood, key: string): { edge: GraphEdge; other: GraphNode | undefined; outgoing: boolean }[] {
  const byKey = new Map(data.nodes.map((node) => [node.key, node]));
  return data.edges
    .filter((edge) => edge.source === key || edge.target === key)
    .map((edge) => ({ edge, outgoing: edge.source === key, other: byKey.get(edge.source === key ? edge.target : edge.source) }))
    .sort((a, b) => (b.edge.weight ?? 0.5) - (a.edge.weight ?? 0.5) || a.edge.id.localeCompare(b.edge.id));
}
