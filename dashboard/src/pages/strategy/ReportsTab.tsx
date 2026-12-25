import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { strategyReportsQuery } from "../../api/intel";
import { EmptyState, ErrorState, Panel, SkeletonRows } from "../../ui";
import { ReportList } from "../reports/ReportList";
import { kindLabel } from "../reports/reportRef";

/** The reports this strategy writes, newest first, by kind. */
export function ReportsTab({ strategy }: { strategy: string }) {
  const { data, error, isPending, refetch } = useQuery(strategyReportsQuery(strategy));
  if (isPending) return <SkeletonRows rows={6} label="Loading reports" />;
  if (error) return <ErrorState compact explanation={explainError(error, "Reports")} onRetry={() => void refetch()} />;
  if (data.items.length === 0) {
    return (
      <EmptyState compact title="This strategy has written no report">
        Not every strategy writes one. Those that do add a report here after each run.
      </EmptyState>
    );
  }
  return (
    <div className="flex flex-col gap-gap">
      {data.kinds
        .filter((kind) => data.items.some((item) => item.kind === kind.kind))
        .map((kind) => {
          const items = data.items.filter((item) => item.kind === kind.kind);
          return (
            <Panel key={kind.kind} title={kindLabel(kind.kind)} meta={`${items.length} reports`} flush>
              <div className="sv-scroll relative max-h-[32rem] overflow-auto">
                <ReportList items={items} label={`${kindLabel(kind.kind)} reports`} />
              </div>
            </Panel>
          );
        })}
    </div>
  );
}
