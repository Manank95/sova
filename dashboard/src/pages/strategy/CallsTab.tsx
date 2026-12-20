import { useInfiniteQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { strategyCallsQuery } from "../../api/queries";
import type { PredictionRow } from "../../api/types";
import { formatPct, formatRelative, formatShortStamp, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { useChainParam } from "../../shell/audit/chainRef";
import { DataTable, EmptyState, ErrorState, Panel, ReliabilityDiagram, SkeletonRows, Stat, type Column } from "../../ui";
import { LoadMore } from "../shared/LoadMore";

function Horizon({ row }: { row: PredictionRow }) {
  const now = useNow();
  const open = row.status === "open";
  return (
    <time dateTime={row.horizon_end} title={formatStamp(row.horizon_end)} className="whitespace-nowrap">
      {open ? formatRelative(row.horizon_end, now) : formatShortStamp(row.horizon_end)}
    </time>
  );
}

function Outcome({ row }: { row: PredictionRow }) {
  if (row.hit === null || row.hit === undefined) return <span className="text-muted">{row.status}</span>;
  return (
    <span className="whitespace-nowrap">
      {row.hit ? "came true" : "did not come true"}
      {typeof row.brier === "number" && <span className="text-muted">, Brier {row.brier.toFixed(3)}</span>}
    </span>
  );
}

const COLUMNS: Column<PredictionRow>[] = [
  { id: "registered", header: "Registered", cell: (row) => <span className="whitespace-nowrap" title={formatStamp(row.registered_at)}>{formatShortStamp(row.registered_at)}</span>, sortValue: (row) => row.registered_at },
  {
    id: "call",
    header: "Call",
    primary: true,
    cell: (row) => (
      <span className="whitespace-nowrap">
        <span className="font-ui font-semibold">{row.symbol ?? row.market ?? "market"}</span> {row.direction}
      </span>
    ),
    sortValue: (row) => row.symbol ?? "",
  },
  { id: "confidence", header: "Stated", align: "right", primary: true, cell: (row) => formatPct(row.confidence * 100, 0), sortValue: (row) => row.confidence },
  { id: "horizon", header: "Horizon", cell: (row) => <Horizon row={row} />, sortValue: (row) => row.horizon_end },
  { id: "outcome", header: "Outcome", primary: true, cell: (row) => <Outcome row={row} />, sortValue: (row) => row.status },
  { id: "agent", header: "Agent", cell: (row) => row.agent ?? <span className="text-muted">none</span> },
  // Model-written: text only.
  { id: "claim", header: "Claim", cell: (row) => <span className="line-clamp-2 max-w-[28rem] min-w-48 break-words">{row.claim}</span> },
];

/** The operating agent's calls: how often they came true, how well stated probability matched
 * outcome, and the ledger. A row opens its audit chain. */
export function CallsTab({ strategy }: { strategy: string }) {
  const chain = useChainParam();
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery(strategyCallsQuery(strategy));
  if (isPending) return <SkeletonRows rows={6} label="Loading calls" />;
  if (error) return <ErrorState compact explanation={explainError(error, "Calls")} onRetry={() => void refetch()} />;
  const first = data.pages[0]!;
  const rows = data.pages.flatMap((page) => page.items);
  const stats = first.stats;
  const scored = first.calibration.some((bin) => bin.n > 0);
  return (
    <div className="flex flex-col gap-gap">
      <Panel title="Calibration" meta={stats ? `agent ${stats.agent}` : undefined}>
        <div className="flex flex-col gap-gap">
          <dl className="m-0 flex flex-wrap gap-x-8 gap-y-2">
            <Stat label="Scored calls">{stats ? stats.scored : 0}</Stat>
            <Stat label="Came true">{stats && stats.hit_rate !== null ? formatPct(stats.hit_rate * 100, 0) : <span className="text-muted">none scored</span>}</Stat>
            <Stat label="Brier score" sub="0 is perfect, 0.25 is a coin flip">
              {stats && stats.brier !== null ? stats.brier.toFixed(3) : <span className="text-muted">none scored</span>}
            </Stat>
            <Stat label="Mean stated probability">{first.mean_confidence === null ? <span className="text-muted">no calls</span> : formatPct(first.mean_confidence * 100, 0)}</Stat>
          </dl>
          {scored ? (
            <ReliabilityDiagram bins={first.calibration} subject={stats?.agent ?? strategy} />
          ) : (
            <EmptyState compact title="No call has been scored yet">
              The reliability diagram appears once a call reaches its horizon and is scored against what happened.
            </EmptyState>
          )}
        </div>
      </Panel>
      <Panel title="Ledger" flush>
        <DataTable
          label="Calls"
          columns={COLUMNS}
          rows={rows}
          rowKey={(row) => row.id}
          onRowClick={(row) => chain.open("prediction", row.id)}
          rowActionLabel="Show the audit chain"
          empty={
            <div className="p-pad">
              <EmptyState compact title="This strategy has registered no calls">
                Calls appear here when its agent registers a prediction.
              </EmptyState>
            </div>
          }
        />
        {rows.length > 0 && <LoadMore shown={rows.length} noun="calls" hasMore={Boolean(hasNextPage)} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
      </Panel>
    </div>
  );
}
