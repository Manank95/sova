import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { calibrationQuery, type ScoreboardFilters } from "../../api/intel";
import type { ScoreboardRow } from "../../api/types";
import { formatPct } from "../../lib/format";
import { EmptyState, ErrorState, ReliabilityDiagram, SkeletonRows, Stat, Term } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { Ledger } from "./Ledger";
import { AGENT_LEDGER_COLUMNS } from "./ledgerColumns";
import { ruleName } from "./names";
import { evidenceText, pairedText } from "./scoreWords";

const none = <span className="text-muted">none scored</span>;
const HEAD = "m-0 mb-2 text-ui font-semibold";

/** Under an open scoreboard row: the exact figures, whether a stated 70% came true 70% of the
 * time, the comparison with each simple rule, and the newest calls. */
export function RowDetail({ filters, row, name }: { filters: ScoreboardFilters; row: ScoreboardRow; name: string }) {
  const { data, error, isPending, refetch } = useQuery(calibrationQuery(filters, row.key));
  const rules = row.baselines ?? [];
  return (
    <div className="flex flex-col gap-6">
      {isPending && <SkeletonRows rows={4} label={`Loading the details of ${name}`} />}
      {error && <ErrorState compact explanation={explainError(error, "Calibration")} onRetry={() => void refetch()} />}
      {data && (
        <>
          <DelayNote until={data.delayed_until} />
          <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
            <Stat label="Scored calls">{data.scored}</Stat>
            <Stat label="Came true">{data.hit_rate === null ? none : formatPct(data.hit_rate * 100, 0)}</Stat>
            <Stat label="Average stated chance">{data.mean_confidence === null ? none : formatPct(data.mean_confidence * 100, 0)}</Stat>
            <Stat label="Brier score" sub={`0 is perfect, ${data.reference_brier.toFixed(2)} is always saying 50%`}>
              {data.brier === null ? none : data.brier.toFixed(3)}
            </Stat>
            <Stat label="Could not be scored">{row.unscorable}</Stat>
          </dl>
        </>
      )}
      <div className="grid gap-x-10 gap-y-6 @min-[60rem]:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        {data && (
          <section aria-label="Stated chance against outcome">
            <h3 className={HEAD}>When it said 70%, did it happen 70% of the time?</h3>
            {data.bins.some((bin) => bin.n > 0) ? (
              <ReliabilityDiagram bins={data.bins} subject={name} />
            ) : (
              <EmptyState compact title="No call of this row has been scored yet">
                The picture appears once a call is due and is scored against what happened.
              </EmptyState>
            )}
          </section>
        )}
        <div className="flex min-w-0 flex-col gap-6">
          {rules.length > 0 && (
            <section aria-label="Against simple rules">
              <h3 className={HEAD}>
                <Term id="baseline">Against simple rules</Term>
              </h3>
              <ul className="m-0 flex list-none flex-col gap-3 p-0 text-data">
                {rules.map((rule) => (
                  <li key={rule.key}>
                    <span className="block">
                      {ruleName(rule.label)}
                      {typeof rule.brier === "number" && <span className="text-muted">, Brier {rule.brier.toFixed(3)}</span>}
                    </span>
                    <span className="block text-muted">{pairedText(rule)}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section aria-label="Evidence">
            <h3 className={HEAD}>Is that enough calls to judge it?</h3>
            <p className="m-0 text-data text-muted">{evidenceText(row.evidence.text)}</p>
          </section>
        </div>
      </div>
      <section aria-label={`Calls of ${name}`} className="rounded-control border border-line bg-surface">
        <h3 className="m-0 border-b border-line px-pad py-item text-ui font-semibold">Its calls, newest first</h3>
        <Ledger filters={{ [filters.by]: row.key, market: filters.market }} columns={AGENT_LEDGER_COLUMNS} pageSize={10} label={`Calls of ${name}`} />
      </section>
    </div>
  );
}
