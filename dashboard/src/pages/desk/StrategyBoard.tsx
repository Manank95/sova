import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { strategiesQuery } from "../../api/queries";
import { ErrorState, Panel, SkeletonRows } from "../../ui";
import { StrategyTable } from "../strategies/board";

/** The centrepiece of the Desk: one row per strategy, sortable, a row opens its page. */
export function StrategyBoard() {
  const { data, error, isPending, refetch } = useQuery(strategiesQuery);
  return (
    <Panel
      title="Strategy board"
      meta={data ? `${data.length} strategies` : undefined}
      actions={
        <Link to="/strategies" className="text-data text-accent underline underline-offset-2">
          Filter and search
        </Link>
      }
      flush
    >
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
      {data && <StrategyTable rows={data} empty={{ title: "No strategies are registered", body: "Seed them with make seed, then they appear here with their allocation." }} />}
    </Panel>
  );
}
