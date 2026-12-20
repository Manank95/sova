import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { opsDataQualityQuery } from "../../api/ops";
import type { BarGap, CallCoverageRow, SplitApplied } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { DataTable, EmptyState, ErrorState, Panel, Pct, SkeletonRows, Untrusted, type Column } from "../../ui";
import { CheckList } from "./Doctor";
import { Notes, ReadAgain } from "./parts";

const price = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 4 });

const GAPS: Column<BarGap>[] = [
  {
    id: "symbol",
    header: "Symbol",
    primary: true,
    sortValue: (row) => row.symbol,
    cell: (row) => (
      <Link to="/instruments/$symbol" params={{ symbol: row.symbol }} search={{}} className="font-ui text-ui font-semibold underline decoration-line underline-offset-2 hover:decoration-text">
        {row.symbol}
      </Link>
    ),
  },
  // The session's date on its own exchange, as the server gives it: the bar's instant read
  // in the viewer's zone can fall on the day before.
  { id: "day", header: "Session, exchange date", primary: true, sortValue: (row) => row.session_date, cell: (row) => <time dateTime={row.session_date}>{row.session_date}</time> },
  { id: "prev", header: "Previous close", align: "right", sortValue: (row) => row.prev_close, cell: (row) => price(row.prev_close) },
  { id: "close", header: "Close", align: "right", sortValue: (row) => row.close, cell: (row) => price(row.close) },
  { id: "change", header: "Change", primary: true, align: "right", sortValue: (row) => row.change_pct, cell: (row) => <Pct value={row.change_pct} signed digits={1} /> },
];

const SPLITS: Column<SplitApplied>[] = [
  { id: "symbol", header: "Symbol", primary: true, sortValue: (row) => row.symbol, cell: (row) => <span className="font-ui text-ui font-semibold">{row.symbol}</span> },
  { id: "ex", header: "Ex-date", primary: true, sortValue: (row) => row.ex_date, cell: (row) => row.ex_date },
  { id: "ratio", header: "Ratio", primary: true, align: "right", cell: (row) => row.ratio },
  {
    id: "applied",
    header: "Applied to the book, your time",
    sortValue: (row) => row.applied_at ?? undefined,
    cell: (row) => (row.applied_at ? <time dateTime={row.applied_at}>{formatStamp(row.applied_at)}</time> : <span data-unapplied>not applied yet</span>),
  },
];

// `symbol` is an instrument's symbol or the name of an entity a headline named, and `reason`
// can quote either: both are shown as isolated text.
const COVERAGE: Column<CallCoverageRow>[] = [
  { id: "agent", header: "Agent", sortValue: (row) => row.agent, cell: (row) => row.agent },
  {
    id: "subject",
    header: "Call about",
    primary: true,
    sortValue: (row) => row.symbol,
    cell: (row) => (
      <span className="font-ui text-ui [overflow-wrap:anywhere]">
        <Untrusted>{row.symbol}</Untrusted> <span className="font-data text-data text-muted">{row.direction}</span>
      </span>
    ),
  },
  { id: "n", header: "Calls", primary: true, align: "right", sortValue: (row) => row.n, cell: (row) => row.n },
  {
    id: "target",
    header: "Traded as",
    primary: true,
    sortValue: (row) => row.target ?? undefined,
    cell: (row) => (row.target ? <span className="whitespace-nowrap">{row.target}{row.via ? <span className="text-muted"> via {row.via}</span> : null}</span> : <span data-unexpressed>cannot be traded</span>),
  },
  { id: "reason", header: "Why", cell: (row) => <span className="block max-w-prose font-ui [overflow-wrap:anywhere]"><Untrusted>{row.reason}</Untrusted></span> },
];

/**
 * Data quality: the reads the CLI already has, as the server ran them: stored daily bars
 * that jump like an unadjusted split (`sova bars-audit`), the splits on file and whether each
 * was applied to the book (`sova splits list`), exchange-calendar coverage (the doctor's
 * check), and which recent calls the call follower can and cannot turn into a position
 * (`sova calls coverage`). Read once; "Read again" re-runs them.
 */
export default function DataQuality() {
  const now = useNow();
  const quality = useQuery(opsDataQualityQuery);
  const data = quality.data;
  const unexpressed = data?.call_coverage.filter((row) => !row.target).length ?? 0;
  return (
    <div className="flex flex-col gap-gap">
      {quality.isPending && <SkeletonRows rows={8} label="Reading the data-quality checks" />}
      {quality.error && <ErrorState explanation={explainError(quality.error, "The data-quality reads")} onRetry={() => void quality.refetch()} />}
      {data && (
        <>
          <ReadAgain label="Read again" busy={quality.isFetching} onClick={() => void quality.refetch()}>
            Read <time dateTime={data.as_of}>{formatStamp(data.as_of)}</time> your time ({formatRelative(data.as_of, now)}). It does not refresh by itself.
          </ReadAgain>
          <Notes notes={data.notes ?? []} />
          <Panel title="Bars that jump like a split" meta={`close-to-close moves beyond ${data.bars_threshold_pct.toFixed(0)}% in ${data.bars_days} days of daily bars`} flush>
            <DataTable
              label="Bar gaps"
              columns={GAPS}
              rows={data.bar_gaps}
              rowKey={(row) => `${row.symbol}:${row.ts}`}
              empty={
                <div className="p-pad">
                  <EmptyState compact icon="check" title="No stored daily bar jumps that far">
                    A split that was not adjusted in the stored prices would show here.
                  </EmptyState>
                </div>
              }
            />
          </Panel>
          <div className="grid items-start gap-gap xl:grid-cols-2">
            <Panel title="Splits on file" meta={data.splits.length === 0 ? undefined : `newest ${data.splits.length}`} flush>
              <DataTable
                label="Splits"
                columns={SPLITS}
                rows={data.splits}
                rowKey={(row) => `${row.symbol}:${row.ex_date}`}
                empty={
                  <div className="p-pad">
                    <EmptyState compact title="No split is on file">
                      Splits are recorded when the market-data job finds one for an instrument Sova tracks.
                    </EmptyState>
                  </div>
                }
              />
            </Panel>
            <Panel title="Exchange calendars" meta="the doctor's coverage check" flush>
              <CheckList checks={data.calendars} label="Calendar checks" />
            </Panel>
          </div>
          <Panel
            title="Calls the call follower can trade"
            meta={`directional calls of the last ${data.call_coverage_days} days; ${unexpressed === 0 ? "every listed one has an instrument" : `${unexpressed} of ${data.call_coverage.length} listed have none`}`}
            flush
          >
            <DataTable
              label="Call coverage"
              columns={COVERAGE}
              rows={data.call_coverage}
              rowKey={(row) => `${row.agent}:${row.symbol}:${row.direction}`}
              empty={
                <div className="p-pad">
                  <EmptyState compact title="No directional call from a followed agent in this window" />
                </div>
              }
            />
          </Panel>
        </>
      )}
    </div>
  );
}
