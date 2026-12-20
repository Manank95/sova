import { useEffect, useRef, useState } from "react";
import Sigma, { DEFAULT_STYLES } from "sigma";
import { layerDashed, layerFill, layerPlain, sdfCircle, sdfDiamond, sdfSquare, sdfTriangle } from "sigma/rendering";
import type { GraphNeighborhood } from "../../api/types";
import { useReducedMotion } from "../../lib/useMediaQuery";
import { useTheme } from "../../theme/ThemeProvider";
import { EmptyState } from "../../ui";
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

/** Labels at the first zoom: the biggest nodes only; the others appear as you zoom in. */
const LABELS_AT_START = 24;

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
  const sigmaRef = useRef<Sigma<NodeAttributes, EdgeAttributes> | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const { theme } = useTheme();
  const reduced = useReducedMotion();
  const select = useRef(onSelect);
  select.current = onSelect;
  // Read when the graph is drawn again (a theme change), so the selection keeps its ring.
  const chosen = useRef(selected);
  chosen.current = selected;
  const supported = webglAvailable();

  useEffect(() => {
    if (!supported || !container.current) return;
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
        const scale = Math.max(0.55, Math.min(1, container.current.clientWidth / 1000));
        paint(graph, communities, ink);
        // The size of the LABELS_AT_START-th biggest node, as drawn: smaller ones get a label
        // once zooming makes them that big.
        const sizes = graph.mapNodes((_, attrs) => attrs.size * scale).sort((a, b) => b - a);
        const threshold = Math.max(8, (sizes[Math.min(sizes.length, LABELS_AT_START) - 1] ?? 8) - 0.01);
        const dim = (highlighted: boolean, anyHighlighted: boolean, colour: string) => (anyHighlighted && !highlighted ? ink.line : colour);
        // A hovered node's own links come forward in the text ink.
        const lift = (highlighted: boolean, anyHighlighted: boolean, colour: string) => (!anyHighlighted ? colour : highlighted ? ink.text : ink.line);
        const sigma = new Sigma<NodeAttributes, EdgeAttributes>(graph, container.current, {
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
                labelVisibility: (attrs: NodeArg, state: ItemState) => (state.isHovered || state.isHighlighted || attrs.selected ? "visible" : "auto"),
                backdropVisibility: (attrs: NodeArg, state: ItemState) => (state.isHovered || attrs.selected ? "visible" : "hidden"),
                backdropColor: ink.surface,
                backdropShadowColor: TRANSPARENT,
                backdropBorderColor: (attrs: NodeArg) => (attrs.selected ? ink.signal : ink.line),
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
        sigma.on("enterNode", ({ node }) => {
          const near = new Set([node, ...graph.neighbors(node)]);
          sigma.setNodesState([...near], { isHighlighted: true });
          sigma.setEdgesState(graph.edges(node), { isHighlighted: true });
        });
        sigma.on("leaveNode", () => {
          sigma.setNodesState(graph.nodes(), { isHighlighted: false });
          sigma.setEdgesState(graph.edges(), { isHighlighted: false });
        });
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
  }, [data, layout, supported, theme.mode, theme.palette, theme.font, reduced]);

  // Selection changes the node's attribute only: no new layout.
  useEffect(() => {
    const sigma = sigmaRef.current;
    if (!sigma || !ready) return;
    const graph = sigma.getGraph();
    graph.forEachNode((key, attrs) => {
      const on = key === selected;
      if (Boolean(attrs.selected) !== on) graph.setNodeAttribute(key, "selected", on);
    });
  }, [selected, ready]);

  if (!supported) {
    return (
      <EmptyState compact icon="info" title="This browser cannot draw the graph">
        Drawing needs WebGL 2, which this browser does not offer. The list view shows the same nodes and links.
      </EmptyState>
    );
  }
  return (
    <div className={className} style={{ position: "relative" }}>
      <div
        ref={container}
        role="img"
        aria-label={`Graph of ${data.nodes.length} nodes and ${data.edges.length} links. The canvas is drawn for pointers; the list view and the panel beside it have the same nodes and links for the keyboard.`}
        className="size-full"
      />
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
