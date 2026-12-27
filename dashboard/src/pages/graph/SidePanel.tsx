import { Link } from "@tanstack/react-router";
import { useId, type ReactNode, type Ref } from "react";
import type { GraphNeighborhood, GraphNode, GraphNodeType } from "../../api/types";
import { formatDate, humanize } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { Button, Disclosure, InjectionFlag, Untrusted } from "../../ui";
import { edgesOf, relationLabel, TYPE_LABEL } from "./model";
import { TypeGlyph } from "./parts";

const LINK = "text-ui text-accent underline underline-offset-4";
const LINKS_SHOWN = 5;
/** Past this many the list view is the place to read them. */
const LINKS_MOST = 40;

interface SidePanelProps {
  data: GraphNeighborhood;
  node: GraphNode;
  onSelect: (key: string) => void;
  onExpand: (type: GraphNodeType, id: string) => void;
  /** The heading: the page moves focus here when a node is chosen. */
  headingRef?: Ref<HTMLHeadingElement>;
}

/** Where a node opens: an event or a call in the audit drawer, a theme on its page. */
function OpenLink({ node }: { node: GraphNode }) {
  const chain = useChainParam();
  const me = useMe();
  if (node.type === "event")
    return (
      <Button variant="secondary" onClick={() => chain.open("event", node.id)}>
        Open the story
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

/** The facts the API gave, each with a plain name. */
function factsOf(node: GraphNode): { label: string; value: ReactNode }[] {
  const facts: { label: string; value: ReactNode }[] = [];
  if (node.importance !== null && node.importance !== undefined) facts.push({ label: "Importance", value: Math.round(node.importance * 100) });
  if (node.time) facts.push({ label: node.type === "theme" ? "First seen" : node.type === "prediction" ? "Written down" : "Happened", value: formatDate(node.time) });
  if (node.type === "event" && node.kind) facts.push({ label: "About", value: humanize(node.kind) });
  if (node.country) facts.push({ label: "Country", value: node.country });
  facts.push({ label: "Links here", value: node.degree });
  return facts;
}

/**
 * The selected node in words, reachable by keyboard: what it is, the facts the API gave, its
 * links with how and why, and where it opens. Labels and rationales are fetched or
 * model-written text: shown as text, isolated, wrapped anywhere.
 */
export function SidePanel({ data, node, onSelect, onExpand, headingRef }: SidePanelProps) {
  const flagId = useId();
  const links = edgesOf(data, node.key);
  const isStart = node.key === data.start;
  const item = ({ edge, other, outgoing }: (typeof links)[number]) => (
    <li key={edge.id} data-edge={edge.id} data-inferred={edge.inferred || undefined} className="flex flex-col gap-1 py-item">
      {other ? (
        <span className="flex items-start gap-2">
          <TypeGlyph type={other.type} className="mt-1 text-muted" />
          <button type="button" aria-describedby={other.needs_human_review ? `${flagId}-${edge.id}` : undefined} className="min-w-0 text-left text-ui underline-offset-4 hover:underline [overflow-wrap:anywhere]" onClick={() => onSelect(other.key)}>
            <Untrusted>{other.label}</Untrusted>
          </button>
        </span>
      ) : (
        <span className="text-ui">Something not in view</span>
      )}
      {other?.needs_human_review && <InjectionFlag id={`${flagId}-${edge.id}`} className="self-start" />}
      {edge.rationale && (
        <span className="text-data text-muted [overflow-wrap:anywhere]">
          <Untrusted>{edge.rationale}</Untrusted>
          {edge.rationale_truncated && " (shortened)"}
        </span>
      )}
      {/* The rationale was written about a flagged event (either end of the link). */}
      {edge.rationale && edge.flagged && <InjectionFlag className="self-start" />}
      <span className="text-data text-muted">
        {outgoing ? `This ${relationLabel(data, edge.relation)} it.` : `It ${relationLabel(data, edge.relation)} this.`} {edge.inferred ? "Inferred by a model" : "Found by code"}
        {edge.weight !== null && edge.weight !== undefined && `, strength ${edge.weight.toFixed(2)}`}
        {edge.inferred && edge.provenance && edge.provenance.toLowerCase() !== "inferred" && `, from ${edge.provenance.toLowerCase()} claims`}
      </span>
    </li>
  );
  const LIST = "m-0 flex list-none flex-col divide-y divide-line p-0";
  return (
    <section aria-label="Selected node" className="flex min-w-0 flex-col gap-4 rounded-panel border border-line bg-surface p-pad">
      <div>
        <p className="m-0 flex items-center gap-2 text-data text-muted">
          <TypeGlyph type={node.type} />
          {TYPE_LABEL[node.type]}
          {isStart ? ", the start" : `, ${node.hop} ${node.hop === 1 ? "step" : "steps"} from the start`}
        </p>
        <h2 ref={headingRef} tabIndex={-1} className="m-0 mt-1.5 scroll-mt-20 text-body font-semibold outline-offset-4 [overflow-wrap:anywhere]" aria-describedby={node.needs_human_review ? flagId : undefined}>
          <Untrusted>{node.label}</Untrusted>
          {node.label_truncated && <span className="text-muted"> (shortened)</span>}
        </h2>
        {/* An event's line repeats the facts below; the others say something of their own. */}
        {node.detail && node.type !== "event" && <p className="m-0 mt-1 text-data text-muted [overflow-wrap:anywhere]">{node.detail}</p>}
      </div>
      {node.needs_human_review && (
        <p className="m-0 flex flex-col items-start gap-1 text-data text-muted">
          <InjectionFlag id={flagId} />
          This headline may be written to steer a model. It is shown as text only.
        </p>
      )}
      <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-3 text-data">
        {factsOf(node).map(({ label, value }) => (
          <div key={label} className="min-w-0">
            <dt className="text-muted">{label}</dt>
            <dd className="m-0 mt-0.5 text-ui font-semibold [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      {((node.duplicates ?? 0) > 0 || node.duplicate_of) && (
        <p className="m-0 text-data text-muted">
          {(node.duplicates ?? 0) > 0 && `${node.duplicates} near-identical ${node.duplicates === 1 ? "story is" : "stories are"} folded into this one, copies of copies included.`}
          {node.duplicate_of && (
            <button type="button" className={LINK} onClick={() => onSelect(`event:${node.duplicate_of}`)}>
              This is a copy: show the original
            </button>
          )}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <OpenLink node={node} />
        {!isStart && (
          <Button variant="secondary" icon="graph" onClick={() => onExpand(node.type, node.id)}>
            Start from here
          </Button>
        )}
      </div>
      <div className="border-t border-line pt-4">
        <h3 className="m-0 text-ui font-semibold">
          Its links <span className="font-normal text-muted">{links.length > 0 && `${links.length}, strongest first`}</span>
        </h3>
        {links.length === 0 ? (
          <p className="m-0 mt-1 text-data text-muted">No link of this is in view.</p>
        ) : (
          <>
            <ul aria-label="Its links" className={LIST}>
              {links.slice(0, LINKS_SHOWN).map(item)}
            </ul>
            {links.length > LINKS_SHOWN && (
              // Closed again when another node is chosen.
              <Disclosure key={node.key} summary={`${Math.min(links.length, LINKS_MOST) - LINKS_SHOWN} more links`}>
                <ul aria-label="More of its links" className={LIST}>
                  {links.slice(LINKS_SHOWN, LINKS_MOST).map(item)}
                </ul>
                {links.length > LINKS_MOST && <p className="m-0 text-data text-muted">And {links.length - LINKS_MOST} more in the list view.</p>}
              </Disclosure>
            )}
          </>
        )}
      </div>
    </section>
  );
}
