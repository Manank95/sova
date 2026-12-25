import { useEffect, useRef, useState } from "react";
import Sigma, { DEFAULT_STYLES } from "sigma";
import { layerDashed, layerFill, layerPlain, sdfCircle, sdfDiamond, sdfSquare, sdfTriangle } from "sigma/rendering";
import type { GraphNeighborhood } from "../../api/types";
import { useReducedMotion } from "../../lib/useMediaQuery";
import { cx, EmptyState, IconButton } from "../../ui";
import { useLook } from "../map/look";
import type { LayoutOutput } from "./layout";
import { buildGraph, paint, readInk, TRANSPARENT, type EdgeAttributes, type NodeAttributes } from "./model";
import { webglAvailable } from "./webgl";

// The graph drawn with sigma 4 (WebGL 2). Its own chunk, with graphology. The page computes
// the layout once (a worker, layoutJob.ts) and hands it here, so nothing moves on screen. A
// browser without WebGL 2 never loads this chunk (Graph.tsx asks first).

export interface GraphCanvasProps {
  data: GraphNeighborhood;
  /** Positions and communities, from the page's layout job. */
  layout: LayoutOutput;
  selected: string | undefined;
  onSelect: (key: string | undefined) => void;
  className?: string;
}

/** Named at the first zoom: the biggest nodes only; the others are named as you zoom in. */
const LABELS_AT_START = 9;
/** A node with more neighbours than this does not name them all when it is looked at. */
const NEIGHBOURS_NAMED = 10;

// The parts of sigma's style-function arguments these styles read.
type NodeArg = NodeAttributes & { selected?: boolean };
interface ItemState {
  isHovered: boolean;
  isHighlighted: boolean;
}
interface ViewState {
  hasHighlighted: boolean;
}

// Built when drawn, not when the module loads: the layer factories read WebGL constants.
const primitives = () => ({
  nodes: { shapes: [sdfCircle(), sdfSquare(), sdfTriangle(), sdfDiamond()], layers: [layerFill()] },
  edges: {
    variables: {
      gap: { type: "number", default: 0 },
      solidColor: { type: "color", default: TRANSPARENT },
    },
    // A computed edge is the plain stroke; an inferred one has no plain stroke and is dashed.
    layers: [layerPlain({ color: { attribute: "solidColor" } }), layerDashed({ dashColor: { attribute: "color" }, gapSize: { attribute: "gap", default: 0 }, dashSize: { value: 5, mode: "pixels" } })],
  },
});

export default function GraphCanvas({ data, layout, selected, onSelect, className }: GraphCanvasProps) {
  const container = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const sigmaRef = useRef<Sigma<NodeAttributes, EdgeAttributes> | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const look = useLook();
  const reduced = useReducedMotion();
  const select = useRef(onSelect);
  select.current = onSelect;
  // Read when the graph is drawn again (a theme change), so the selection keeps its ring.
  const chosen = useRef(selected);
  chosen.current = selected;
  /** Brings a node and its neighbours forward, or everything back with undefined. */
  const lookAt = useRef<(key: string | undefined) => void>(() => undefined);
  const hint = useRef<HTMLDivElement>(null);
  const supported = webglAvailable();

  useEffect(() => {
    if (!supported || !stage.current) return;
    setReady(false);
    setFailed(null);
    try {
      const { graph } = buildGraph(data);
      const { positions, communities } = layout;
      graph.forEachNode((key) => {
        const [x, y] = positions[key] ?? [0, 0];
        graph.mergeNodeAttributes(key, { x, y, selected: key === chosen.current });
      });
        const ink = readInk();
        // Sizes are pixels: a phone-wide canvas draws the same graph with smaller marks.
        // So does one with hundreds of nodes, which would otherwise cover each other.
        const crowd = Math.max(0.6, Math.min(1, Math.sqrt(90 / graph.order)));
        const scale = Math.max(0.55, Math.min(1, stage.current.clientWidth / 900)) * crowd;
        paint(graph, communities, ink);
        // The size of the LABELS_AT_START-th biggest node, as drawn: smaller ones get a label
        // once zooming makes them that big.
        const sizes = graph.mapNodes((_, attrs) => attrs.size * scale).sort((a, b) => b - a);
        const threshold = Math.max(5, (sizes[Math.min(sizes.length, LABELS_AT_START) - 1] ?? 8) - 0.01);
        const dim = (highlighted: boolean, anyHighlighted: boolean, colour: string) => (anyHighlighted && !highlighted ? ink.faint : colour);
        // A hovered node's own links come forward in the text ink.
        const lift = (highlighted: boolean, anyHighlighted: boolean, colour: string) => (!anyHighlighted ? colour : highlighted ? ink.text : ink.faint);
        const sigma = new Sigma<NodeAttributes, EdgeAttributes>(graph, stage.current, {
          primitives: primitives(),
          styles: {
            nodes: [
              DEFAULT_STYLES.nodes,
              {
                shape: { attribute: "shape", defaultValue: "circle" },
                size: (attrs: NodeArg, state: ItemState) => attrs.size * scale * (state.isHovered ? 1.25 : 1),
                color: (attrs: NodeArg, state: ItemState, graphState: ViewState) => dim(state.isHighlighted || state.isHovered, graphState.hasHighlighted, attrs.color),
                labelColor: ink.text,
                labelFont: ink.font, // tokens-allow(font): sigma's option name; the value is --sv-font-ui
                labelSize: 12,
                labelVisibility: (attrs: NodeArg, state: ItemState, graphState: ViewState) => (state.isHovered || attrs.selected || attrs.named ? "visible" : graphState.hasHighlighted && !state.isHighlighted ? "hidden" : "auto"),
                backdropVisibility: (attrs: NodeArg, state: ItemState) => (state.isHovered || attrs.selected ? "visible" : "hidden"),
                backdropColor: ink.surface,
                backdropShadowColor: TRANSPARENT,
                backdropBorderColor: (attrs: NodeArg) => (attrs.selected ? ink.text : ink.faint),
                backdropBorderWidth: (attrs: NodeArg) => (attrs.selected ? 2 : 1),
              },
            ],
            edges: [
              DEFAULT_STYLES.edges,
              {
                color: (attrs: EdgeAttributes, state: ItemState, graphState: ViewState) => lift(state.isHighlighted, graphState.hasHighlighted, attrs.color),
                solidColor: (attrs: EdgeAttributes, state: ItemState, graphState: ViewState) => (attrs.inferred ? TRANSPARENT : lift(state.isHighlighted, graphState.hasHighlighted, attrs.color)),
                size: { attribute: "size", defaultValue: 1 },
              },
            ],
          },
          settings: {
            // Node sizes are screen pixels (sigma 4's default measures them in layout units).
            itemSizesReference: "screen",
            renderEdgeLabels: false,
            enableEdgeEvents: false,
            labelRenderedSizeThreshold: threshold,
            labelDensity: 0.35,
            stagePadding: 28,
            minCameraRatio: 0.08,
            maxCameraRatio: 3,
            inertiaDuration: reduced ? 0 : 200,
            zoomDuration: reduced ? 0 : 150,
            doubleClickZoomingDuration: reduced ? 0 : 150,
          },
        } as never);
        lookAt.current = (key) => {
          const around = key && graph.hasNode(key) ? graph.neighbors(key) : [];
          graph.forEachNode((node, attrs) => {
            const named = around.length <= NEIGHBOURS_NAMED && around.includes(node);
            if (Boolean(attrs.named) !== named) graph.setNodeAttribute(node, "named", named);
          });
          sigma.setNodesState(graph.nodes(), { isHighlighted: false });
          sigma.setEdgesState(graph.edges(), { isHighlighted: false });
          if (!key || !graph.hasNode(key)) return;
          sigma.setNodesState([key, ...around], { isHighlighted: true });
          sigma.setEdgesState(graph.edges(key), { isHighlighted: true });
        };
        // The start is linked to nearly everything: with only it selected nothing steps back.
        const resting = () => (chosen.current === data.start ? undefined : chosen.current);
        sigma.on("enterNode", ({ node }) => lookAt.current(node));
        sigma.on("leaveNode", () => lookAt.current(resting()));
        lookAt.current(resting());
        sigma.on("clickNode", ({ node }) => select.current(node));
        sigma.on("clickStage", () => select.current(undefined));
        sigmaRef.current = sigma;
        setReady(true);
    } catch (error) {
      setFailed(error instanceof Error ? error.message : String(error));
    }
    return () => {
      sigmaRef.current?.kill();
      sigmaRef.current = null;
    };
    // The palette is read when the graph is drawn: a theme change draws it again.
  }, [data, layout, supported, look, reduced]);

  // Selection changes the node's attribute only: no new layout.
  useEffect(() => {
    const sigma = sigmaRef.current;
    if (!sigma || !ready) return;
    const graph = sigma.getGraph();
    graph.forEachNode((key, attrs) => {
      const on = key === selected;
      if (Boolean(attrs.selected) !== on) graph.setNodeAttribute(key, "selected", on);
    });
    lookAt.current(selected === data.start ? undefined : selected);
  }, [selected, ready, data.start]);

  // As on the globe, the wheel scrolls the page and zooms only with Ctrl or Command: caught on
  // the way in, before sigma takes it.
  useEffect(() => {
    const box = container.current;
    if (!box) return;
    let hide: ReturnType<typeof setTimeout> | undefined;
    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || event.metaKey) return;
      event.stopImmediatePropagation();
      if (!hint.current) return;
      hint.current.style.opacity = "1";
      clearTimeout(hide);
      hide = setTimeout(() => hint.current && (hint.current.style.opacity = "0"), 1400);
    };
    box.addEventListener("wheel", onWheel, { capture: true });
    return () => {
      clearTimeout(hide);
      box.removeEventListener("wheel", onWheel, { capture: true });
    };
  }, []);

  if (!supported) {
    return (
      <EmptyState compact icon="info" title="This browser cannot draw the graph">
        Drawing needs WebGL 2, which this browser does not offer. The list view shows the same nodes and links.
      </EmptyState>
    );
  }
  const camera = () => sigmaRef.current?.getCamera();
  const BUTTON = "border border-line bg-surface";
  return (
    <div className={cx("relative", className)}>
      {/* Sigma listens on the inner box; the outer one sees the wheel first. */}
      <div ref={container} className="size-full">
        <div
          ref={stage}
          role="img"
          aria-label={`Graph of ${data.nodes.length} things and ${data.edges.length} links. The canvas is drawn for pointers; the list view and the panel beside it have the same things and links for the keyboard.`}
          className="size-full"
        />
      </div>
      <div ref={hint} aria-hidden="true" style={{ opacity: 0 }} className="pointer-events-none absolute inset-x-0 bottom-4 mx-auto w-fit rounded-control border border-line bg-surface px-2.5 py-1.5 text-data text-text transition-opacity duration-200">
        Hold Ctrl or Command and scroll to zoom
      </div>
      {!failed && (
        <div role="group" aria-label="Graph controls" className="absolute right-3 bottom-3 flex flex-col gap-1.5 print:hidden">
          <IconButton icon="locate" label="Show the whole picture" className={BUTTON} onClick={() => void camera()?.reset({ duration: reduced ? 0 : 200 })} />
          <IconButton icon="plus" label="Zoom in" className={BUTTON} onClick={() => void camera()?.zoomIn({ duration: reduced ? 0 : 150 })} />
          <IconButton icon="minus" label="Zoom out" className={BUTTON} onClick={() => void camera()?.zoomOut({ duration: reduced ? 0 : 150 })} />
        </div>
      )}
      {failed && (
        <div className="absolute inset-0 flex items-center justify-center p-pad">
          <EmptyState compact icon="warn" title="The graph could not be drawn">
            {failed}. The list view shows the same nodes and links.
          </EmptyState>
        </div>
      )}
    </div>
  );
}
