import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { calibrationQuery } from "../../api/intel";
import { strategyCallsQuery } from "../../api/queries";
import { formatPct } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { DataTable, EmptyState, ErrorState, Panel, ReliabilityDiagram, SkeletonRows, Stat } from "../../ui";
import { THEME_LEDGER_COLUMNS } from "../calls/ledgerColumns";
import { LoadMore } from "../shared/LoadMore";

/** The operating agent's calls: how often they came true, how well stated probability matched
 * outcome, and the ledger. The rows are drawn by the same columns as the Calls ledger, so a
 * call reads the same on both screens. A row opens its audit chain. */
export function CallsTab({ strategy }: { strategy: string }) {
  const chain = useChainParam();
  // The reference a Brier is read against comes from the API, as on the scoreboard.
  const reference = useQuery(calibrationQuery({ by: "strategy" }, strategy)).data?.reference_brier;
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
            <Stat label="Brier score" sub={reference === undefined ? "0 is perfect; lower is better" : `0 is perfect, ${reference.toFixed(2)} is always saying 50%`}>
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
          columns={THEME_LEDGER_COLUMNS}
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
