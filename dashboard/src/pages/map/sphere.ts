import { geoDistance, geoGraticule10, geoInterpolate } from "d3-geo";
import type { Position } from "geojson";
import { countryBorders, countryPlaces, type LonLat } from "./geo";

// The outlines as points on a unit sphere, worked out once, and how they are put on the
// screen. d3's own path clips and resamples every line again for every frame: 17 ms of script a
// frame when measured, against 3 ms for turning ready points, and the globe must keep up with
// a finger.

/** x, y, z per point. */
export type Line = Float64Array;

/** A segment longer than this gets points in between, so it curves with the globe. */
const LONGEST = (4 * Math.PI) / 180;

export function toLine(points: readonly Position[]): Line {
  const out: number[] = [];
  const push = ([lon, lat]: LonLat) => {
    const [a, b] = [(lon * Math.PI) / 180, (lat * Math.PI) / 180];
    out.push(Math.cos(b) * Math.cos(a), Math.cos(b) * Math.sin(a), Math.sin(b));
  };
  points.forEach((point, index) => {
    const before = points[index - 1] as LonLat | undefined;
    if (before) {
      const steps = Math.ceil(geoDistance(before, point as LonLat) / LONGEST);
      const between = steps > 1 ? geoInterpolate(before, point as LonLat) : null;
      for (let i = 1; i < steps; i += 1) push(between!(i / steps));
    }
    push(point as LonLat);
  });
  return Float64Array.from(out);
}

let rings: Line[][] | null = null;
/** A country's rings, by its index in `countryPlaces()`. */
export function countryRings(index: number): Line[] {
  rings ??= countryPlaces().map(({ shape }) => {
    const { geometry } = shape.feature;
    const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : geometry.type === "Polygon" ? [geometry.coordinates] : [];
    return polygons.flat().map(toLine);
  });
  return rings[index] ?? [];
}

let borderLines: Line[] | null = null;
export const borders = (): Line[] => (borderLines ??= countryBorders().coordinates.map(toLine));
let gridLines: Line[] | null = null;
export const grid = (): Line[] => (gridLines ??= geoGraticule10().coordinates.map(toLine));

/** Where the globe is on the screen and which way it is turned. */
export interface Turn {
  cx: number;
  cy: number;
  r: number;
  sinLon: number;
  cosLon: number;
  sinLat: number;
  cosLat: number;
}

export function turnTo(lon: number, lat: number, cx: number, cy: number, r: number): Turn {
  const [a, b] = [(lon * Math.PI) / 180, (lat * Math.PI) / 180];
  return { cx, cy, r, sinLon: Math.sin(a), cosLon: Math.cos(a), sinLat: Math.sin(b), cosLat: Math.cos(b) };
}

type PathTarget = Pick<CanvasRenderingContext2D, "moveTo" | "lineTo" | "arc" | "closePath">;

/** A line, only where it is on the near side. */
export function traceLine(ctx: PathTarget, line: Line, turn: Turn): void {
  const { cx, cy, r, sinLon, cosLon, sinLat, cosLat } = turn;
  let down = false;
  for (let i = 0; i < line.length; i += 3) {
    const [x, y, z] = [line[i]!, line[i + 1]!, line[i + 2]!];
    const towards = x * cosLon + y * sinLon;
    if (towards * cosLat + z * sinLat < 0) {
      down = false;
      continue;
    }
    const sx = cx + (y * cosLon - x * sinLon) * r;
    const sy = cy - (z * cosLat - towards * sinLat) * r;
    if (down) ctx.lineTo(sx, sy);
    else ctx.moveTo(sx, sy);
    down = true;
  }
}

/** A closed ring to fill. Points on the far side are pulled straight out to the rim, so a
 * country half over the edge is closed along the rim and not across the globe. */
export function traceRing(ctx: PathTarget, ring: Line, turn: Turn): void {
  const { cx, cy, r, sinLon, cosLon, sinLat, cosLat } = turn;
  let angle: number | null = null;
  for (let i = 0; i < ring.length; i += 3) {
    const [x, y, z] = [ring[i]!, ring[i + 1]!, ring[i + 2]!];
    const towards = x * cosLon + y * sinLon;
    let right = y * cosLon - x * sinLon;
    let up = z * cosLat - towards * sinLat;
    let next: number | null = null;
    if (towards * cosLat + z * sinLat < 0) {
      const out = Math.hypot(right, up) || 1;
      right /= out;
      up /= out;
      next = Math.atan2(-up, right);
    }
    if (i === 0) ctx.moveTo(cx + right * r, cy - up * r);
    else {
      if (next !== null && angle !== null) {
        const by = Math.atan2(Math.sin(next - angle), Math.cos(next - angle));
        if (Math.abs(by) > 0.1) ctx.arc(cx, cy, r, angle, angle + by, by < 0);
      }
      ctx.lineTo(cx + right * r, cy - up * r);
    }
    angle = next;
  }
  ctx.closePath();
}
