import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { explainError } from "../../api/errors";
import { deskSummaryQuery, portfolioEquityQuery } from "../../api/queries";
import type { DeskSummary, RangeKey } from "../../api/types";
import { formatDate, formatPct } from "../../lib/format";
import { useMe } from "../../shell/MeContext";
import { EmptyState, ErrorState, GLOSSARY, Help, Icon, MoneyText, Panel, Pct, Rolling, Segmented, Skeleton, StackedBar, StatTile, type Part } from "../../ui";
import { TimeChart } from "../../ui/lazy";
import { isPlotted, RANGE_OPTIONS, SeriesKey, seriesOf } from "../shared/performanceSeries";
import { ForecastAccuracy } from "./ForecastAccuracy";

const CHART_HEIGHT = 392;

function Curve({ range }: { range: RangeKey }) {
  const { data, error, isPending, refetch } = useQuery(portfolioEquityQuery(range));
  const series = useMemo(() => (data ? seriesOf(data, "Book", false) : []), [data]);
  if (isPending) {
    return (
      <div role="status" style={{ height: CHART_HEIGHT }}>
        <span className="sr-only">Loading the chart of the book</span>
        <Skeleton className="size-full" />
      </div>
    );
  }
  if (error) return <ErrorState compact explanation={explainError(error, "The chart of the book")} onRetry={() => void refetch()} />;
  if (!isPlotted(series)) {
    return (
      <EmptyState compact title="Not enough history to draw a curve in this range">
        A curve needs at least two stored days. Pick a longer range, or wait for the next daily snapshot.
      </EmptyState>
    );
  }
  const first = data.points[0]!;
  const last = data.points[data.points.length - 1]!;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-data">
        <SeriesKey name={`Book since ${formatDate(first.t)}`} kind="solid" value={last.rebased_pct} />
        {data.benchmark && series.some((entry) => entry.id === "benchmark") && <SeriesKey name={`${data.benchmark}, same dates`} kind="dashed" value={last.benchmark_pct} />}
      </div>
      <TimeChart
        label={`Return of the book since ${formatDate(first.t)}, in percent${data.benchmark ? `, against ${data.benchmark}` : ""}`}
        series={series}
        height={CHART_HEIGHT}
      />
    </div>
  );
}

function EquityPanel({ summary }: { summary: DeskSummary }) {
  const [range, setRange] = useState<RangeKey>("3m");
  return (
    <Panel title="Value of the book" actions={<Segmented label="Range" value={range} onChange={setRange} options={RANGE_OPTIONS} />} className="h-full">
      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
          <p className="m-0 flex flex-wrap items-baseline gap-x-3 font-data">
            <span className="text-figure font-semibold tracking-[-0.02em]">
              <MoneyText value={summary.equity} roll />
            </span>
            <span className="text-ui">
              <MoneyText value={summary.day_pnl} signed /> <Pct value={summary.day_pnl_pct} signed /> <span className="text-muted">today</span>
            </span>
          </p>
          <p className="m-0 font-data text-ui">
            <Pct value={summary.total_return_pct} signed /> <span className="text-muted">since the start</span>
            {summary.benchmark && (
              <span className="text-muted">
                , {summary.benchmark.symbol} <Pct value={summary.benchmark.return_pct} signed />
              </span>
            )}
          </p>
        </div>
        <Curve range={range} />
      </div>
    </Panel>
  );
}

function CapitalPanel({ summary }: { summary: DeskSummary }) {
  const invested = summary.deployed_pct;
  const reserve = summary.reserve_pct;
  const known = invested !== null && reserve !== null;
  const free = known ? Math.max(0, 100 - invested - reserve) : 0;
  const parts: Part[] = known
    ? [
        { key: "invested", label: "Invested", value: invested, figure: formatPct(invested, 1), colour: "var(--sv-accent)" },
        { key: "free", label: "Free", value: free, figure: formatPct(free, 1), colour: "color-mix(in oklab, var(--sv-accent) 35%, var(--sv-surface))" },
        { key: "reserve", label: "Reserve", value: reserve, figure: <><MoneyText value={summary.reserve} /> <span className="text-muted">{formatPct(reserve, 1)}</span></>, colour: "var(--sv-line)" },
      ]
    : [];
  return (
    <Panel
      title={
        <span className="inline-flex items-center">
          Where the money is
          <Help about="where the money is">Invested is held in positions. Free is the cash the strategies may still use. {GLOSSARY.reserve.name}: {GLOSSARY.reserve.text}</Help>
        </span>
      }
    >
      {known ? (
        <StackedBar label={parts.map((part) => `${part.label} ${formatPct(part.value, 1)}`).join(", ")} parts={parts} />
      ) : (
        <EmptyState compact title="The split is not available">The book could not be valued, so the shares are not known.</EmptyState>
      )}
    </Panel>
  );
}

const TILE_LINK = "underline decoration-line underline-offset-4 hover:decoration-text";

/** The top of the Desk: what the book is worth and how it got there, beside where the money
 * is, what is open, and how good the forecasts behind it have been. */
export function Book() {
  const me = useMe();
  const { data, error, isPending, refetch } = useQuery(deskSummaryQuery);
  if (isPending) {
    return (
      <div role="status" className="grid gap-gap @min-[60rem]:grid-cols-12">
        <span className="sr-only">Loading the book summary</span>
        <Skeleton className="h-112 w-full @min-[60rem]:col-span-8" />
        <Skeleton className="h-112 w-full @min-[60rem]:col-span-4" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="rounded-panel border border-line bg-surface p-pad">
        <ErrorState compact explanation={explainError(error, "The book summary")} onRetry={() => void refetch()} />
      </div>
    );
  }
  const notes = data.notes ?? [];
  return (
    <section aria-label="Book summary" className="flex flex-col gap-gap">
      <div className="grid gap-gap @min-[60rem]:grid-cols-12">
        <div className="min-w-0 @min-[60rem]:col-span-8">
          <EquityPanel summary={data} />
        </div>
        <div className="flex min-w-0 flex-col gap-gap @min-[60rem]:col-span-4">
          <CapitalPanel summary={data} />
          {(data.positions_open !== null || data.calls_open !== null) && (
            <dl className="m-0 grid auto-cols-fr grid-flow-col gap-gap">
              {data.positions_open !== null && (
                <StatTile label="Open positions" sub={`${data.strategies_trading} strategies trading`}>
                  {me.sections.includes("portfolio") ? (
                    <Link to="/portfolio" search={{ tab: "positions" }} className={TILE_LINK}>
                      <Rolling text={String(data.positions_open)} value={data.positions_open} />
                    </Link>
                  ) : (
                    data.positions_open
                  )}
                </StatTile>
              )}
              {data.calls_open !== null && (
                <StatTile label="Open calls" sub="waiting for their date">
                  {me.sections.includes("calls") ? (
                    <Link to="/calls" search={{ status: "open" }} className={TILE_LINK}>
                      <Rolling text={String(data.calls_open)} value={data.calls_open} />
                    </Link>
                  ) : (
                    data.calls_open
                  )}
                </StatTile>
              )}
            </dl>
          )}
          {me.sections.includes("calls") && <ForecastAccuracy />}
        </div>
      </div>
      {notes.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-data text-muted">
          {notes.map((note) => (
            <li key={note} className="flex items-start gap-1.5">
              <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
              {note}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
