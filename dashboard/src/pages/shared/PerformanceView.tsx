import type { UseQueryResult } from "@tanstack/react-query";
import { useMemo, type ReactNode } from "react";
import { explainError } from "../../api/errors";
import type { Performance, RangeKey } from "../../api/types";
import { formatDate, formatPct } from "../../lib/format";
import { Disclosure, EmptyState, ErrorState, Icon, MoneyText, Pct, Segmented, Skeleton, Term, type GlossaryKey } from "../../ui";
import { TimeChart } from "../../ui/lazy";
import { isPlotted, RANGE_OPTIONS, SeriesKey, seriesOf } from "./performanceSeries";

function Figure({ label, term, sub, children }: { label: string; term?: GlossaryKey; sub?: ReactNode; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="flex h-5 items-center text-data text-muted">{term ? <Term id={term}>{label}</Term> : label}</dt>
      <dd className="m-0 mt-1 font-data text-body font-semibold">{children}</dd>
      {sub && <dd className="m-0 mt-0.5 text-data text-muted">{sub}</dd>}
    </div>
  );
}

function Figures({ data }: { data: Performance }) {
  const stats = data.stats;
  return (
    <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-4 border-t border-line pt-pad sm:grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))]">
      <Figure label="Return" sub={<>on <MoneyText value={data.denominator} /></>}>
        <Pct value={stats.return_pct} signed />
      </Figure>
      <Figure label="Deepest drawdown" term="drawdown">
        <Pct value={stats.max_drawdown_pct} signed />
      </Figure>
      <Figure label="Sharpe ratio" term="sharpe" sub={`from ${stats.sharpe_n} daily returns`}>
        {stats.sharpe === null ? <span className="text-muted">too few days</span> : stats.sharpe.toFixed(2)}
      </Figure>
      <Figure label="Closed at a profit" sub={`of ${stats.closed_lots} closed, all time`}>
        {stats.hit_rate === null ? <span className="text-muted">none closed</span> : formatPct(stats.hit_rate * 100, 0)}
      </Figure>
      <Figure label="Turnover" term="turnover" sub={<><MoneyText value={stats.traded} /> in {stats.trades} trades</>}>
        <Pct value={stats.turnover_pct} digits={0} />
      </Figure>
      <Figure label="Fees">
        <MoneyText value={stats.fees} digits={2} />
      </Figure>
    </dl>
  );
}

const CELL = "px-3 py-1.5 text-right font-normal whitespace-nowrap first:pl-0 first:text-left last:pr-0";

function Points({ data }: { data: Performance }) {
  const heads = ["Date", data.value_kind === "equity" ? "Equity" : "Cumulative P&L", "Since the range started", "Since inception", data.benchmark ?? "Benchmark", "Drawdown"];
  return (
    <div className="sv-scroll relative max-h-80 max-w-4xl overflow-auto">
      <table aria-label="Points of the chart" className="w-full border-collapse font-data text-data">
        <thead className="sticky top-0 bg-surface">
          <tr className="text-muted">
            {heads.map((head) => (
              <th key={head} scope="col" className={CELL}>
                {head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.points.map((point) => (
            <tr key={point.t} className="border-t border-line">
              <td className={CELL}>{formatDate(point.t)}</td>
              <td className={CELL}><MoneyText value={point.value} signed={data.value_kind === "pnl"} /></td>
              <td className={CELL}><Pct value={point.rebased_pct} signed /></td>
              <td className={CELL}><Pct value={point.return_pct} signed /></td>
              <td className={CELL}><Pct value={point.benchmark_pct} signed /></td>
              <td className={CELL}><Pct value={point.drawdown_pct} signed /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface PerformanceViewProps {
  result: UseQueryResult<Performance>;
  /** What the curve is: "Equity" or the strategy. */
  name: string;
  range: RangeKey;
  onRange: (range: RangeKey) => void;
}

/**
 * A return curve against its benchmark with the drawdown under it, the range's figures, and
 * behind a line each, the server's own words on what the series is and lacks, and its points. Both lines are returns since
 * the first point of the range and share one percent axis; the drawdown has its own pane. The
 * since-inception return appears only in the points table, under that name.
 */
export function PerformanceView({ result, name, range, onRange }: PerformanceViewProps) {
  const { data, error, isPending, refetch } = result;
  const series = useMemo(() => (data ? seriesOf(data, name) : []), [data, name]);
  const last = data?.points[data.points.length - 1];
  const plotted = isPlotted(series);

  return (
    <div className="flex flex-col gap-gap">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Segmented label="Range" value={range} onChange={onRange} options={RANGE_OPTIONS} />
        {data && plotted && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-data text-data">
            <SeriesKey name={`${name}, since ${formatDate(data.points[0]!.t)}`} kind="solid" value={last?.rebased_pct} />
            {data.benchmark && series.some((entry) => entry.id === "benchmark") && <SeriesKey name={`${data.benchmark}, same dates`} kind="dashed" value={last?.benchmark_pct} />}
            {(data.baselines ?? [])
              .filter((baseline) => series.some((entry) => entry.id === `baseline:${baseline.key}`))
              .map((baseline) => (
                <SeriesKey key={baseline.key} name={`${baseline.label}, baseline`} kind="baseline" value={baseline.points[baseline.points.length - 1]?.rebased_pct} />
              ))}
            {series.some((entry) => entry.id === "drawdown") && <SeriesKey name="Drawdown" kind="area" value={last?.drawdown_pct} />}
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
          <div className="flex flex-col gap-1">
            <Disclosure summary="How this is measured">
              <div className="flex max-w-measure flex-col gap-1.5 text-data text-muted">
                <p className="m-0">{data.basis}</p>
                {(data.notes ?? []).map((note) => (
                  <p key={note} className="m-0 flex items-start gap-1.5">
                    <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
                    {note}
                  </p>
                ))}
              </div>
            </Disclosure>
            {plotted && (
              <Disclosure summary="Every point as a table">
                <Points data={data} />
              </Disclosure>
            )}
          </div>
        </>
      )}
    </div>
  );
}
