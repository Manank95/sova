import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { lazy, Suspense, useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { explainError } from "../api/errors";
import { graphQuery } from "../api/graph";
import type { GraphNeighborhood, GraphNodeType } from "../api/types";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import type { GraphSearch } from "../router";
import { useMe } from "../shell/MeContext";
import { Button, EmptyState, ErrorState, Panel, Segmented, Skeleton, SkeletonRows, Switch } from "../ui";
import { GraphList } from "./graph/GraphList";
import type { LayoutOutput } from "./graph/layout";
import { runLayout } from "./graph/layoutJob";
import { layoutInput, truncationWords, withheldWords } from "./graph/model";
import { Legend, StartPicker } from "./graph/parts";
import { SidePanel } from "./graph/SidePanel";
import { START_SECTION, webglAvailable } from "./graph/webgl";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";

// The graph explorer (plan §6.4, M6): an ego network around one event, entity, theme or call,
// up to three hops, from /graph/neighborhood. Every choice is in the address. The canvas
// (sigma, WebGL) is its own chunk; the list view and the side panel carry the same data for
// the keyboard.

const route = getRouteApi("/graph");
const GraphCanvas = lazy(() => import("./graph/GraphCanvas"));
const HOPS = [
  { value: "1", label: "1 hop" },
  { value: "2", label: "2 hops" },
  { value: "3", label: "3 hops" },
] as const;
const VIEWS = [
  { value: "graph", label: "Graph" },
  { value: "list", label: "List" },
] as const;

const startOf = (day: string | undefined) => (day ? `${day}T00:00:00Z` : undefined);
const endOf = (day: string | undefined) => (day ? `${day}T23:59:59Z` : undefined);

function DateField({ label, value, onChange }: { label: string; value: string | undefined; onChange: (value: string | undefined) => void }) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <label htmlFor={id} className="text-data text-muted">
        {label}
      </label>
      <input id={id} type="date" value={value ?? ""} onChange={(event) => onChange(event.target.value || undefined)} className="h-control rounded-control border border-line bg-bg px-2 text-ui text-text" />
    </div>
  );
}

/** Which relations to follow: all by default; the list comes from the response's catalogue. */
function RelationFilter({ data, value, onChange }: { data: GraphNeighborhood | undefined; value: string | undefined; onChange: (value: string | undefined) => void }) {
  const catalog = data?.relation_catalog ?? [];
  const chosen = new Set(value ? value.split(",") : catalog.map((relation) => relation.key));
  const toggle = (key: string) => {
    const next = new Set(chosen);
    if (!next.delete(key)) next.add(key);
    const all = catalog.every((relation) => next.has(relation.key));
    onChange(all || next.size === 0 ? undefined : catalog.filter((relation) => next.has(relation.key)).map((relation) => relation.key).join(","));
  };
  return (
    <details className="relative min-w-0">
      <summary className="flex h-control cursor-pointer items-center rounded-control border border-line px-2 text-data">
        Relations: {value ? `${chosen.size} of ${catalog.length}` : "all"}
      </summary>
      <fieldset className="absolute top-full left-0 z-20 m-0 mt-1 flex w-80 max-w-[90vw] flex-col gap-0.5 rounded-control border border-line bg-raised p-2 shadow-overlay">
        <legend className="sr-only">Relations to follow</legend>
        {catalog.map((relation) => (
          <label key={relation.key} className="flex items-center gap-2 text-data">
            <input type="checkbox" checked={chosen.has(relation.key)} onChange={() => toggle(relation.key)} />
            <span className="min-w-0 flex-1">{relation.label}</span>
            <span className="text-muted">{relation.computed === true ? "computed" : relation.computed === false ? "inferred" : "either"}</span>
            <span className="w-8 text-right font-data text-muted">{relation.count}</span>
          </label>
        ))}
        <p className="m-0 mt-1 text-data text-muted">Counts are links of each relation in this view.</p>
      </fieldset>
    </details>
  );
}

function Toolbar({ search, data, set, onPick }: { search: GraphSearch; data: GraphNeighborhood | undefined; set: (patch: Partial<GraphSearch>) => void; onPick: (type: GraphNodeType, id: string) => void }) {
  // The hops that were walked: the server stops earlier than asked with folded copies shown
  // (it says so in a note), and the control shows what the graph on screen is.
  const asked = search.hops ?? 2;
  const hops = data && data.hops < asked ? data.hops : asked;
  return (
    <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
      <Segmented label="Hops" value={String(hops) as "1" | "2" | "3"} onChange={(value) => set({ hops: value === "2" ? undefined : Number(value) })} options={HOPS} />
      <RelationFilter data={data} value={search.relations} onChange={(relations) => set({ relations })} />
      <DateField label="Events and calls from" value={search.since} onChange={(since) => set({ since })} />
      <DateField label="to" value={search.until} onChange={(until) => set({ until })} />
      <Switch label="Folded copies" checked={search.dups === "1"} onCheckedChange={(on) => set({ dups: on ? "1" : undefined })} />
      <Segmented label="View" value={search.view ?? "graph"} onChange={(view) => set({ view: view === "list" ? "list" : undefined })} options={VIEWS} />
      <StartPicker compact onPick={onPick} />
    </div>
  );
}

function Explained({ data }: { data: GraphNeighborhood }) {
  const lines = [...truncationWords(data)];
  const withheld = withheldWords(data);
  if (withheld) lines.push(withheld);
  return (
    <>
      <DelayNote until={data.delayed_until} />
      <Notes notes={[...lines, ...(data.notes ?? [])]} />
    </>
  );
}

export default function GraphPage() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const phone = useMediaQuery(PHONE);
  const [laid, setLaid] = useState<{ data: GraphNeighborhood; layout: LayoutOutput } | null>(null);
  const [layoutFailed, setLayoutFailed] = useState<GraphNeighborhood | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  /** The node the viewer just chose: the panel's heading takes focus once it shows that node. */
  const wanted = useRef<string | null>(null);
  const set = (patch: Partial<GraphSearch>) => void navigate({ search: (previous) => ({ ...previous, ...patch }), replace: true });
  const start = (type: GraphNodeType, id: string) => void navigate({ search: (previous) => ({ ...previous, type, id, node: undefined }) });
  const me = useMe();
  const has = Boolean(search.type && search.id);
  // A node type the viewer's sections do not cover is not asked for: the server would refuse.
  const canStart = has && me.sections.includes(START_SECTION[search.type ?? "entity"]);
  const params = { type: search.type ?? "entity", id: search.id ?? "", hops: search.hops ?? 2, relations: search.relations, since: startOf(search.since), until: endOf(search.until), includeDuplicates: search.dups === "1" } as const;
  const { data, error, isPending, refetch } = useQuery({ ...graphQuery(params), enabled: canStart });
  const drawable = webglAvailable();
  // One layout per graph, in a worker: the canvas draws it, the legend and the list view
  // colour by its communities. Toggling the view does not lay the graph out again.
  useEffect(() => {
    if (!data) return;
    const job = runLayout(layoutInput(data));
    let live = true;
    job.promise
      .then((layout) => live && setLaid({ data, layout }))
      // A layout that failed is said on the page (the list view needs none); a cancelled one
      // belongs to a graph that is no longer shown.
      .catch(() => live && setLayoutFailed(data));
    return () => {
      live = false;
      job.cancel();
    };
  }, [data]);
  const layout = laid && laid.data === data ? laid.layout : null;
  const layoutError = Boolean(data) && layoutFailed === data;
  const communities = layout?.communities ?? null;
  const lead = "Walk out from one event, entity, theme or call: up to three hops, the strongest links first. Links computed by code are solid, links a model inferred are dashed.";
  const selectedKey = search.node && data?.nodes.some((node) => node.key === search.node) ? search.node : data?.start;
  const selected = data?.nodes.find((node) => node.key === selectedKey);
  // Choosing a node brings its panel to the viewer: the heading takes focus and scrolls into
  // view (on a phone the panel sits above the graph; for the keyboard it is where reading
  // continues). Clicking the empty canvas goes back to the start without moving focus.
  const showPanel = () => {
    wanted.current = null;
    heading.current?.focus({ preventScroll: true });
    heading.current?.scrollIntoView?.({ block: "nearest" });
  };
  const select = (key: string | undefined) => {
    if (key) {
      if (key === selectedKey) showPanel();
      else wanted.current = key;
    }
    set({ node: key && key !== data?.start ? key : undefined });
  };
  const shownKey = selected?.key;
  useEffect(() => {
    if (wanted.current && wanted.current === shownKey) showPanel();
  }, [shownKey]);
  if (!has) {
    return (
      <IntelFrame page="graph" lead={lead}>
        <Panel title="Where to start">
          <div className="flex flex-col gap-2">
            <StartPicker onPick={start} />
            <p className="m-0 max-w-measure text-data text-muted">Or open a theme, an event or a call and choose Open in graph. There is no view of the whole graph: thousands of links read as noise.</p>
          </div>
        </Panel>
      </IntelFrame>
    );
  }
  return (
    <IntelFrame page="graph" lead={lead}>
      <Toolbar search={search} data={data} set={set} onPick={start} />
      {!canStart && (
        <EmptyState icon="lock" title="This kind of node is not part of your access">
          Starting from {search.type === "prediction" ? "a call" : search.type === "theme" ? "a theme" : `an ${search.type}`} needs the {START_SECTION[search.type ?? "entity"]} section, which the owner grants with the sova users access command (in a terminal).
        </EmptyState>
      )}
      {canStart && isPending && <SkeletonRows rows={6} label="Loading the graph" />}
      {error instanceof ApiError && error.status === 404 && (
        <EmptyState title="This node does not exist, or is not visible on your plan">The link may be mistyped, or the node is newer than your plan's delay allows.</EmptyState>
      )}
      {error instanceof ApiError && error.status === 403 && <EmptyState icon="lock" title="This kind of node is not part of your access">{error.message}</EmptyState>}
      {error && !(error instanceof ApiError && (error.status === 404 || error.status === 403)) && <ErrorState explanation={explainError(error, "The graph")} onRetry={() => void refetch()} />}
      {data && (
        <>
          <Explained data={data} />
          <div className="grid min-w-0 gap-gap lg:grid-cols-[minmax(0,1fr)_24rem] lg:items-start">
            <div className="flex min-w-0 flex-col gap-gap">
              {search.view === "list" ? (
                <GraphList data={data} communities={communities} layoutFailed={layoutError} onSelect={select} />
              ) : (
                <div className="flex min-w-0 flex-col gap-2 rounded-panel border border-line bg-surface p-2">
                  {drawable && layoutError ? (
                    <EmptyState compact icon="warn" title="The graph could not be drawn">
                      Laying out the graph failed. The list view shows the same nodes and links.
                    </EmptyState>
                  ) : drawable && !layout ? (
                    <div role="status" className={phone ? "h-[26rem]" : "h-[40rem]"}>
                      <span className="sr-only">Laying out the graph</span>
                      <Skeleton className="size-full" />
                    </div>
                  ) : drawable && layout ? (
                    <Suspense
                      fallback={
                        <div role="status" className={phone ? "h-[26rem]" : "h-[40rem]"}>
                          <span className="sr-only">Loading the graph view</span>
                          <Skeleton className="size-full" />
                        </div>
                      }
                    >
                      <GraphCanvas data={data} layout={layout} selected={selectedKey} onSelect={select} className={phone ? "h-[26rem] w-full" : "h-[40rem] w-full"} />
                    </Suspense>
                  ) : (
                    <EmptyState compact icon="info" title="This browser cannot draw the graph">
                      Drawing needs WebGL 2, which this browser does not offer. The list view shows the same nodes and links.
                    </EmptyState>
                  )}
                  <Legend data={data} communities={communities} />
                  <p className="m-0 text-data text-muted">
                    Drag to move, scroll or pinch to zoom, hover a node to see its neighbours. For the keyboard, use{" "}
                    <Button variant="ghost" onClick={() => set({ view: "list" })}>
                      the list view
                    </Button>
                    .
                  </p>
                </div>
              )}
            </div>
            {/* Below the wide layout the panel comes first, above the graph or its tables. */}
            {selected && <SidePanel data={data} node={selected} onSelect={select} onExpand={start} headingRef={heading} className="order-first lg:order-none" />}
          </div>
        </>
      )}
    </IntelFrame>
  );
}
