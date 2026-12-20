import { Link } from "@tanstack/react-router";
import { useId, type Ref } from "react";
import type { GraphNeighborhood, GraphNode, GraphNodeType } from "../../api/types";
import { formatDate } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { Button, cx, InjectionFlag, Untrusted } from "../../ui";
import { edgesOf, relationLabel, TYPE_LABEL } from "./model";
import { TypeGlyph } from "./parts";

const LINK = "text-accent underline underline-offset-2";
const EDGES_SHOWN = 40;

interface SidePanelProps {
  data: GraphNeighborhood;
  node: GraphNode;
  onSelect: (key: string) => void;
  onExpand: (type: GraphNodeType, id: string) => void;
  /** The heading: the page moves focus here when a node is chosen. */
  headingRef?: Ref<HTMLHeadingElement>;
  className?: string;
}

/** Where a node opens: an event or a call in the audit drawer, a theme on its page. */
function OpenLink({ node }: { node: GraphNode }) {
  const chain = useChainParam();
  const me = useMe();
  if (node.type === "event")
    return (
      <Button variant="secondary" onClick={() => chain.open("event", node.id)}>
        Open the event
      </Button>
    );
  if (node.type === "prediction")
    return (
      <Button variant="secondary" onClick={() => chain.open("prediction", node.id)}>
        Open the call
      </Button>
    );
  if (node.type === "theme")
    return (
      <Link to="/themes/$id" params={{ id: node.id }} search={{}} className={LINK}>
        Open the theme page
      </Link>
    );
  if (node.country && me.sections.includes("news"))
    return (
      <Link to="/news" search={{ country: node.country }} className={LINK}>
        News from {node.country}
      </Link>
    );
  return null;
}

/**
 * The selected node in words, reachable by keyboard: what it is, the facts the API gave, its
 * links with their relation and rationale, and where it opens. Labels and rationales are
 * fetched or model-written text: shown as text, isolated, wrapped anywhere.
 */
export function SidePanel({ data, node, onSelect, onExpand, headingRef, className }: SidePanelProps) {
  const flagId = useId();
  const links = edgesOf(data, node.key);
  const isStart = node.key === data.start;
  return (
    <section aria-label="Selected node" className={cx("flex min-w-0 scroll-mt-4 flex-col gap-2 rounded-panel border border-line bg-surface p-pad", className)}>
      <p className="m-0 flex items-center gap-1.5 text-data text-muted">
        <TypeGlyph type={node.type} />
        {TYPE_LABEL[node.type]}
        {isStart ? ", the start" : `, ${node.hop} ${node.hop === 1 ? "hop" : "hops"} out by the shortest path`}
      </p>
      <h2 ref={headingRef} tabIndex={-1} className="m-0 text-ui font-semibold [overflow-wrap:anywhere]" aria-describedby={node.needs_human_review ? flagId : undefined}>
        <Untrusted>{node.label}</Untrusted>
        {node.label_truncated && <span className="text-muted"> (shortened)</span>}
      </h2>
      {node.needs_human_review && (
        <p className="m-0 flex flex-col items-start gap-1 text-data text-muted">
          <InjectionFlag id={flagId} />
          Triage judged that this headline may be addressed to a model. It is shown as text.
        </p>
      )}
      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-data">
        {node.detail && (
          <>
            <dt className="text-muted">Facts</dt>
            <dd className="m-0 font-data [overflow-wrap:anywhere]">{node.detail}</dd>
          </>
        )}
        {node.importance !== null && node.importance !== undefined && (
          <>
            <dt className="text-muted">Importance</dt>
            <dd className="m-0 font-data">{node.importance.toFixed(2)}</dd>
          </>
        )}
        {node.time && (
          <>
            <dt className="text-muted">{node.type === "theme" ? "First seen" : node.type === "prediction" ? "Registered" : "Happened"}</dt>
            <dd className="m-0 font-data">{formatDate(node.time)}</dd>
          </>
        )}
        {(node.duplicates ?? 0) > 0 && (
          <>
            <dt className="text-muted">Copies</dt>
            <dd className="m-0">{node.duplicates} near-identical {node.duplicates === 1 ? "event" : "events"} folded into this one, copies of its copies included</dd>
          </>
        )}
        {node.duplicate_of && (
          <>
            <dt className="text-muted">Copy of</dt>
            <dd className="m-0">
              <button type="button" className={LINK} onClick={() => onSelect(`event:${node.duplicate_of}`)}>
                its canonical event
              </button>
            </dd>
          </>
        )}
        <dt className="text-muted">Links here</dt>
        <dd className="m-0 font-data">{node.degree}</dd>
      </dl>
      <div className="flex flex-wrap items-center gap-2">
        <OpenLink node={node} />
        {!isStart && (
          <Button variant="ghost" icon="intelligence" onClick={() => onExpand(node.type, node.id)}>
            Expand from here
          </Button>
        )}
      </div>
      <h3 className="m-0 mt-1 text-ui font-semibold">Its links</h3>
      {links.length === 0 ? (
        <p className="m-0 text-data text-muted">No link of this node is in view.</p>
      ) : (
        <ul aria-label="Its links" className="m-0 flex max-h-[28rem] list-none flex-col gap-1.5 overflow-y-auto p-0">
          {links.slice(0, EDGES_SHOWN).map(({ edge, other, outgoing }) => (
            <li key={edge.id} data-edge={edge.id} data-inferred={edge.inferred || undefined} className="flex flex-col gap-0.5 border-l-2 border-line pl-2">
              <span className="text-data">
                {outgoing ? "" : "from "}
                {other ? (
                  <button
                    type="button"
                    aria-describedby={other.needs_human_review ? `${flagId}-${edge.id}` : undefined}
                    className="text-left text-accent underline-offset-2 hover:underline [overflow-wrap:anywhere]"
                    onClick={() => onSelect(other.key)}
                  >
                    <Untrusted>{other.label}</Untrusted>
                  </button>
                ) : (
                  "a node not in view"
                )}
              </span>
              {other?.needs_human_review && <InjectionFlag id={`${flagId}-${edge.id}`} className="self-start" />}
              <span className="text-data text-muted">
                {outgoing ? `this ${relationLabel(data, edge.relation)} it` : `it ${relationLabel(data, edge.relation)} this`}
                {" · "}
                {edge.inferred ? "inferred by a model" : "computed by code"}
                {edge.weight !== null && edge.weight !== undefined && ` · weight ${edge.weight.toFixed(2)}`}
                {edge.inferred && edge.provenance && ` · from ${edge.provenance.toLowerCase()} claims`}
              </span>
              {edge.rationale && (
                <span className="text-data [overflow-wrap:anywhere]">
                  <Untrusted>{edge.rationale}</Untrusted>
                  {edge.rationale_truncated && <span className="text-muted"> (shortened)</span>}
                </span>
              )}
              {/* The rationale was written about a flagged event (either end of the link). */}
              {edge.rationale && edge.flagged && <InjectionFlag className="self-start" />}
            </li>
          ))}
          {links.length > EDGES_SHOWN && <li className="text-data text-muted">and {links.length - EDGES_SHOWN} more in the list view</li>}
        </ul>
      )}
    </section>
  );
}
