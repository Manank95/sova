import type { Performance, RangeKey } from "../../api/types";
import { Pct } from "../../ui";
import type { ChartSeries } from "../../ui/lazy";

export const RANGE_OPTIONS: readonly { value: RangeKey; label: string }[] = [
  { value: "1m", label: "1 month" },
  { value: "3m", label: "3 months" },
  { value: "6m", label: "6 months" },
  { value: "ytd", label: "This year" },
  { value: "all", label: "All" },
];

type SwatchKind = "solid" | "dashed" | "area" | "baseline";

function Swatch({ kind }: { kind: SwatchKind }) {
  return (
    <svg width="18" height="8" viewBox="0 0 18 8" aria-hidden="true" className="shrink-0">
      {kind === "area" && <rect x="0" y="1" width="18" height="6" fillOpacity="0.4" className="fill-loss" />}
      {kind === "solid" && <line x1="0" x2="18" y1="4" y2="4" strokeWidth="2" className="stroke-accent" />}
      {kind === "dashed" && <line x1="0" x2="18" y1="4" y2="4" strokeWidth="1.5" strokeDasharray="4 3" className="stroke-text" />}
      {kind === "baseline" && <line x1="0" x2="18" y1="4" y2="4" strokeWidth="1.5" strokeDasharray="4 3" className="stroke-gain" />}
    </svg>
  );
}

export function SeriesKey({ name, kind, value }: { name: string; kind: SwatchKind; value: number | null | undefined }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <Swatch kind={kind} />
      {name}
      {typeof value === "number" && <Pct value={value} signed />}
    </span>
  );
}

/** The curve and its benchmark, both measured from the first point of the range
 * (`rebased_pct`, `benchmark_pct`), so they start together at 0 and share the axis honestly. */
export function seriesOf(data: Performance, name: string, withDrawdown = true): ChartSeries[] {
  const points = data.points;
  const curve = points.flatMap((point) => (point.rebased_pct === null ? [] : [{ t: point.t, value: point.rebased_pct }]));
  const benchmark = points.flatMap((point) => (point.benchmark_pct === null ? [] : [{ t: point.t, value: point.benchmark_pct }]));
  const drawdown = points.flatMap((point) => (point.drawdown_pct === null ? [] : [{ t: point.t, value: point.drawdown_pct }]));
  const out: ChartSeries[] = [{ id: name, kind: "line", tone: "accent", unit: "percent", points: curve }];
  if (benchmark.length > 1) out.push({ id: "benchmark", kind: "line", tone: "text", dashed: true, unit: "percent", points: benchmark });
  // Null / baseline twins, when a series is stored for one (none is today): measured from the
  // same first point, so they share the axis. Nothing is drawn for an empty list.
  for (const baseline of data.baselines ?? []) {
    const twin = baseline.points.flatMap((point) => (point.rebased_pct === null ? [] : [{ t: point.t, value: point.rebased_pct }]));
    if (twin.length > 1) out.push({ id: `baseline:${baseline.key}`, kind: "line", tone: "gain", dashed: true, unit: "percent", points: twin });
  }
  if (withDrawdown && drawdown.length > 1) out.push({ id: "drawdown", kind: "area", tone: "loss", unit: "percent", pane: 1, points: drawdown });
  return out;
}

/** Whether the first series has enough points to be a line. */
export const isPlotted = (series: readonly ChartSeries[]): boolean => (series[0]?.kind === "line" ? series[0].points.length : 0) > 1;
