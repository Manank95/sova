import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { maturingCallsQuery } from "../../api/intel";
import { formatPct } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { EmptyState, ErrorState, Panel, SkeletonRows } from "../../ui";
import { Horizon } from "../calls/horizon";
import { DelayNote } from "../intel/IntelFrame";

const SHOWN = 6;

/** Open calls nearest their horizon, each counting down. A row opens its audit chain. */
export default function CallsMaturing() {
  const chain = useChainParam();
  // The server orders open calls by horizon, soonest first; nothing is sorted here.
  const { data, error, isPending, refetch } = useQuery(maturingCallsQuery(SHOWN));
  const soonest = data?.items ?? [];
  return (
    <Panel
      title="Calls maturing"
      meta={data ? "nearest their horizon" : undefined}
      actions={
        <Link to="/calls" search={{ status: "open" }} className="text-data text-accent underline underline-offset-2">
          All open calls
        </Link>
      }
      flush
    >
      <div className="px-pad py-1">
        {isPending && <SkeletonRows rows={4} label="Loading open calls" />}
        {error && <ErrorState compact explanation={explainError(error, "Open calls")} onRetry={() => void refetch()} />}
        {data && soonest.length === 0 && (
          <EmptyState compact title="No call is open">
            A call appears here from the moment an agent registers it until its horizon ends.
          </EmptyState>
        )}
        {data?.delayed_until && (
          <div className="py-1">
            <DelayNote until={data.delayed_until} />
          </div>
        )}
        {soonest.length > 0 && (
          <ol aria-label="Calls maturing" className="m-0 list-none divide-y divide-line p-0">
            {soonest.map((row) => (
              <li key={row.id}>
                <button type="button" onClick={() => chain.open("prediction", row.id)} aria-label={`${row.symbol ?? row.market ?? "market"} ${row.direction}. Show the audit chain`} className="grid w-full grid-cols-[minmax(0,1fr)_auto] gap-x-3 py-1 text-left hover:bg-raised">
                  <span className="min-w-0 truncate text-ui">
                    <span className="font-semibold">{row.symbol ?? row.market ?? "market"}</span> {row.direction} <span className="font-data text-data text-muted">at {formatPct(row.confidence * 100, 0)}</span>
                  </span>
                  <span className="font-data text-data">
                    <Horizon row={row} />
                  </span>
                  <span className="col-span-2 truncate font-data text-data text-muted">{row.agent ?? "no agent"}</span>
                </button>
              </li>
            ))}
          </ol>
        )}
      </div>
    </Panel>
  );
}
