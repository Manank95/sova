import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { callFacetsQuery, maturingCallsQuery } from "../../api/intel";
import { formatPct } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { EmptyState, ErrorState, Panel, SkeletonRows } from "../../ui";
import { Horizon } from "../calls/horizon";
import { nameOf } from "../calls/names";
import { DelayNote } from "../intel/IntelFrame";

const SHOWN = 6;

/** Open calls nearest their horizon, each counting down. A row opens its audit chain. */
export default function CallsMaturing() {
  const chain = useChainParam();
  // The server orders open calls by horizon, soonest first; nothing is sorted here.
  const { data, error, isPending, refetch } = useQuery(maturingCallsQuery(SHOWN));
  const facets = useQuery(callFacetsQuery).data;
  const soonest = data?.items ?? [];
  return (
    <Panel
      title="Calls due next"
      hint="checked against what happened once their date has passed"
      actions={
        <Link to="/calls" search={{ status: "open" }} className="text-data text-accent hover:underline hover:underline-offset-4">
          All open calls
        </Link>
      }
      flush
      className="h-full"
    >
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={SHOWN} label="Loading open calls" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Open calls")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && soonest.length === 0 && (
        <div className="p-pad">
          <EmptyState compact title="No call is open">
            A call appears here from the moment an agent makes it until its date arrives.
          </EmptyState>
        </div>
      )}
      {data?.delayed_until && (
        <div className="px-pad pt-3">
          <DelayNote until={data.delayed_until} />
        </div>
      )}
      {soonest.length > 0 && (
        <ol aria-label="Calls due next" className="m-0 list-none divide-y divide-line p-0">
          {soonest.map((row) => (
            <li key={row.id}>
              <button type="button" onClick={() => chain.open("prediction", row.id)} aria-label={`${row.symbol ?? row.market ?? "market"} ${row.direction}. Show the audit chain`} className="grid w-full grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-0.5 px-pad py-item text-left hover:bg-raised">
                <span className="min-w-0 truncate text-ui">
                  <span className="font-semibold">{row.symbol ?? row.market ?? "market"}</span> {row.direction}
                </span>
                <span className="font-data text-data">
                  <Horizon row={row} />
                </span>
                <span className="min-w-0 truncate text-data text-muted" title={row.agent ?? undefined}>
                  {row.agent ? nameOf(facets, "agent", row.agent) : "no agent"}
                </span>
                <span className="text-right text-data text-muted">{formatPct(row.confidence * 100, 0)} likely</span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}
