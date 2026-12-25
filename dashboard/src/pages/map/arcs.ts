import { geoDistance, geoInterpolate } from "d3-geo";
import type { MapLink } from "../../api/types";
import type { LonLat } from "./geo";

// A theme's links as arcs over the globe: how they are grouped, what they say, and the points
// they pass through. Pure, for the globe, the page and the tests.

export interface ArcGroup {
  key: string;
  /** The way most of the group's links point: from the cause to what it affects. */
  source: string;
  target: string;
  kind: MapLink["kind"];
  count: number;
  /** How many of them point the other way. */
  back: number;
  weight: number;
  relations: string[];
}

/** One group per pair of countries and kind: a pair with nine links is one arc, its count in
 * the thickness and the readout. */
export function arcGroups(links: readonly MapLink[]): ArcGroup[] {
  const groups = new Map<string, ArcGroup>();
  for (const link of links) {
    const [a, b] = [link.source, link.target].sort() as [string, string];
    const key = `${a}|${b}|${link.kind}`;
    const group = groups.get(key) ?? { key, source: a, target: b, kind: link.kind, count: 0, back: 0, weight: 0, relations: [] };
    group.count += 1;
    if (link.source !== a) group.back += 1;
    group.weight = Math.max(group.weight, link.weight ?? 0.5);
    if (!group.relations.includes(link.relation)) group.relations.push(link.relation);
    groups.set(key, group);
  }
  return [...groups.values()]
    .map((group) => (group.back * 2 > group.count ? { ...group, source: group.target, target: group.source, back: group.count - group.back } : group))
    .sort((x, y) => y.count - x.count || x.key.localeCompare(y.key));
}

export function arcTitle(group: ArcGroup, nameOf: (code: string) => string): string {
  const names = group.back > 0 ? `${nameOf(group.source)} and ${nameOf(group.target)}, both ways` : `${nameOf(group.source)} to ${nameOf(group.target)}`;
  return `${names}: ${group.count} ${group.kind} ${group.count === 1 ? "link" : "links"} (${group.relations.map((relation) => relation.replace(/_/g, " ")).join(", ")})`;
}

export interface GlobeArc {
  key: string;
  kind: MapLink["kind"];
  count: number;
  twoWay: boolean;
  title: string;
  /** The numeric codes of its two countries. */
  ends: readonly [string, string];
  path: ArcPath;
}

/** A great circle as unit vectors that rise off the surface: x, y, z per point. */
export interface ArcPath {
  points: Float64Array;
  /** Its length on the sphere, in radians. */
  length: number;
}

export const ARC_STEPS = 96;

/** Longer arcs rise higher, so a crowd of links to one country fans out. `lift` keeps the
 * computed and the inferred arc of one pair apart. */
export function arcPath(from: LonLat, to: LonLat, lift = 1): ArcPath {
  const at = geoInterpolate(from, to);
  const length = geoDistance(from, to);
  const height = lift * (0.03 + 0.3 * (length / Math.PI));
  const points = new Float64Array((ARC_STEPS + 1) * 3);
  for (let i = 0; i <= ARC_STEPS; i += 1) {
    const t = i / ARC_STEPS;
    const [lon, lat] = at(t);
    const [a, b] = [(lon * Math.PI) / 180, (lat * Math.PI) / 180];
    const r = 1 + height * Math.sin(Math.PI * t);
    points[i * 3] = r * Math.cos(b) * Math.cos(a);
    points[i * 3 + 1] = r * Math.cos(b) * Math.sin(a);
    points[i * 3 + 2] = r * Math.sin(b);
  }
  return { points, length };
}

/** The width of an arc at `t` (0 at its start, 1 at its end): it thickens the way it points,
 * and is even when it points both ways. */
export function arcWidth(count: number, twoWay: boolean, t: number): number {
  const full = Math.min(5, 1.4 + 0.9 * Math.sqrt(count));
  return twoWay ? full * 0.7 : full * (0.25 + 0.75 * t);
}
