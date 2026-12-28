import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { calibrationQuery, callFacetsQuery } from "../../api/intel";
import { strategyCallsQuery } from "../../api/queries";
import { formatPct } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { Accuracy, DataTable, EmptyState, ErrorState, Panel, ReliabilityDiagram, SkeletonRows, StatTile } from "../../ui";
import { THEME_LEDGER_COLUMNS } from "../calls/ledgerColumns";
import { nameOf } from "../calls/names";
import { LoadMore } from "../shared/LoadMore";

/** "10 of 16" with its bar. */
function Share({ label, n, of }: { label: string; n: number; of: number }) {
  return (
    <li className="min-w-0 text-data">
      <span className="block text-muted">{label}</span>
      <span className="mt-0.5 mb-1.5 block font-data text-ui font-semibold">
        {n} of {of}
      </span>
      <span aria-hidden="true" className="block h-1.5 bg-line">
        <span className="block h-full bg-accent" style={{ width: `${(100 * n) / of}%` }} />
      </span>
    </li>
  );
}

/** The operating agent's calls: how often they came true, how well stated probability matched
 * outcome, and the ledger. The rows are drawn by the same columns as the Calls ledger, so a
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
  return (
    <div className="flex flex-col gap-gap">
      <div className="grid gap-gap @min-[60rem]:grid-cols-12">
        <section aria-label="Record of its calls" className="@min-[60rem]:col-span-4">
          <dl className="m-0 grid h-full gap-gap sm:grid-cols-3 @min-[60rem]:grid-cols-1">
            <StatTile label="Scored calls" sub={!stats && rows.length > 0 ? "No score is kept under this strategy's own name. The calls below are scored one by one." : undefined}>
              {stats ? stats.scored : rows.length > 0 ? <span className="text-muted">not kept</span> : 0}
            </StatTile>
            <StatTile label="Came true" term="hitRate" sub={first.mean_confidence === null ? undefined : `it expected ${formatPct(first.mean_confidence * 100, 0)} on average`}>
              {stats && stats.hit_rate !== null ? formatPct(stats.hit_rate * 100, 0) : <span className="text-muted">{stats || rows.length === 0 ? "none yet" : "not kept"}</span>}
            </StatTile>
            <StatTile label="Edge over guessing" term="accuracy">
              <span className="block text-ui font-normal tracking-normal">
                <Accuracy brier={stats?.brier} reference={reference} subject={nameOf(facets, "strategy", strategy)} />
              </span>
            </StatTile>
          </dl>
        </section>
        <Panel title="Expected against what happened" hint="A dot on the diagonal is a forecast that came true as often as it said it would." className="min-w-0 @min-[60rem]:col-span-8">
          {scored ? (
            <ReliabilityDiagram bins={first.calibration} subject={nameOf(facets, "strategy", strategy)} />
          ) : (
            <EmptyState compact title={stats || rows.length === 0 ? "No call has been scored yet" : "No score is kept for this strategy as a whole"}>
              The diagram appears once a call under its own name reaches its date and is checked against what happened.
            </EmptyState>
          )}
        </Panel>
      </div>
      {trades && (
        <Panel title="From call to trade" hint="A call can come true and its trade still lose: the call is about the whole day's move, the trade earns only from when it buys to when it sells.">
          <ul aria-label="From call to trade" className="m-0 grid list-none gap-x-10 gap-y-4 p-0 sm:grid-cols-3">
            <Share label="Traded calls that came true" n={trades.traded_came_true} of={trades.traded} />
            <Share label="Trades that made money" n={trades.made_money} of={trades.traded} />
            {trades.not_traded > 0 && <Share label="Calls not traded that came true" n={trades.not_traded_came_true} of={trades.not_traded} />}
          </ul>
        </Panel>
      )}
      <Panel title="Every call" hint={whole && stats ? `The ${stats.scored} scored calls it chose to act on. It makes other calls that are only scored: with them it has ${whole.scored}, of which ${formatPct((whole.hit_rate ?? 0) * 100, 0)} came true, the figure on the Calls page.` : undefined} flush>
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
