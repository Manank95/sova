import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { scoreboardQuery } from "../../api/intel";
import { Accuracy, countOf, EmptyState, ErrorState, Panel, SkeletonRows, Term } from "../../ui";
import { useRowNames } from "../calls/names";
import { DelayNote } from "../intel/IntelFrame";

const SHOWN = 4;

/** The forecasters with the longest record, each against a coin flip. */
export function ForecastAccuracy() {
  const { data, error, isPending, refetch } = useQuery(scoreboardQuery({ by: "agent" }));
  const rows = (data?.rows ?? [])
    .filter((row) => !row.is_baseline && row.scored > 0 && typeof row.brier === "number")
    .sort((a, b) => b.scored - a.scored)
    .slice(0, SHOWN);
  const nameOf = useRowNames("agent", rows);
  return (
    <Panel
      title={<Term id="accuracy">Forecast accuracy</Term>}
      hint="Middle of the bar: a coin toss. White mark: a simple rule."
      actions={
        <Link to="/calls" search={{}} className="text-data text-accent hover:underline hover:underline-offset-4">
          All forecasters
        </Link>
      }
      className="flex-1"
    >
      {isPending && <SkeletonRows rows={SHOWN} label="Loading forecast accuracy" />}
      {error && <ErrorState compact explanation={explainError(error, "Forecast accuracy")} onRetry={() => void refetch()} />}
      {data && rows.length === 0 && (
        <EmptyState compact title="No forecast has been scored yet">
          A forecaster appears here once one of its calls reaches its date and is checked against what happened.
        </EmptyState>
      )}
      {data?.delayed_until && (
        <div className="mb-3">
          <DelayNote until={data.delayed_until} />
        </div>
      )}
      {rows.length > 0 && (
        <ul aria-label="Forecast accuracy" className="m-0 flex list-none flex-col gap-3 p-0">
          {rows.map((row) => (
            <li key={row.key} className="grid grid-cols-[minmax(0,1fr)_minmax(7rem,1fr)] items-end gap-4">
              <span className="min-w-0 text-data">
                <span className="block truncate">{nameOf(row)}</span>
                <span className="block text-meta text-muted">{row.hit_rate === null ? `${row.scored} checked` : `${countOf(row.hit_rate, row.scored)} came true${row.mean_confidence === null ? "" : `, expected ${Math.round(row.mean_confidence * row.scored)}`}`}</span>
              </span>
              <span className="text-data">
                <Accuracy
                  scored={row.scored}
                  subject={nameOf(row)}
                  brier={row.brier}
                  reference={data?.reference_brier}
                  baselines={(row.baselines ?? []).flatMap((rule) => (typeof rule.brier === "number" ? [{ label: rule.label, brier: rule.brier }] : []))}
                />
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
