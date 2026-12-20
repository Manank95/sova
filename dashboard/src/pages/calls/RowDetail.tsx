import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { calibrationQuery, type ScoreboardFilters } from "../../api/intel";
import { formatPct } from "../../lib/format";
import { EmptyState, ErrorState, ReliabilityDiagram, SkeletonRows, Stat } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { Ledger } from "./Ledger";
import { AGENT_LEDGER_COLUMNS } from "./ledgerColumns";

const none = <span className="text-muted">none scored</span>;

/** Under an open scoreboard row: how well stated probability matched outcome, then its calls. */
export function RowDetail({ filters, rowKey }: { filters: ScoreboardFilters; rowKey: string }) {
  const { data, error, isPending, refetch } = useQuery(calibrationQuery(filters, rowKey));
  return (
    <div className="flex flex-col gap-gap">
      {isPending && <SkeletonRows rows={4} label={`Loading the calibration of ${rowKey}`} />}
      {error && <ErrorState compact explanation={explainError(error, "Calibration")} onRetry={() => void refetch()} />}
      {data && (
        <>
          <DelayNote until={data.delayed_until} />
          <dl className="m-0 flex flex-wrap gap-x-8 gap-y-2">
            <Stat label="Scored calls">{data.scored}</Stat>
            <Stat label="Came true">{data.hit_rate === null ? none : formatPct(data.hit_rate * 100, 0)}</Stat>
            <Stat label="Brier score" sub={`0 is perfect, ${data.reference_brier.toFixed(2)} is always saying 50%`}>
              {data.brier === null ? none : data.brier.toFixed(3)}
            </Stat>
            <Stat label="Mean stated probability">{data.mean_confidence === null ? none : formatPct(data.mean_confidence * 100, 0)}</Stat>
          </dl>
          {data.bins.some((bin) => bin.n > 0) ? (
            <ReliabilityDiagram bins={data.bins} subject={rowKey} />
          ) : (
            <EmptyState compact title="No call of this row has been scored yet">
              The reliability diagram appears once a call reaches its horizon and is scored against what happened.
            </EmptyState>
          )}
        </>
      )}
      <section aria-label={`Calls of ${rowKey}`} className="rounded-control border border-line bg-surface">
        <h3 className="m-0 border-b border-line px-pad py-1.5 text-ui font-semibold">Its calls, newest first</h3>
        <Ledger filters={{ [filters.by]: rowKey, market: filters.market }} columns={AGENT_LEDGER_COLUMNS} pageSize={10} label={`Calls of ${rowKey}`} />
      </section>
    </div>
  );
}
