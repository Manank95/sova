import type { GraphEdge, GraphNeighborhood, GraphNode } from "../../api/types";
import { formatDate } from "../../lib/format";
import { DataTable, InjectionFlag, Panel, Untrusted, type Column } from "../../ui";
import { communityNames, communitySlots, communityToken, relationLabel, TYPE_LABEL } from "./model";
import { TypeGlyph } from "./parts";

/** A model-written rationale as text; flagged when either end of its link is a flagged event. */
function Rationale({ text, flagged }: { text: string; flagged: boolean }) {
  return (
    <span className="flex flex-col items-start gap-0.5">
      <Untrusted className="[overflow-wrap:anywhere]">{text}</Untrusted>
      {text && flagged && <InjectionFlag />}
    </span>
  );
}

/** A node's label as text, with the injection flag when its headline was flagged. */
function NodeName({ node }: { node: GraphNode }) {
  return (
    <span className="flex min-w-0 flex-col items-start gap-0.5">
      <Untrusted className="[overflow-wrap:anywhere]">{node.label}</Untrusted>
      {node.needs_human_review && <InjectionFlag />}
    </span>
  );
}

/**
 * The same nodes and links as the canvas, as two tables: the keyboard and screen-reader way
 * through the graph. A row opens the node in the side panel. The cluster column carries the
 * canvas's community colour, named by the cluster's most linked node.
 */
export function GraphList({ data, communities, layoutFailed = false, onSelect }: { data: GraphNeighborhood; communities: Record<string, number> | null; layoutFailed?: boolean; onSelect: (key: string) => void }) {
  const byKey = new Map(data.nodes.map((node) => [node.key, node]));
  const slots = communities ? communitySlots(communities) : null;
  const names = communities ? communityNames(data, communities) : null;
  const cluster = (node: GraphNode) => {
    const id = communities?.[node.key];
    const named = id === undefined ? undefined : names?.get(id);
    if (!named) return <span className="text-muted">{layoutFailed ? "Not found: the layout failed" : "Being worked out"}</span>;
    return (
      <span className="flex min-w-0 items-start gap-1.5">
        <span className="mt-1 inline-block size-2.5 shrink-0" style={{ background: communityToken(communities, slots, node.key) }} />
        <span className="flex min-w-0 flex-col items-start gap-0.5">
          <Untrusted className="line-clamp-1 [overflow-wrap:anywhere]">{named.label}</Untrusted>
          {/* The cluster is named by a headline: where that headline is flagged, so is the name. */}
          {named.needs_human_review && <InjectionFlag />}
        </span>
      </span>
    );
  };
  const nodeColumns: Column<GraphNode>[] = [
    {
      id: "label",
      header: "Name",
      primary: true,
      cell: (node) => (
        <span className="flex min-w-0 items-start gap-1.5">
          <TypeGlyph type={node.type} className="mt-1 text-muted" />
          <NodeName node={node} />
        </span>
      ),
      sortValue: (node) => node.label,
      width: "min-w-64",
    },
    { id: "type", header: "Kind", cell: (node) => TYPE_LABEL[node.type], sortValue: (node) => node.type, primary: true },
    { id: "cluster", header: "Group", cell: cluster, sortValue: (node) => communities?.[node.key], width: "min-w-32 max-w-48" },
    { id: "hop", header: "Steps away", help: "The fewest links between it and the start.", cell: (node) => node.hop, sortValue: (node) => node.hop, align: "right" },
    { id: "degree", header: "Links", cell: (node) => node.degree, sortValue: (node) => node.degree, align: "right", primary: true },
    { id: "importance", header: "Importance", cell: (node) => (node.importance === null || node.importance === undefined ? "" : Math.round(node.importance * 100)), sortValue: (node) => node.importance ?? undefined, align: "right" },
    { id: "time", header: "Date", cell: (node) => <span className="whitespace-nowrap">{node.time ? formatDate(node.time) : ""}</span>, sortValue: (node) => node.time ?? undefined },
  ];
  const name = (key: string) => {
    const node = byKey.get(key);
    return node ? <NodeName node={node} /> : key;
  };
  const edgeColumns: Column<GraphEdge>[] = [
    { id: "source", header: "From", cell: (edge) => name(edge.source), primary: true, width: "min-w-48" },
    { id: "relation", header: "How", cell: (edge) => relationLabel(data, edge.relation), sortValue: (edge) => edge.relation, primary: true },
    { id: "target", header: "To", cell: (edge) => name(edge.target), primary: true, width: "min-w-48" },
    { id: "made", header: "Made by", cell: (edge) => (edge.inferred ? "Inferred by a model" : "Found by code"), sortValue: (edge) => (edge.inferred ? 1 : 0) },
    { id: "weight", header: "Strength", help: "How strong the link is held to be, from 0 to 1.", cell: (edge) => (edge.weight === null || edge.weight === undefined ? "" : edge.weight.toFixed(2)), sortValue: (edge) => edge.weight ?? undefined, align: "right" },
    { id: "rationale", header: "Why", cell: (edge) => <Rationale text={edge.rationale} flagged={edge.flagged} />, width: "min-w-64" },
  ];
  return (
    <div className="flex min-w-0 flex-col gap-gap">
      <Panel title="Things" meta={String(data.nodes.length)} flush>
        <DataTable label="Nodes of the graph" columns={nodeColumns} rows={data.nodes} rowKey={(node) => node.key} onRowClick={(node) => onSelect(node.key)} rowActionLabel="Show in the panel" />
      </Panel>
      <Panel title="Links" meta={String(data.edges.length)} flush>
        <DataTable label="Links of the graph" columns={edgeColumns} rows={data.edges} rowKey={(edge) => edge.id} onRowClick={(edge) => onSelect(edge.source)} rowActionLabel="Show where it starts in the panel" />
      </Panel>
    </div>
  );
}
