import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { strategyBacktestsQuery } from "../../api/queries";
import type { BacktestRow } from "../../api/types";
import { formatDate, formatStamp } from "../../lib/format";
import { DataTable, EmptyState, ErrorState, KeyValueTree, Panel, SkeletonRows, type Column } from "../../ui";

const COLUMNS: Column<BacktestRow>[] = [
  { id: "started", header: "Run", primary: true, cell: (row) => <span className="whitespace-nowrap">{formatStamp(row.started_at)}</span>, sortValue: (row) => row.started_at },
  { id: "period", header: "Period tested", primary: true, cell: (row) => <span className="whitespace-nowrap">{formatDate(row.period_start)} to {formatDate(row.period_end)}</span>, sortValue: (row) => row.period_start },
  { id: "status", header: "Status", primary: true, cell: (row) => row.status, sortValue: (row) => row.status },
  { id: "metrics", header: "Figures stored", align: "right", cell: (row) => Object.keys(row.metrics).length, sortValue: (row) => Object.keys(row.metrics).length },
];

/** Stored backtest runs. The arrow on a row shows its metrics and the parameters it ran with. */
export function BacktestsTab({ strategy }: { strategy: string }) {
  const { data, error, isPending, refetch } = useQuery(strategyBacktestsQuery(strategy));
  if (isPending) return <SkeletonRows rows={4} label="Loading backtests" />;
  if (error) return <ErrorState compact explanation={explainError(error, "Backtests")} onRetry={() => void refetch()} />;
  return (
    <Panel title="Backtests" meta={data.length > 0 ? String(data.length) : undefined} flush>
      <DataTable
        label="Backtests"
        columns={COLUMNS}
        rows={data}
        rowKey={(row) => row.id}
        expandLabel="metrics and parameters"
        expand={(row) => (
          <div className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
            <div>
              <p className="m-0 mb-1 text-data text-muted">Metrics</p>
              <KeyValueTree value={row.metrics} label="Metrics" />
            </div>
            <div>
              <p className="m-0 mb-1 text-data text-muted">Parameters</p>
              <KeyValueTree value={row.params} label="Parameters" />
            </div>
          </div>
        )}
        empty={
          <div className="p-pad">
            <EmptyState compact title="No backtest is stored for this strategy">
              Run one with <code>sova backtest {strategy}</code>; it then appears here with its metrics.
            </EmptyState>
          </div>
        }
      />
    </Panel>
  );
}
