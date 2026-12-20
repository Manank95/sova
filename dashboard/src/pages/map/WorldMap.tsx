import { geoEqualEarth, geoPath } from "d3-geo";
import type { Feature, Geometry, Polygon } from "geojson";
import { useMemo } from "react";
import type { MapLink } from "../../api/types";
import { countryShapes, NEUTRAL } from "./geo";

// The map itself: an SVG choropleth on the Equal Earth projection (areas true to size, so a
// big country does not look like more news), and the theme's links as thin curves, one per
// pair of countries and kind (inferred or computed), drawn on the flat map between the middles
// of the two countries' largest areas, so a line never wraps across the edge. Curves have no
// arrowheads: they are influence a model or code read, not something that moved. The SVG is for pointers; the table view carries the same data for the keyboard.
// The no-data hatch (`#map-hatch`) is defined once on the page (panels.HatchDefs).

const WIDTH = 960;
const HEIGHT = 470;

export interface WorldMapProps {
  /** numeric code -> fill (a token expression). Shapes not listed are drawn neutral. */
  fills: Map<string, string>;
  /** numeric code -> a short line for the pointer tooltip. */
  titles?: Map<string, string>;
  /** numeric code of the selected country. */
  selected?: string;
  onSelect: (numeric: string | undefined) => void;
  /** Theme links between two countries, by ISO alpha-2, with the alpha-2 -> numeric map. */
  links?: readonly MapLink[];
  numericOf?: (code: string) => string | undefined;
  nameOf?: (code: string) => string;
  /** Shapes with no fill entry: hatched (no data) or plain (not part of this layer). */
  missing: "hatch" | "neutral";
  label: string;
}

export interface ArcGroup {
  key: string;
  source: string;
  target: string;
  kind: MapLink["kind"];
  count: number;
  weight: number;
  relations: string[];
}

/** The theme's links, one group per pair of countries and kind: a pair with nine links is one
 * line, its count in the stroke and the tooltip. */
export function arcGroups(links: readonly MapLink[]): ArcGroup[] {
  const groups = new Map<string, ArcGroup>();
  for (const link of links) {
    const [a, b] = [link.source, link.target].sort();
    const key = `${a}|${b}|${link.kind}`;
    const group = groups.get(key) ?? { key, source: link.source, target: link.target, kind: link.kind, count: 0, weight: 0, relations: [] };
    group.count += 1;
    group.weight = Math.max(group.weight, link.weight ?? 0.5);
    if (!group.relations.includes(link.relation)) group.relations.push(link.relation);
    groups.set(key, group);
  }
  return [...groups.values()].sort((x, y) => y.count - x.count || x.key.localeCompare(y.key));
}

/** The largest polygon of a country (Alaska and Hawaii do not pull the US middle away). */
function mainland(feature: Feature<Geometry, { name: string }>, area: (shape: Feature) => number): Feature {
  if (feature.geometry.type !== "MultiPolygon") return feature;
  const parts = feature.geometry.coordinates.map((coordinates) => ({ type: "Feature" as const, properties: {}, geometry: { type: "Polygon", coordinates } as Polygon }));
  return parts.reduce((best, part) => (area(part) > area(best) ? part : best), parts[0]!);
}

export function WorldMap({ fills, titles, selected, onSelect, links = [], numericOf, nameOf = (code) => code, missing, label }: WorldMapProps) {
  const shapes = countryShapes();
  // The projection, the 177 outlines and the middles are the same for every render of the page.
  const { sphere, outlines, middles } = useMemo(() => {
    const projection = geoEqualEarth().fitExtent(
      [
        [4, 4],
        [WIDTH - 4, HEIGHT - 4],
      ],
      { type: "FeatureCollection", features: shapes.map((shape) => shape.feature) },
    );
    const draw = geoPath(projection);
    // Middles on the flat map: a curve between two of them never crosses the map's edge.
    const middle = new Map<string, [number, number]>();
    for (const shape of shapes) if (shape.numeric) middle.set(shape.numeric, draw.centroid(mainland(shape.feature, (part) => draw.area(part))));
    return { sphere: draw({ type: "Sphere" }) ?? "", outlines: shapes.map((shape) => draw(shape.feature) ?? ""), middles: middle };
  }, [shapes]);

  const arcs = arcGroups(links)
    .map((group) => {
      const a = middles.get(numericOf?.(group.source) ?? "");
      const b = middles.get(numericOf?.(group.target) ?? "");
      // No line for a pair the map cannot place, or from a country to itself.
      if (group.source === group.target || !a || !b || !a.every(Number.isFinite) || !b.every(Number.isFinite)) return null;
      const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
      const length = Math.hypot(dx, dy) || 1;
      // Computed links bend one way and inferred ones the other, so a pair with both shows two.
      const bend = length * 0.18 * (group.kind === "computed" ? 1 : -1);
      const control = [(a[0] + b[0]) / 2 - (dy / length) * bend, (a[1] + b[1]) / 2 + (dx / length) * bend];
      const d = `M${a[0].toFixed(1)},${a[1].toFixed(1)} Q${control[0]!.toFixed(1)},${control[1]!.toFixed(1)} ${b[0].toFixed(1)},${b[1].toFixed(1)}`;
      const title = `${nameOf(group.source)} and ${nameOf(group.target)}: ${group.count} ${group.kind} ${group.count === 1 ? "link" : "links"} (${group.relations.map((relation) => relation.replace(/_/g, " ")).join(", ")}), weight up to ${group.weight.toFixed(2)}`;
      return { group, d, title };
    })
    .filter((arc): arc is { group: ArcGroup; d: string; title: string } => arc !== null);

  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={label} className="block h-auto w-full select-none" onClick={() => onSelect(undefined)}>
      <path d={sphere} style={{ fill: "var(--sv-bg)", stroke: "var(--sv-line)", strokeWidth: 0.5 }} />
      <g>
        {shapes.map((shape, index) => {
          const fill = shape.numeric ? fills.get(shape.numeric) : undefined;
          const on = shape.numeric !== null && shape.numeric === selected;
          return (
            <path
              key={shape.numeric ?? `x${index}`}
              d={outlines[index]}
              data-country={shape.numeric ?? undefined}
              data-filled={fill ? "yes" : missing}
              onClick={(event) => {
                event.stopPropagation();
                onSelect(shape.numeric ?? undefined);
              }}
              style={{ fill: fill ?? (missing === "hatch" ? "url(#map-hatch)" : NEUTRAL), stroke: on ? "var(--sv-signal)" : "var(--sv-bg)", strokeWidth: on ? 1.6 : 0.5, cursor: shape.numeric ? "pointer" : "default" }}
            >
              <title>{shape.numeric ? (titles?.get(shape.numeric) ?? shape.name) : `${shape.name}: no ISO code, not joined`}</title>
            </path>
          );
        })}
      </g>
      {arcs.length > 0 && (
        <g style={{ fill: "none" }}>
          {arcs.map(({ group, d, title }) => (
            <path
              key={group.key}
              d={d}
              data-link={group.kind}
              data-count={group.count}
              style={{
                stroke: "var(--sv-text)",
                strokeWidth: Math.min(5, 0.8 + 0.9 * Math.sqrt(group.count)),
                strokeDasharray: group.kind === "inferred" ? "5 4" : undefined,
                strokeOpacity: group.kind === "computed" ? 0.9 : 0.75,
                strokeLinecap: "round",
                pointerEvents: "visibleStroke",
              }}
            >
              <title>{title}</title>
            </path>
          ))}
        </g>
      )}
    </svg>
  );
}
