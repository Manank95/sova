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

/** The legend's words for each heat class, from the same breaks `heatClass` uses, with enough
 * decimals that the first break never reads as zero. Empty when no country has any heat. */
export function heatLabels(max: number): string[] {
  if (!(max > 0)) return [];
  const breaks = heatBreaks(max);
  const digits = breaks[1]! >= 0.05 ? 1 : breaks[1]! >= 0.005 ? 2 : 3;
  return HEAT_STEPS.map((_, index) => (index === 0 ? `below ${breaks[1]!.toFixed(digits)}` : `${breaks[index]!.toFixed(digits)} to ${(index === HEAT_STEPS.length - 1 ? max : breaks[index + 1]!).toFixed(digits)}`));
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

/** Which of the three steps of an arm a move falls in: thirds of the bound, the last closed. */
export function moveStep(value: number, bound: number): number {
  return Math.min(ARM.length - 1, Math.floor((Math.abs(value) / bound) * ARM.length));
}

/** Where each step of an arm ends, as a size of move: a third, two thirds and the bound. */
export function moveBreaks(bound: number): number[] {
  return ARM.map((_, index) => (bound * (index + 1)) / ARM.length);
}

/** A diverging fill: neutral at 0, three steps of gain above, three of loss below. */
export function moveFill(value: number | null | undefined, bound: number): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return NO_DATA;
  if (value === 0) return NEUTRAL;
  const step = moveStep(value, bound);
  return value > 0 ? GAIN_STEPS[step]! : LOSS_STEPS[step]!;
}

const trim = (value: number) => String(Number(value.toFixed(2)));

/** The legend of the diverging scale, largest loss first, each swatch worded from the breaks
 * `moveFill` uses (nothing in view is beyond the bound, so no class is open-ended). */
export function moveLegend(bound: number): { fill: string; label: string }[] {
  const breaks = moveBreaks(bound);
  const from = (index: number) => (index === 0 ? 0 : breaks[index - 1]!);
  const loss = ARM.map((_, index) => ({ fill: LOSS_STEPS[index]!, label: index === 0 ? `0 to \u2212${trim(breaks[0]!)} %` : `\u2212${trim(from(index))} to \u2212${trim(breaks[index]!)} %` })).reverse();
  const gain = ARM.map((_, index) => ({ fill: GAIN_STEPS[index]!, label: index === 0 ? `0 to +${trim(breaks[0]!)} %` : `+${trim(from(index))} to +${trim(breaks[index]!)} %` }));
  loss[0]!.label = `\u25BC ${loss[0]!.label}`;
  gain[gain.length - 1]!.label = `\u25B2 ${gain[gain.length - 1]!.label}`;
  return [...loss, ...gain];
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

/** A theme's links the map can draw: both ends are different countries with a shape. The rest
 * are counted, so the page can say how many lines are missing. */
export function drawableLinks<T extends { source: string; target: string }>(links: readonly T[], placed: ReadonlySet<string>): { drawn: T[]; undrawn: number } {
  const drawn = links.filter((link) => link.source !== link.target && placed.has(link.source) && placed.has(link.target));
  return { drawn, undrawn: links.length - drawn.length };
}
