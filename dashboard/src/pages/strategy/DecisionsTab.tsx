import { useInfiniteQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { strategyDecisionsQuery } from "../../api/queries";
import type { DecisionRow } from "../../api/types";
import { formatQuantity, formatShortStamp, formatStamp, humanize } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { DataTable, EmptyState, ErrorState, MoneyText, Panel, Segmented, SkeletonRows, StatusDot, type Column } from "../../ui";
import { LoadMore } from "../shared/LoadMore";
import { RiskChecks } from "../shared/RiskChecks";

const STATUS = [
  { value: "", label: "All" },
  { value: "approved", label: "Approved" },
  { value: "executed", label: "Executed" },
  { value: "rejected", label: "Rejected" },
  { value: "expired", label: "Expired" },
] as const;

const COLUMNS: Column<DecisionRow>[] = [
  {
    id: "when",
    header: "When",
    cell: (row) => (
      <time dateTime={row.created_at} title={formatStamp(row.created_at)} className="whitespace-nowrap">
        {formatShortStamp(row.created_at)}
      </time>
    ),
  },
  {
    id: "decision",
    header: "Decision",
    primary: true,
    cell: (row) => (
      <span className="flex items-center gap-1.5 whitespace-nowrap">
        {row.status === "rejected" && <StatusDot tone="fault" shape="alert" label="rejected" />}
        <span className="inline-block first-letter:uppercase">{row.action}</span> <span className="font-ui font-semibold">{row.symbol}</span> {row.status}
      </span>
    ),
  },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => (row.quantity === null ? <MoneyText value={{ amount: null, currency: row.currency }} /> : formatQuantity(row.quantity)) },
  { id: "notional", header: "Value", align: "right", cell: (row) => <MoneyText value={row.notional} /> },
  {
    id: "checks",
    header: "Risk checks",
    primary: true,
    cell: (row) => {
      const failed = row.failed_checks ?? [];
      if (failed.length > 0) return <span>failed: {failed.map(humanize).join(", ")}</span>;
      return <span className="text-muted">{row.risk_checks.length > 0 ? `${row.risk_checks.length} passed` : "none recorded"}</span>;
    },
  },
  { id: "reason", header: "Reason", primary: true, cell: (row) => <span className="line-clamp-2 max-w-96 min-w-40 break-words">{row.reason}</span> },
];

interface DecisionsTabProps {
  strategy: string;
  status: string | undefined;
  onStatus: (status: string | undefined) => void;
}

/** Every approve and reject, newest first. The arrow on a row shows each risk check it went
 * through; the row itself opens the audit chain. */
export function DecisionsTab({ strategy, status, onStatus }: DecisionsTabProps) {
  const chain = useChainParam();
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery(strategyDecisionsQuery(strategy, status));
  const rows = data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <Panel title="Decisions" actions={<Segmented label="Status" value={status ?? ""} onChange={(value) => onStatus(value || undefined)} options={STATUS} />} flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={6} label="Loading decisions" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Decisions")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && (
        <>
          <DataTable
            label="Decisions"
            columns={COLUMNS}
            rows={rows}
            rowKey={(row) => row.id}
            onRowClick={(row) => chain.open("decision", row.id)}
            rowActionLabel="Show the audit chain"
            expand={(row) => (
              <>
                <p className="m-0 text-data">Decided by {humanize(row.decided_by)}</p>
                <RiskChecks checks={row.risk_checks} />
              </>
            )}
            expandLabel="risk checks"
            empty={
              <div className="p-pad">
                <EmptyState compact title={status ? `No ${status} decisions` : "No decisions yet"}>
                  A decision is recorded each time the strategy proposes a trade and the risk layer approves or rejects it.
                </EmptyState>
              </div>
            }
          />
          {rows.length > 0 && <LoadMore shown={rows.length} noun="decisions" hasMore={Boolean(hasNextPage)} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
        </>
      )}
    </Panel>
  );
}
