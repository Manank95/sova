import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { GraphNeighborhood, GraphNode, GraphNodeType } from "../../api/types";
import { formatShortStamp } from "../../lib/format";
import { cx, InjectionFlag, Untrusted } from "../../ui";
import { flowOf, pathOf, type Flow } from "./flow";
import { TypeGlyph } from "./parts";

const HEAD: Record<GraphNodeType, { title: string; reads: string }> = {
  entity: { title: "Names", reads: "Who and what is involved" },
  event: { title: "Stories", reads: "What happened to them" },
  theme: { title: "Themes", reads: "What it adds up to" },
  prediction: { title: "Calls", reads: "What the desk expects" },
};
/** Colour says the kind, and nothing else. */
const COLOUR: Record<GraphNodeType, string> = { event: "var(--sv-cat-1)", entity: "var(--sv-cat-2)", theme: "var(--sv-cat-3)", prediction: "var(--sv-cat-4)" };

const ROW = 80;
const GAP = 10;
const STEP = ROW + GAP;
/** Up to this many rows a short column sits in the middle of the tallest; past it, at the top. */
const CENTRED = 8;

/** "HYG down · 0.60" is how the graph names a call: the figure is its stated chance. */
const CHANCE = / · (0\.\d+|1\.0+)$/;

function under(node: GraphNode, flow: Flow): string {
  if (node.type === "prediction") {
    const chance = CHANCE.exec(node.label)?.[1];
    return chance ? `${Math.round(Number(chance) * 100)}% likely` : "";
  }
  if (node.type === "event") return node.time ? formatShortStamp(node.time) : "";
  const stories = new Set(flow.columns.find((column) => column.type === "event")?.nodes.map((entry) => entry.key));
  const n = flow.links.filter((link) => (link.from === node.key && stories.has(link.to)) || (link.to === node.key && stories.has(link.from))).length;
  return n > 0 ? `${n} of these stories` : "";
}

interface FlowViewProps {
  data: GraphNeighborhood;
  /** Rows per column. */
  rows: number;
  /** Only what is closest to the start. */
  near: boolean;
  selected: string | undefined;
  onSelect: (key: string) => void;
}

interface Spot {
  column: number;
  left: number;
  right: number;
  y: number;
}

/**
 * The graph as columns, read from left to right: the names involved, the stories about them, the
 * theme they add up to, the calls made on it. Pointing at an item, focusing it or choosing it
 * lights everything that leads to it and everything it leads to. Ordinary buttons and lines, no
 * canvas; one tab stop per column, the arrow keys move between items.
 */
export function FlowView({ data, rows, near, selected, onSelect }: FlowViewProps) {
  const flow = useMemo(() => flowOf(data, rows, { near, keep: selected }), [data, rows, near, selected]);
  const [over, setOver] = useState<string | null>(null);
  /** Where the Tab key enters each column: the item last focused there. */
  const [stops, setStops] = useState<Partial<Record<GraphNodeType, string>>>({});
  const lit = over ?? (selected && selected !== data.start ? selected : null);
  const path = useMemo(() => (lit ? pathOf(flow, lit) : null), [flow, lit]);
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth);
    measure();
    const sizes = new ResizeObserver(measure);
    sizes.observe(element);
    return () => sizes.disconnect();
  }, []);

  const count = flow.columns.length;
  const tallest = Math.max(0, ...flow.columns.map((column) => column.nodes.length));
  const height = Math.max(0, tallest * STEP - GAP);
  const gutter = Math.max(36, Math.min(96, width * 0.07));
  const span = count > 0 ? (width - gutter * (count - 1)) / count : 0;
  const tops = flow.columns.map((column) => (tallest > CENTRED ? 0 : ((tallest - column.nodes.length) * STEP) / 2));
  const at = new Map<string, Spot>();
  flow.columns.forEach((entry, column) => {
    const left = column * (span + gutter);
    entry.nodes.forEach((node, row) => at.set(node.key, { column, left, right: left + span, y: tops[column]! + row * STEP + ROW / 2 }));
  });

  /** A link to the next column is one curve. One that passes a column goes through the gap
   * between two of its cards, so it never looks as if it came out of a card it only passes. */
  const route = (a: Spot, b: Spot): string => {
    let [x, y] = [a.right, a.y];
    let d = `M${x} ${y}`;
    const curve = (toX: number, toY: number) => {
      const bend = (toX - x) / 2;
      d += `C${x + bend} ${y} ${toX - bend} ${toY} ${toX} ${toY}`;
      [x, y] = [toX, toY];
    };
    for (let column = a.column + 1; column < b.column; column += 1) {
      const left = column * (span + gutter);
      const cards = flow.columns[column]!.nodes.length;
      const straight = y + (b.y - y) / (b.column - column + 1);
      const gap = Math.max(0, Math.min(cards, Math.round((straight - tops[column]! + GAP / 2) / STEP)));
      curve(left, tops[column]! + gap * STEP - GAP / 2);
      d += `H${left + span}`;
      x = left + span;
    }
    curve(b.left, b.y);
    return d;
  };

  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const move = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[event.key];
    const here = (document.activeElement as HTMLElement | null)?.dataset.flow;
    const spot = here ? at.get(here) : undefined;
    if (!move || !spot) return;
    event.preventDefault();
    const column = flow.columns[spot.column + move[0]!];
    if (!column) return;
    const row = move[0] === 0 ? column.nodes.findIndex((node) => node.key === here) + move[1]! : column.nodes.reduce((best, node, index) => (Math.abs(at.get(node.key)!.y - spot.y) < Math.abs(at.get(column.nodes[best]!.key)!.y - spot.y) ? index : best), 0);
    const next = column.nodes[row];
    if (next) box.current?.querySelector<HTMLElement>(`[data-flow="${CSS.escape(next.key)}"]`)?.focus();
  };

  return (
    <div className="sv-scroll relative overflow-x-auto p-pad">
      <div ref={box} className="flex min-w-[40rem] flex-col gap-3" onPointerLeave={() => setOver(null)} onKeyDown={onKey}>
        <div className="flex" style={{ gap: gutter }}>
          {flow.columns.map((entry) => (
            <div key={entry.type} className="min-w-0 flex-1">
              <h3 className="m-0 flex items-center gap-1.5 text-ui font-semibold">
                <span style={{ color: COLOUR[entry.type] }} className="inline-flex">
                  <TypeGlyph type={entry.type} />
                </span>
                {HEAD[entry.type].title}
                <span className="font-normal text-muted">{entry.nodes.length < entry.total ? `${entry.nodes.length} of ${entry.total}` : entry.total}</span>
              </h3>
              <p className="m-0 text-data text-muted">{HEAD[entry.type].reads}</p>
            </div>
          ))}
        </div>
        <div className="relative" style={{ height }}>
          {width > 0 && (
            <svg width={width} height={height + GAP} aria-hidden="true" className="absolute inset-x-0 -top-0 overflow-visible">
              {flow.links.map((link) => {
                const on = path?.links.has(link.id);
                const own = link.from === data.start || link.to === data.start;
                return (
                  <path
                    key={link.id}
                    d={route(at.get(link.from)!, at.get(link.to)!)}
                    fill="none"
                    stroke={on ? "var(--sv-text)" : "var(--sv-muted)"}
                    strokeWidth={1 + 1.5 * link.weight}
                    // Dashes over dashes read as noise: they appear on the lit path only.
                    strokeDasharray={on && link.inferred ? "4 4" : undefined}
                    className="transition-opacity duration-150 ease-out"
                    style={{ opacity: on ? 0.9 : path ? 0.06 : own ? 0.6 : 0.25 }}
                  />
                );
              })}
            </svg>
          )}
          {flow.columns.map((entry, column) => (
            <ul key={entry.type} aria-label={HEAD[entry.type].title} className="m-0 list-none p-0">
              {entry.nodes.map((node, index) => {
                const quiet = path && !path.nodes.has(node.key);
                const stop = entry.nodes.some((other) => other.key === stops[entry.type]) ? stops[entry.type] === node.key : index === 0;
                const line = under(node, flow);
                return (
                  <li key={node.key} className="absolute" style={{ left: `calc(${column} * (100% + ${gutter}px) / ${count})`, top: at.get(node.key)!.y - ROW / 2, width: `calc((100% - ${gutter * (count - 1)}px) / ${count})`, height: ROW }}>
                    <button
                      type="button"
                      data-flow={node.key}
                      tabIndex={stop ? 0 : -1}
                      aria-pressed={node.key === selected}
                      onPointerEnter={(event) => event.pointerType === "mouse" && setOver(node.key)}
                      onFocus={() => {
                        setOver(node.key);
                        setStops((held) => ({ ...held, [entry.type]: node.key }));
                      }}
                      onBlur={() => setOver(null)}
                      onClick={() => onSelect(node.key)}
                      style={{ borderLeftColor: COLOUR[entry.type] }}
                      className={cx("flex size-full flex-col justify-center gap-0.5 overflow-hidden rounded-control border border-l-4 bg-surface px-2.5 text-left hover:bg-raised", node.key === selected ? "border-text" : "border-line")}
                    >
                      <span className={cx("flex min-w-0 flex-col gap-0.5 transition-opacity duration-150 ease-out", quiet && "opacity-35")}>
                        <span className={cx("text-data [overflow-wrap:anywhere]", node.needs_human_review || node.key === data.start ? "line-clamp-2" : "line-clamp-3")}>
                          <Untrusted>{node.type === "prediction" ? node.label.replace(CHANCE, "") : node.label}</Untrusted>
                        </span>
                        {node.needs_human_review ? (
                          <InjectionFlag />
                        ) : (
                          (line || node.key === data.start) && (
                            <span className="truncate text-meta text-muted">
                              {node.key === data.start && <span className="font-semibold text-text">Start{line && ", "}</span>}
                              {line}
                            </span>
                          )
                        )}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          ))}
        </div>
      </div>
    </div>
  );
}

/** What the lines mean here; the column heads already say what the colours are. */
export const FlowLegend = () => <p className="m-0 text-data text-muted">A thicker line is a stronger link. On a lit path, a dashed line was inferred by a model and a solid one found by code. Links between two things in the same column are left out; the list has them.</p>;
