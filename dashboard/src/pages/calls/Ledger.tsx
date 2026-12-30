import { useInfiniteQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { explainError, isInvalidRequest } from "../../api/errors";
import { ledgerQuery, type LedgerFilters } from "../../api/intel";
import type { LedgerRow } from "../../api/types";
import { useChainParam } from "../../shell/audit/chainRef";
import { Button, DataTable, EmptyState, ErrorState, SkeletonRows, type Column } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { LoadMore } from "../shared/LoadMore";
import { LEDGER_COLUMNS } from "./ledgerColumns";

interface LedgerProps {
  filters: LedgerFilters;
  columns?: Column<LedgerRow>[];
  pageSize?: number;
  /** Names the table: "Calls of research.synthesizer". */
  label?: string;
  /** Said when nothing matches. */
  empty?: ReactNode;
  /** Clears the filters; offered when the server refuses them as not valid. */
  onClear?: () => void;
}

/** Predictions newest first, a page at a time. A row opens its audit chain. */
export function Ledger({ filters, columns = LEDGER_COLUMNS, pageSize, label = "Calls", empty, onClear }: LedgerProps) {
  const chain = useChainParam();
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery(ledgerQuery(filters, pageSize));
  if (isPending) {
    return (
      <div className="p-pad">
        <SkeletonRows rows={5} label="Loading calls" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="p-pad">
        <ErrorState compact explanation={explainError(error, "The calls")} onRetry={isInvalidRequest(error) ? undefined : () => void refetch()}>
          {isInvalidRequest(error) && onClear && <Button onClick={onClear}>Clear filters</Button>}
        </ErrorState>
      </div>
    );
  }
  const rows = data.pages.flatMap((page) => page.items);
  const filtered = Object.values(filters).some(Boolean);
  return (
    <>
      {data.pages[0]?.delayed_until && (
        <div className="px-pad pt-2">
          <DelayNote until={data.pages[0].delayed_until} />
        </div>
      )}
      <DataTable
        label={label}
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        onRowClick={(row) => chain.open("prediction", row.id)}
        rowActionLabel="Show the audit chain"
        empty={
          <div className="p-pad">
            {empty ?? (
              <EmptyState compact title={filtered ? "No call matches these filters" : "No call has been made yet"}>
                {filtered ? "Loosen or clear a filter to see more calls." : "Calls appear here when an agent makes a prediction."}
              </EmptyState>
            )}
          </div>
        }
      />
      {rows.length > 0 && <LoadMore shown={rows.length} noun="calls" hasMore={Boolean(hasNextPage)} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
    </>
  );
}
