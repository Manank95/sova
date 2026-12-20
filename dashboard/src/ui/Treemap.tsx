import { hierarchy, treemap, treemapSquarify, type HierarchyRectangularNode } from "d3-hierarchy";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import { cx } from "./cx";

export interface TreemapDatum {
  id: string;
  label: string;
  /** Size of a leaf, in any one unit (percent of equity). Branches are the sum of their leaves. */
  weight: number | null;
  /** A signed change that tints a leaf: gain or loss, stronger with size. Null stays neutral. */
  change?: number | null;
  /** One line for the hover title: the value and the change in words. */
  detail?: string;
  children?: TreemapDatum[];
}

interface TreemapProps {
  root: TreemapDatum;
  /** Names the figure for screen readers. */
  label: string;
  /** Called with a leaf that was clicked or activated from the keyboard. */
  onSelect?: (leaf: TreemapDatum) => void;
  /** Which leaves can be opened. */
  selectable?: (leaf: TreemapDatum) => boolean;
  /** The change at which the tint is strongest. */
  changeScale?: number;
}

// The drawing space follows the screen so text keeps a readable size: a wide box on a desk,
// a tall one on a phone (where the SVG is about 350 px across). Labels are 15 units on the
// desk (about 10.5 px drawn) and 14 on the phone (about 12 px); one that does not fit its tile
// is left out, never shrunk.
const DESK = { width: 1000, height: 420, font: 15, header: 22 };
const SMALL = { width: 400, height: 520, font: 14, header: 20 };

type Node = HierarchyRectangularNode<TreemapDatum>;

/**
 * Nested rectangles sized by weight: the book split into strategies, each into markets, each
 * into positions. Leaves are tinted by their change on a two-hue scale around a neutral
 * surface, and say the direction in words in their title. Layout by d3-hierarchy; own SVG on
 * token utilities.
 */
export function Treemap({ root, label, onSelect, selectable = () => true, changeScale = 5 }: TreemapProps) {
  const phone = useMediaQuery(PHONE);
  const { width: WIDTH, height: HEIGHT, font, header: HEADER } = phone ? SMALL : DESK;
  const wide = (node: { x0: number; x1: number; data: TreemapDatum }) => node.x1 - node.x0 > node.data.label.length * font * 0.6 + 10;
  // A market gets its own heading only inside a tile with room to spare for it.
  const marketHeading = (node: Node) => node.depth === 2 && Boolean(node.children) && node.y1 - node.y0 > HEADER * 4 && wide(node);
  const tree = hierarchy(root)
    .sum((node) => (node.children?.length ? 0 : Math.max(0, node.weight ?? 0)))
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
  const laid = treemap<TreemapDatum>()
    .tile(treemapSquarify)
    .size([WIDTH, HEIGHT])
    .paddingOuter(2)
    .paddingInner(2)
    .paddingTop((node) => ((node.depth === 1 && node.children) || marketHeading(node) ? HEADER : 0))(tree);
  const groups = laid.descendants().filter((node) => (node.depth === 1 && node.children) || marketHeading(node));
  const leaves = laid.leaves().filter((node) => node.x1 - node.x0 > 0.5 && node.y1 - node.y0 > 0.5);

  const rect = (node: Node) => ({ x: node.x0, y: node.y0, width: node.x1 - node.x0, height: node.y1 - node.y0 });
  const fits = (node: Node) => wide(node) && node.y1 - node.y0 > font + 6;

  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="group" aria-label={label} className="block h-auto w-full font-data">
      {groups.map((node) => (
        <g key={node.data.id}>
          <rect {...rect(node)} className="fill-bg" />
          {fits(node) && (
            <text x={node.x0 + 5} y={node.y0 + font + 1} fontSize={font} className="fill-muted">
              {node.data.label}
            </text>
          )}
        </g>
      ))}
      {leaves.map((node) => {
        const change = node.data.change;
        const strength = change === null || change === undefined ? 0 : Math.min(1, Math.abs(change) / changeScale);
        const open = onSelect && selectable(node.data);
        const box = rect(node);
        return (
          <g
            key={node.data.id}
            data-role="leaf"
            role={open ? "button" : undefined}
            tabIndex={open ? 0 : undefined}
            aria-label={open ? `${node.data.label}. ${node.data.detail ?? ""}` : undefined}
            onClick={open ? () => onSelect(node.data) : undefined}
            onKeyDown={
              open
                ? (event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      onSelect(node.data);
                    }
                  }
                : undefined
            }
            className={cx(open && "cursor-pointer")}
          >
            <title>{node.data.detail ? `${node.data.label}: ${node.data.detail}` : node.data.label}</title>
            <rect {...box} className="fill-raised" />
            {strength > 0 && <rect {...box} fillOpacity={0.15 + 0.4 * strength} className={(change ?? 0) >= 0 ? "fill-gain" : "fill-loss"} />}
            {fits(node) && (
              <text x={node.x0 + 5} y={node.y0 + font + 2} fontSize={font} className="pointer-events-none fill-text">
                {node.data.label}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}
