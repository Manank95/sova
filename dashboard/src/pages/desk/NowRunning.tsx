import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { opsHealthQuery } from "../../api/queries";
import { formatSpan, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { EmptyState, ErrorState, Panel, SkeletonRows, StatusDot } from "../../ui";

function Elapsed({ startedAt }: { startedAt: string }) {
  const now = useNow();
  return <span className="font-data">{formatSpan(Math.max(1000, now - new Date(startedAt).getTime()))}</span>;
}

/** Jobs and swarms in flight, with a ticking elapsed time. Reads ops health (admin only). */
export function NowRunning() {
  const { data, error, isPending, refetch } = useQuery(opsHealthQuery);
  const running = data?.running ?? [];
  return (
    <Panel title="Now running" meta={running.length > 0 ? String(running.length) : undefined}>
      {isPending && <SkeletonRows rows={1} label="Loading running jobs" />}
      {error && <ErrorState compact explanation={explainError(error, "The list of running jobs")} onRetry={() => void refetch()} />}
      {data && running.length === 0 && (
        <EmptyState compact title="Nothing is running">
          Agent runs and research swarms appear here while they work.
        </EmptyState>
      )}
      {running.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-ui">
          {running.map((job) => (
            <li key={job.run_id} className={`flex items-center gap-2 ${job.parent_run_id ? "pl-4" : ""}`}>
              <StatusDot tone="gain" shape="on" label="running" pulse />
              <span className="min-w-0 flex-1 truncate">
                {humanize(job.agent)} <span className="text-muted">{humanize(job.trigger)}</span>
              </span>
              <Elapsed startedAt={job.started_at} />
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
