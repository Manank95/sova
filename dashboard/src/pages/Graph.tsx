import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { explainError } from "../api/errors";
import { graphQuery } from "../api/graph";
import type { GraphNeighborhood, GraphNodeType } from "../api/types";
import { formatDate } from "../lib/format";
import { useMediaQuery } from "../lib/useMediaQuery";
import type { GraphSearch } from "../router";
import { useMe } from "../shell/MeContext";
import { Checkbox, DateField, Disclosure, EmptyState, ErrorState, Panel, Segmented, Skeleton, SkeletonRows, Switch, Untrusted } from "../ui";
import { AMOUNTS, focusGraph, type Amount } from "./graph/focus";
import { FlowLegend, FlowView } from "./graph/FlowView";
import { GraphList } from "./graph/GraphList";
import type { LayoutOutput } from "./graph/layout";
import { runLayout } from "./graph/layoutJob";
import { layoutInput, truncationWords, withheldWords } from "./graph/model";
import { Legend, StartPicker } from "./graph/parts";
import { SidePanel } from "./graph/SidePanel";
import { StartPage } from "./graph/StartPage";
import { START_SECTION, webglAvailable } from "./graph/webgl";
import { DelayNote, IntelFrame, Notes } from "./intel/IntelFrame";

// The graph explorer (plan §6.4, M6): an ego network around one event, entity, theme or call,
// up to three hops, from /graph/neighborhood. It opens on the part that matters most and grows
// on request (graph/focus.ts). What is asked of the server is in the address. The canvas
// (sigma, WebGL) is its own chunk; the list view and the side panel carry the same data for
// the keyboard.

const route = getRouteApi("/graph");
const GraphCanvas = lazy(() => import("./graph/GraphCanvas"));
const HOPS = [
  { value: "1", label: "1 step" },
  { value: "2", label: "2 steps" },
  { value: "3", label: "3 steps" },
] as const;
const VIEWS = [
  { value: "graph", label: "Graph" },
  { value: "flow", label: "Flow" },
  { value: "list", label: "List" },
] as const;
const AMOUNT_OPTIONS = [
  { value: "key", label: "Key ones" },
  { value: "more", label: "More" },
  { value: "all", label: "Everything" },
] as const;
/** Rows a column of the Flow view holds, by how much was asked for. */
const FLOW_ROWS = { key: 6, more: 12 };
const CANVAS = "h-[24rem] w-full sm:h-[clamp(26rem,calc(100dvh-26rem),46rem)]";

const startOf = (day: string | undefined) => (day ? `${day}T00:00:00Z` : undefined);
const endOf = (day: string | undefined) => (day ? `${day}T23:59:59Z` : undefined);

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
    <fieldset className="m-0 min-w-0 border-0 p-0">
      <legend className="p-0 text-data text-muted">Kinds of link to follow, with how many are in view</legend>
      <div className="mt-1.5 grid gap-x-6 sm:grid-cols-2 xl:grid-cols-3">
        {catalog.map((relation) => (
          <Checkbox key={relation.key} checked={chosen.has(relation.key)} onChange={() => toggle(relation.key)}>
            {relation.label} <span className="font-data text-data text-muted">{relation.count}</span>
          </Checkbox>
        ))}
      </div>
    </fieldset>
  );
}

function filterWords(search: GraphSearch, data: GraphNeighborhood | undefined): string {
  const kinds = search.relations ? `${search.relations.split(",").length} of ${data?.relation_catalog.length ?? "all"} kinds of link` : "every kind of link";
  const day = (value: string) => formatDate(`${value}T12:00:00Z`);
  const dates = search.since && search.until ? `${day(search.since)} to ${day(search.until)}` : search.since ? `from ${day(search.since)}` : search.until ? `up to ${day(search.until)}` : "any date";
  return `Filters: ${kinds}, ${dates}${search.dups === "1" ? ", copies shown" : ""}`;
}

/** A choice with its name above it, where the options alone do not say what they change. */
function Named({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex max-w-full min-w-0 flex-col gap-1">
      <span aria-hidden="true" className="text-data text-muted">
        {label}
      </span>
      {children}
    </div>
  );
}

interface ToolbarProps {
  search: GraphSearch;
  data: GraphNeighborhood | undefined;
  amount: Amount;
  onAmount: (amount: Amount) => void;
  set: (patch: Partial<GraphSearch>) => void;
  onPick: (type: GraphNodeType, id: string) => void;
}

function Toolbar({ search, data, amount, onAmount, set, onPick }: ToolbarProps) {
  // The hops that were walked: the server stops earlier than asked with folded copies shown
  // (it says so in a note), and the control shows what the graph on screen is.
  const asked = search.hops ?? 2;
  const flow = search.view === "flow";
  const hops = data && data.hops < asked ? data.hops : asked;
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-end gap-x-5 gap-y-3">
        <StartPicker compact onPick={onPick} />
        <Named label="How far out">
          <Segmented label="How far out" value={String(hops) as "1" | "2" | "3"} onChange={(value) => set({ hops: value === "2" ? undefined : Number(value) })} options={HOPS} />
        </Named>
        {search.view !== "list" && data && data.nodes.length > AMOUNTS.key && (
          <Named label="How much to show">
            <Segmented label="How much to show" value={flow && amount === "all" ? "more" : amount} onChange={onAmount} options={flow ? AMOUNT_OPTIONS.filter((option) => option.value !== "all") : data.nodes.length > AMOUNTS.more ? AMOUNT_OPTIONS : AMOUNT_OPTIONS.filter((option) => option.value !== "more")} />
          </Named>
        )}
        <div className="sm:ml-auto">
          <Segmented label="View" value={search.view ?? "graph"} onChange={(view) => set({ view: view === "graph" ? undefined : view })} options={VIEWS} />
        </div>
      </div>
      <Disclosure summary={filterWords(search, data)}>
        <div className="grid gap-x-10 gap-y-4 rounded-panel border border-line bg-surface p-pad lg:grid-cols-[minmax(0,1fr)_20rem]">
          <RelationFilter data={data} value={search.relations} onChange={(relations) => set({ relations })} />
          <div className="flex min-w-0 flex-col gap-3">
            <DateField label="Stories and calls from" value={search.since ?? ""} onChange={(since) => set({ since: since || undefined })} />
            <DateField label="Stories and calls up to" value={search.until ?? ""} onChange={(until) => set({ until: until || undefined })} />
            <Switch label="Show copies of the same story" checked={search.dups === "1"} onCheckedChange={(on) => set({ dups: on ? "1" : undefined })} />
          </div>
        </div>
      </Disclosure>
    </div>
  );
}

/** What the caps and the viewer's access left out, one click away; the server's own remarks. */
function Explained({ data }: { data: GraphNeighborhood }) {
  const lines = [...truncationWords(data)];
  const withheld = withheldWords(data);
  if (withheld) lines.push(withheld);
  if (lines.length === 0 && !data.notes?.length) return null;
  return (
    <div className="flex flex-col gap-1">
      {lines.length > 0 && (
        <Disclosure summary="What was left out of this answer">
          <Notes notes={lines} />
        </Disclosure>
      )}
      <Notes notes={data.notes} />
    </div>
  );
}

function Waiting({ label }: { label: string }) {
  return (
    <div role="status" className={CANVAS}>
      <span className="sr-only">{label}</span>
      <Skeleton className="size-full" />
    </div>
  );
}

export default function GraphPage() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const [amount, setAmount] = useState<Amount>("key");
  const [laid, setLaid] = useState<{ data: GraphNeighborhood; layout: LayoutOutput } | null>(null);
  const [layoutFailed, setLayoutFailed] = useState<GraphNeighborhood | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  /** The node the viewer just chose: the panel's heading takes focus once it shows that node. */
  const wanted = useRef<string | null>(null);
  const set = (patch: Partial<GraphSearch>) => void navigate({ search: (previous) => ({ ...previous, ...patch }), replace: true, resetScroll: false });
  const start = (type: GraphNodeType, id: string) => void navigate({ search: (previous) => ({ ...previous, type, id, node: undefined }) });
  const me = useMe();
  const has = Boolean(search.type && search.id);
  // A node type the viewer's sections do not cover is not asked for: the server would refuse.
  const canStart = has && me.sections.includes(START_SECTION[search.type ?? "entity"]);
  const params = { type: search.type ?? "entity", id: search.id ?? "", hops: search.hops ?? 2, relations: search.relations, since: startOf(search.since), until: endOf(search.until), includeDuplicates: search.dups === "1" } as const;
  const { data, error, isPending, refetch } = useQuery({ ...graphQuery(params), enabled: canStart });
  const drawable = webglAvailable();
  const wide = useMediaQuery("(min-width: 1024px)");
  const list = search.view === "list";
  const flow = search.view === "flow";
  // The list holds everything; the canvas only as much as was asked for. A chosen node that is
  // not in that part is added to it, and only then: choosing one that is drawn moves nothing.
  const part = useMemo(() => (data && !list ? focusGraph(data, amount) : data), [data, list, amount]);
  const missing = search.node && part && !part.nodes.some((node) => node.key === search.node) ? search.node : undefined;
  const shown = useMemo(() => (data && missing ? focusGraph(data, amount, missing) : part), [data, part, amount, missing]);
  // One layout per graph, in a worker: the canvas draws it, the legend and the list view
  // colour by its communities. Toggling the view does not lay the graph out again.
  useEffect(() => {
    if (!shown || flow) return;
    const job = runLayout(layoutInput(shown));
    let live = true;
    job.promise
      .then((layout) => live && setLaid({ data: shown, layout }))
      // A layout that failed is said on the page (the list view needs none); a cancelled one
      // belongs to a graph that is no longer shown.
      .catch(() => live && setLayoutFailed(shown));
    return () => {
      live = false;
      job.cancel();
    };
  }, [shown, flow]);
  const layout = laid && laid.data === shown ? laid.layout : null;
  const layoutError = Boolean(shown) && layoutFailed === shown;
  const communities = layout?.communities ?? null;
  const lead = "What one story, name, theme or call is linked to, and why.";
  const selectedKey = search.node && data?.nodes.some((node) => node.key === search.node) ? search.node : data?.start;
  const selected = data?.nodes.find((node) => node.key === selectedKey);
  // Choosing a node brings its panel to the viewer: the heading takes focus and scrolls into
  // view (on a phone the panel sits below the graph; for the keyboard it is where reading
  // continues). Clicking the empty canvas goes back to the start without moving focus.
  const showPanel = () => {
    wanted.current = null;
    heading.current?.focus({ preventScroll: true });
    // Beside the graph the panel is in view already; below it, its heading goes to the top.
    heading.current?.scrollIntoView?.({ block: wide ? "nearest" : "start" });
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
        <StartPage onPick={start} />
      </IntelFrame>
    );
  }
  const from = data?.nodes.find((node) => node.key === data.start);
  return (
    <IntelFrame page="graph" lead={lead}>
      <Toolbar search={search} data={data} amount={amount} onAmount={setAmount} set={set} onPick={start} />
      {!canStart && (
        <EmptyState icon="lock" title="This kind of node is not part of your access">
          Starting from a {search.type === "prediction" ? "call" : search.type === "theme" ? "theme" : search.type === "event" ? "story" : "name"} needs the {START_SECTION[search.type ?? "entity"]} section, which the owner grants with the sova users access command (in a terminal).
        </EmptyState>
      )}
      {canStart && isPending && <SkeletonRows rows={6} label="Loading the graph" />}
      {error instanceof ApiError && error.status === 404 && (
        <EmptyState title="This node does not exist, or is not visible on your plan">The link may be mistyped, or it is newer than your plan's delay allows.</EmptyState>
      )}
      {error instanceof ApiError && error.status === 403 && <EmptyState icon="lock" title="This kind of node is not part of your access">{error.message}</EmptyState>}
      {error && !(error instanceof ApiError && (error.status === 404 || error.status === 403)) && <ErrorState explanation={explainError(error, "The graph")} onRetry={() => void refetch()} />}
      {data && shown && (
        <>
          <DelayNote until={data.delayed_until} />
          <div className="grid min-w-0 items-start gap-gap lg:grid-cols-[minmax(0,1fr)_22rem]">
            {list ? (
              <GraphList data={data} communities={communities} layoutFailed={layoutError} onSelect={select} />
            ) : (
              <Panel
                title={from ? <Untrusted className="[overflow-wrap:anywhere]">{from.label}</Untrusted> : "The graph"}
                hint={
                  flow
                    ? "Read it from left to right. Point at anything to see what led to it and what it leads to."
                    : shown.nodes.length < data.nodes.length
                    ? `The ${shown.nodes.length} that matter most of ${data.nodes.length} linked to it. The list has them all.`
                    : `${data.nodes.length.toLocaleString()} ${data.nodes.length === 1 ? "thing" : "things"}, ${data.edges.length.toLocaleString()} ${data.edges.length === 1 ? "link" : "links"}`
                }
                flush
              >
                {flow ? (
                  <FlowView data={data} rows={amount === "key" ? FLOW_ROWS.key : FLOW_ROWS.more} near={amount === "key"} selected={selectedKey} onSelect={select} />
                ) : drawable && layoutError ? (
                  <EmptyState icon="warn" title="The graph could not be drawn">
                    Laying out the graph failed. The list view shows the same nodes and links.
                  </EmptyState>
                ) : drawable && !layout ? (
                  <Waiting label="Laying out the graph" />
                ) : drawable && layout ? (
                  <Suspense fallback={<Waiting label="Loading the graph view" />}>
                    <GraphCanvas data={shown} layout={layout} selected={selectedKey} onSelect={select} className={CANVAS} />
                  </Suspense>
                ) : (
                  <EmptyState icon="info" title="This browser cannot draw the graph">
                    Drawing needs WebGL 2, which this browser does not offer. The list view shows the same nodes and links.
                  </EmptyState>
                )}
                <div className="border-t border-line px-pad py-3">
                  {flow ? <FlowLegend /> : <Legend data={shown} communities={communities} />}
                </div>
              </Panel>
            )}
            {selected && <SidePanel data={data} node={selected} onSelect={select} onExpand={start} headingRef={heading} />}
          </div>
          <Explained data={data} />
        </>
      )}
    </IntelFrame>
  );
}
