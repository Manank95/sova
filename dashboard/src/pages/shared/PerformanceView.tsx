import type { UseQueryResult } from "@tanstack/react-query";
import { useMemo } from "react";
import { explainError } from "../../api/errors";
import type { Performance, RangeKey } from "../../api/types";
import { formatDate, formatPct } from "../../lib/format";
import { EmptyState, ErrorState, Icon, MoneyText, Pct, Segmented, Skeleton, Stat } from "../../ui";
import { TimeChart, type ChartSeries } from "../../ui/lazy";

const RANGE_OPTIONS: readonly { value: RangeKey; label: string }[] = [
  { value: "1m", label: "1 month" },
  { value: "3m", label: "3 months" },
  { value: "6m", label: "6 months" },
  { value: "ytd", label: "This year" },
  { value: "all", label: "All" },
];

function Swatch({ kind }: { kind: "solid" | "dashed" | "area" | "baseline" }) {
  return (
    <svg width="18" height="8" viewBox="0 0 18 8" aria-hidden="true" className="shrink-0">
      {kind === "area" && <rect x="0" y="1" width="18" height="6" fillOpacity="0.4" className="fill-loss" />}
      {kind === "solid" && <line x1="0" x2="18" y1="4" y2="4" strokeWidth="2" className="stroke-accent" />}
      {kind === "dashed" && <line x1="0" x2="18" y1="4" y2="4" strokeWidth="1.5" strokeDasharray="4 3" className="stroke-text" />}
      {kind === "baseline" && <line x1="0" x2="18" y1="4" y2="4" strokeWidth="1.5" strokeDasharray="4 3" className="stroke-gain" />}
    </svg>
  );
}

function Legend({ name, kind, value }: { name: string; kind: "solid" | "dashed" | "area" | "baseline"; value: number | null | undefined }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <Swatch kind={kind} />
      {name}
      {typeof value === "number" && <Pct value={value} signed />}
    </span>
  );
}

function seriesOf(data: Performance, name: string): ChartSeries[] {
  const points = data.points;
  // Both lines are measured from the first point of the range (`rebased_pct`, `benchmark_pct`),
  // so they start together at 0 and share the axis honestly.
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
  if (drawdown.length > 1) out.push({ id: "drawdown", kind: "area", tone: "loss", unit: "percent", pane: 1, points: drawdown });
  return out;
}

function Figures({ data }: { data: Performance }) {
  const stats = data.stats;
  return (
    <dl className="m-0 grid grid-cols-2 gap-x-8 gap-y-3 sm:flex sm:flex-wrap">
      <Stat label="Return over the range" sub={<>against <MoneyText value={data.denominator} /></>}>
        <Pct value={stats.return_pct} signed />
      </Stat>
      <Stat label="Deepest drawdown">
        <Pct value={stats.max_drawdown_pct} signed />
      </Stat>
      <Stat label="Sharpe" sub={`${stats.sharpe_n} daily returns`}>
        {stats.sharpe === null ? <span className="text-muted">too few days</span> : stats.sharpe.toFixed(2)}
      </Stat>
      <Stat label="Winning closed lots" sub={`${stats.closed_lots} closed, all time`}>
        {stats.hit_rate === null ? <span className="text-muted">none closed</span> : formatPct(stats.hit_rate * 100, 0)}
      </Stat>
      <Stat label="Turnover" sub={<><MoneyText value={stats.traded} /> in {stats.trades} fills</>}>
        <Pct value={stats.turnover_pct} digits={1} />
      </Stat>
      <Stat label="Fees">
        <MoneyText value={stats.fees} digits={2} />
      </Stat>
    </dl>
  );
}

interface PerformanceViewProps {
  result: UseQueryResult<Performance>;
  /** What the curve is: "Equity" or the strategy key. */
  name: string;
  range: RangeKey;
  onRange: (range: RangeKey) => void;
}

/**
 * A return curve against its benchmark with the drawdown under it, the range's figures, and
 * the server's own words on what the series is and what it lacks. Both lines are returns since
 * the first point of the range and share one percent axis; the drawdown has its own pane. The
 * since-inception return appears only in the points table, under that name.
 */
export function PerformanceView({ result, name, range, onRange }: PerformanceViewProps) {
  const { data, error, isPending, refetch } = result;
  const series = useMemo(() => (data ? seriesOf(data, name) : []), [data, name]);
  const last = data?.points[data.points.length - 1];
  const plotted = (series[0]?.kind === "line" ? series[0].points.length : 0) > 1;

  return (
    <div className="flex flex-col gap-gap">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Segmented label="Range" value={range} onChange={onRange} options={RANGE_OPTIONS} />
        {data && plotted && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-data text-data">
            <Legend name={`${name}, since ${formatDate(data.points[0]!.t)}`} kind="solid" value={last?.rebased_pct} />
            {data.benchmark && series.some((entry) => entry.id === "benchmark") && <Legend name={`${data.benchmark}, same dates`} kind="dashed" value={last?.benchmark_pct} />}
            {(data.baselines ?? [])
              .filter((baseline) => series.some((entry) => entry.id === `baseline:${baseline.key}`))
              .map((baseline) => (
                <Legend key={baseline.key} name={`${baseline.label}, baseline`} kind="baseline" value={baseline.points[baseline.points.length - 1]?.rebased_pct} />
              ))}
            {series.some((entry) => entry.id === "drawdown") && <Legend name="Drawdown" kind="area" value={last?.drawdown_pct} />}
          </div>
        )}
      </div>
      {isPending && (
        <div role="status">
          <span className="sr-only">Loading performance</span>
          <Skeleton className="h-80 w-full" />
        </div>
      )}
      {error && <ErrorState compact explanation={explainError(error, "Performance")} onRetry={() => void refetch()} />}
      {data && !plotted && (
        <EmptyState compact title="Not enough history to draw a curve in this range">
          A curve needs at least two stored days. Pick a longer range, or wait for the next daily snapshot.
        </EmptyState>
      )}
      {data && plotted && (
        <TimeChart
          label={`${name}: return since the start of the range, in percent${data.benchmark ? `, against ${data.benchmark}` : ""}, ${formatDate(data.points[0]!.t)} to ${formatDate(last!.t)}, with drawdown below`}
          series={series}
          height={340}
        />
      )}
      {data && (
        <>
          <Figures data={data} />
          <div className="flex max-w-measure flex-col gap-1 text-data text-muted">
            <p className="m-0">{data.basis}</p>
            {(data.notes ?? []).map((note) => (
              <p key={note} className="m-0 flex items-start gap-1.5">
                <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
                {note}
              </p>
            ))}
          </div>
          {plotted && (
            <details className="text-data">
              <summary className="text-accent underline underline-offset-2">Show the points as a table</summary>
              <div className="mt-2 max-h-72 overflow-auto">
                <table className="border-collapse font-data">
                  <thead>
                    <tr className="text-muted">
                      <th scope="col" className="pr-6 text-left font-normal">Date</th>
                      <th scope="col" className="pr-6 text-right font-normal">{data.value_kind === "equity" ? "Equity" : "Cumulative P&L"}</th>
                      <th scope="col" className="pr-6 text-right font-normal">Since the range started</th>
                      <th scope="col" className="pr-6 text-right font-normal">Since inception</th>
                      <th scope="col" className="pr-6 text-right font-normal">{data.benchmark ?? "Benchmark"}</th>
                      <th scope="col" className="text-right font-normal">Drawdown</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.points.map((point) => (
                      <tr key={point.t} className="border-t border-line">
                        <td className="pr-6">{formatDate(point.t)}</td>
                        <td className="pr-6 text-right"><MoneyText value={point.value} signed={data.value_kind === "pnl"} /></td>
                        <td className="pr-6 text-right"><Pct value={point.rebased_pct} signed /></td>
                        <td className="pr-6 text-right"><Pct value={point.return_pct} signed /></td>
                        <td className="pr-6 text-right"><Pct value={point.benchmark_pct} signed /></td>
                        <td className="text-right"><Pct value={point.drawdown_pct} signed /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
    </div>
  );
}
