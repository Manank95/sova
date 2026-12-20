import type { Feature, FeatureCollection, Geometry } from "geojson";
import { feature } from "topojson-client";
import type { GeometryCollection, Topology } from "topojson-specification";
import world from "../../assets/countries-110m.json";

// The world map's data side (M6): Natural Earth 110m countries (public domain, through the
// world-atlas 2.0.2 TopoJSON, ISC; bundled, never fetched), joined to the API by the ISO
// numeric code that is each feature's id; and the colour classes of the three layers, all
// from tokens. Pure, for the map, the tables and the tests.

export interface CountryShape {
  /** ISO 3166-1 numeric, the feature id; null for the three shapes Natural Earth gives no
   * code (N. Cyprus, Somaliland, Kosovo): drawn, never joined. */
  numeric: string | null;
  name: string;
  feature: Feature<Geometry, { name: string }>;
}

const topology = world as unknown as Topology<{ countries: GeometryCollection<{ name: string }> }>;

let cached: CountryShape[] | null = null;

export function countryShapes(): CountryShape[] {
  if (cached) return cached;
  const collection = feature(topology, topology.objects.countries) as unknown as FeatureCollection<Geometry, { name: string }>;
  cached = collection.features.map((item) => ({
    numeric: item.id === undefined || item.id === null ? null : String(item.id).padStart(3, "0"),
    name: item.properties?.name ?? "",
    feature: item,
  }));
  return cached;
}

/** API rows by the numeric code the map joins on. Rows whose code no shape carries are
 * returned apart, so nothing silently disappears. */
export function joinByNumeric<T extends { numeric: string }>(rows: readonly T[], shapes: readonly CountryShape[] = countryShapes()): { joined: Map<string, T>; unplaced: T[] } {
  const codes = new Set(shapes.map((shape) => shape.numeric).filter(Boolean));
  const joined = new Map<string, T>();
  const unplaced: T[] = [];
  for (const row of rows) {
    const numeric = row.numeric.padStart(3, "0");
    if (codes.has(numeric)) joined.set(numeric, row);
    else unplaced.push(row);
  }
  return { joined, unplaced };
}

// ---------------------------------------------------------------------- colours
export const NO_DATA = "url(#map-hatch)";
export const NEUTRAL = "var(--sv-raised)";

/** Five steps of one hue (info) towards the raised surface: heat, light to dark. */
export const HEAT_STEPS = [16, 32, 50, 70, 92].map((pct) => `color-mix(in oklab, var(--sv-info) ${pct}%, var(--sv-raised))`);

/** Heat class 0 .. 4 of a score against the largest one, on a square-root scale: one
 * country with ten times the news would otherwise leave every other one in the first step. */
export function heatClass(score: number, max: number): number {
  if (!(max > 0) || !(score > 0)) return 0;
  const share = Math.sqrt(Math.min(1, score / max));
  return Math.min(HEAT_STEPS.length - 1, Math.floor(share * HEAT_STEPS.length));
}

/** The score at which each heat class starts, for the legend. */
export function heatBreaks(max: number): number[] {
  return HEAT_STEPS.map((_, index) => max * (index / HEAT_STEPS.length) ** 2);
}

const ARM = [30, 60, 92];
export const GAIN_STEPS = ARM.map((pct) => `color-mix(in oklab, var(--sv-gain) ${pct}%, var(--sv-raised))`);
export const LOSS_STEPS = ARM.map((pct) => `color-mix(in oklab, var(--sv-loss) ${pct}%, var(--sv-raised))`);

/** The symmetric bound of the diverging scale: the largest move in view, at least 1 %, up to
 * a whole percent, so 0 is always the neutral middle. */
export function moveBound(values: readonly (number | null | undefined)[]): number {
  const biggest = Math.max(0, ...values.filter((value): value is number => typeof value === "number").map(Math.abs));
  return Math.max(1, Math.ceil(biggest));
}

/** A diverging fill: neutral at 0, three steps of gain above, three of loss below. */
export function moveFill(value: number | null | undefined, bound: number): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return NO_DATA;
  if (value === 0) return NEUTRAL;
  const step = Math.min(ARM.length - 1, Math.floor((Math.abs(value) / bound) * ARM.length));
  return value > 0 ? GAIN_STEPS[step]! : LOSS_STEPS[step]!;
}

export const TOUCH_STEPS = [45, 68, 92].map((pct) => `color-mix(in oklab, var(--sv-accent) ${pct}%, var(--sv-raised))`);

export function touchFill(count: number, max: number): string {
  if (!(count > 0) || !(max > 0)) return NEUTRAL;
  return TOUCH_STEPS[Math.min(TOUCH_STEPS.length - 1, Math.floor((count / max) * TOUCH_STEPS.length))]!;
}

/** "+1.25 %" / "−0.40 %": the sign is always written, colour is never the only cue. */
export function signedPct(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "no value";
  const arrow = value > 0 ? "\u25B2" : value < 0 ? "\u25BC" : "";
  const sign = value > 0 ? "+" : value < 0 ? "\u2212" : "";
  return `${arrow}${arrow ? " " : ""}${sign}${Math.abs(value).toFixed(digits)} %`;
}
