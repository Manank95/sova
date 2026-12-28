import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { calibrationQuery, callFacetsQuery } from "../../api/intel";
import { strategyCallsQuery } from "../../api/queries";
import { useChainParam } from "../../shell/audit/chainRef";
import { Accuracy, countOf, DataTable, Disclosure, EmptyState, ErrorState, GLOSSARY, Panel, ReliabilityDiagram, SkeletonRows, StatTile, TileRow } from "../../ui";
import { THEME_LEDGER_COLUMNS } from "../calls/ledgerColumns";
import { nameOf } from "../calls/names";
import { LoadMore } from "../shared/LoadMore";

/** The operating agent's calls: how often they came true, how many trades made money, and the
 * ledger. The rows are drawn by the same columns as the Calls ledger, so a
 * call reads the same on both screens. A row opens its audit chain. */
export function CallsTab({ strategy }: { strategy: string }) {
  const chain = useChainParam();
  // The reference a Brier is read against comes from the API, as on the scoreboard.
  const reference = useQuery(calibrationQuery({ by: "strategy" }, strategy)).data?.reference_brier;
  const facets = useQuery(callFacetsQuery).data;
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery(strategyCallsQuery(strategy));
  if (isPending) return <SkeletonRows rows={6} label="Loading calls" />;
  if (error) return <ErrorState compact explanation={explainError(error, "Calls")} onRetry={() => void refetch()} />;
  const first = data.pages[0]!;
  const rows = data.pages.flatMap((page) => page.items);
  const stats = first.stats;
  const scored = first.calibration.some((bin) => bin.n > 0);
  const trades = first.trades;
  const whole = first.agent_stats;
  const name = nameOf(facets, "strategy", strategy);
  const hint =
    first.earlier > 0
      ? `${first.earlier} older calls answered a different question. They stay in this list and are left out of the figures above.`
      : whole && stats
        ? `The figures above are the ${stats.scored} calls it chose to act on. It makes other calls that are only checked: ${countOf(whole.hit_rate ?? 0, whole.scored)} came true in all, the figure on the Calls page.`
        : undefined;
  return (
    <div className="flex flex-col gap-gap">
      <TileRow label="Record of its calls">
        <StatTile label="Came true" term="hitRate" sub={stats && first.mean_confidence !== null ? `it expected about ${Math.round(first.mean_confidence * stats.scored)}` : !stats && rows.length > 0 && first.earlier === 0 ? "No score is kept under this strategy's own name. The calls below are checked one by one." : undefined}>
          {stats && stats.hit_rate !== null ? countOf(stats.hit_rate, stats.scored) : <span className="text-muted">{stats || rows.length === 0 || first.earlier > 0 ? "none yet" : "not kept"}</span>}
        </StatTile>
        <StatTile label={GLOSSARY.accuracy.name} term="accuracy">
          <span className="block text-ui font-normal tracking-normal">
            <Accuracy brier={stats?.brier} scored={stats?.scored} reference={reference} subject={name} />
          </span>
        </StatTile>
        {trades && (
          <StatTile label="Trades that made money" sub={trades.not_traded > 0 ? `${trades.not_traded} calls were not traded, ${trades.not_traded_came_true} of them came true` : undefined}>
            {trades.made_money} of {trades.traded}
          </StatTile>
        )}
      </TileRow>
      {trades && trades.traded_came_true > trades.made_money && (
        <p className="m-0 max-w-measure text-data text-muted">
          {trades.traded_came_true} of the {trades.traded} traded calls came true, and {trades.made_money} of the trades made money. A right call can still lose: its trade starts later than the call, can be stopped out early, and pays costs.
        </p>
      )}
      {scored && (
        <Disclosure boxed summary="When it said 70%, did it happen 70% of the time?">
          <ReliabilityDiagram bins={first.calibration} subject={name} />
        </Disclosure>
      )}
      <Panel title="Every call" hint={hint} flush>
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
