import type { GraphEdge, GraphNeighborhood, GraphNode } from "../api/types";

// Canned graph responses (M6) for the model and page tests.

export const gnode = (key: string, patch: Partial<GraphNode> = {}): GraphNode => {
  const [type, id] = key.split(":") as [GraphNode["type"], string];
  return { key, type, id, label: `${type} ${id}`, label_truncated: false, hop: 1, importance: null, time: null, country: null, kind: null, status: null, symbols: [], detail: "", degree: 1, duplicates: 0, duplicate_of: null, needs_human_review: false, ...patch };
};
export const gedge = (id: string, source: string, target: string, patch: Partial<GraphEdge> = {}): GraphEdge => ({
  id,
  source,
  target,
  relation: "affects",
  origin: "edges",
  weight: 0.6,
  created_by_kind: "agent",
  created_by_id: "research.test",
  inferred: true,
  flagged: false,
  rationale: "",
  rationale_truncated: false,
  provenance: "INFERRED",
  valid_from: null,
  valid_to: null,
  created_at: null,
  ...patch,
});
export const hood = (patch: Partial<GraphNeighborhood> = {}): GraphNeighborhood => ({
  start: "entity:us",
  start_resolved_from: null,
  hops: 2,
  relations: ["affects", "mentions"],
  since: null,
  until: null,
  include_duplicates: false,
  nodes: [gnode("entity:us", { hop: 0, label: "United States", degree: 2 }), gnode("event:e1", { importance: 0.8 }), gnode("event:e2")],
  edges: [gedge("m1", "event:e1", "entity:us", { relation: "mentions", inferred: false, created_by_kind: "system", weight: null }), gedge("a1", "event:e2", "entity:us")],
  relation_catalog: [
    { key: "affects", label: "affects", origin: "edges", computed: null, count: 1 },
    { key: "mentions", label: "names", origin: "event_entities", computed: true, count: 1 },
  ],
  node_cap: 300,
  edge_cap: 1200,
  truncated: { nodes: 0, edges: 0, unread: 0 },
  withheld: { nodes: {}, edges: 0, sections: [] },
  delayed_until: null,
  notes: [],
  ...patch,
});
