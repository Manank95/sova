import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { strategiesQuery } from "../../api/queries";
import type { StrategyRow } from "../../api/types";
import { formatClock, formatPct, formatStamp, humanize } from "../../lib/format";
import { Badge, DataTable, EmptyState, ErrorState, MoneyText, Panel, Pct, RangeBar, SkeletonRows, StatusDot, type Column } from "../../ui";
import { StrategyDrawer } from "./StrategyDrawer";
import { statusLook } from "./strategyStatus";

const pct = (value: number | null | undefined, digits = 0) => (typeof value === "number" ? formatPct(value, digits) : "none");

function allocationLabel(row: StrategyRow): string {
  return `Target ${pct(row.target_pct)} within ${pct(row.min_pct)} to ${pct(row.max_pct)}, ${pct(row.used_pct, 1)} in use`;
}

function Name({ row }: { row: StrategyRow }) {
  const look = statusLook(row.status);
  return (
    <span className="flex min-w-0 items-center gap-2">
      <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
      <span className="flex min-w-0 flex-col">
        <span className="whitespace-nowrap">
          <span className="font-ui text-ui font-semibold">{row.key}</span> <span className="text-muted">{row.markets.join(", ")}</span>
        </span>
        <span className="max-w-48 truncate text-muted" title={row.name}>
          {row.name}
        </span>
      </span>
    </span>
  );
}

function Allocation({ row }: { row: StrategyRow }) {
  return (
    <span className="flex items-center gap-2">
      <span className="w-14 shrink-0">
        <RangeBar value={row.used_pct} target={row.target_pct} min={row.min_pct} max={row.max_pct} scaleMax={100} label={allocationLabel(row)} />
      </span>
      <span className="whitespace-nowrap">
        {typeof row.target_pct === "number" ? (
          <>
            {pct(row.target_pct)} <span className="text-muted">target, {pct(row.used_pct, 1)} used</span>
          </>
        ) : (
          <span className="text-muted">no allocation</span>
        )}
      </span>
    </span>
  );
}

function Positions({ row }: { row: StrategyRow }) {
  return (
    <span className="whitespace-nowrap">
      {row.positions_open ?? <span className="text-muted">—</span>}
      {(row.pending_orders ?? 0) > 0 && <span className="text-muted"> +{row.pending_orders} pending</span>}
    </span>
  );
}

function LastDecision({ row }: { row: StrategyRow }) {
  const decision = row.last_decision;
  if (!decision) return <span className="text-muted">none yet</span>;
  const failed = decision.failed_checks ?? [];
  const rejected = decision.status === "rejected";
  return (
    <span className="flex flex-col" title={formatStamp(decision.at)}>
      <span className="flex items-center gap-1.5 whitespace-nowrap">
        {rejected && <StatusDot tone="fault" shape="alert" label="rejected" />}
        <span className="uppercase">{decision.action}</span> {decision.symbol} {decision.status}
        <span className="text-muted">{formatClock(decision.at)}</span>
      </span>
      {failed.length > 0 && <span className="text-muted">failed: {failed.map(humanize).join(", ")}</span>}
    </span>
  );
}

function Calls({ row }: { row: StrategyRow }) {
  const calls = row.calls;
  if (!calls) return <span className="text-muted">no calls</span>;
  return (
    <span className="whitespace-nowrap" title={`Agent ${calls.agent}`}>
      {calls.scored} scored
      <span className="text-muted">
        {calls.hit_rate !== null && `, ${formatPct(calls.hit_rate * 100, 0)} hit`}
        {calls.brier !== null && `, Brier ${calls.brier.toFixed(2)}`}
      </span>
    </span>
  );
}

const COLUMNS: Column<StrategyRow>[] = [
  { id: "strategy", header: "Strategy", primary: true, width: "min-w-48", cell: (row) => <Name row={row} />, sortValue: (row) => row.key },
  { id: "allocation", header: "Allocation", primary: true, cell: (row) => <Allocation row={row} />, sortValue: (row) => row.target_pct ?? undefined },
  { id: "pnl", header: "Total P&L", primary: true, align: "right", cell: (row) => <MoneyText value={row.total_pnl} signed />, sortValue: (row) => (row.total_pnl.amount === null ? (row.return_on_bucket_pct ?? undefined) : Number(row.total_pnl.amount)) },
  { id: "return", header: "Return", align: "right", cell: (row) => <Pct value={row.return_on_bucket_pct} signed />, sortValue: (row) => row.return_on_bucket_pct ?? undefined },
  { id: "positions", header: "Positions", align: "right", cell: (row) => <Positions row={row} />, sortValue: (row) => row.positions_open ?? undefined },
  { id: "decision", header: "Last decision", cell: (row) => <LastDecision row={row} />, sortValue: (row) => row.last_decision?.at },
  { id: "calls", header: "Calls", cell: (row) => <Calls row={row} />, sortValue: (row) => row.calls?.scored },
  {
    id: "flags",
    header: "Flags",
    cell: (row) => (
      <span className="flex flex-wrap gap-1">
        {(row.flags ?? []).map((flag) => (
          <Badge key={flag} tone="signal">
            {humanize(flag)}
          </Badge>
        ))}
      </span>
    ),
    sortValue: (row) => (row.flags ?? []).length,
  },
];

/** The centrepiece of the Desk: one row per strategy, sortable, a row opens its details. */
export function StrategyBoard() {
  const { data, error, isPending, refetch } = useQuery(strategiesQuery);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const selected = data?.find((row) => row.key === openKey) ?? null;

  return (
    <Panel title="Strategy board" meta={data ? `${data.length} strategies` : undefined} flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={8} label="Loading strategies" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "The strategy board")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && (
        <DataTable
          label="Strategies"
          columns={COLUMNS}
          rows={data}
          rowKey={(row) => row.key}
          onRowClick={(row) => setOpenKey(row.key)}
          rowActionLabel="Open strategy details"
          empty={
            <div className="p-pad">
              <EmptyState compact title="No strategies are registered">
                Seed them with <code>make seed</code>, then they appear here with their allocation.
              </EmptyState>
            </div>
          }
        />
      )}
      <StrategyDrawer row={selected} onClose={() => setOpenKey(null)} />
    </Panel>
  );
}
