import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { opsHealthQuery } from "../../api/queries";
import { formatSpan, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { StatusDot } from "../../ui";

const SHOWN = 2;

function Elapsed({ startedAt }: { startedAt: string }) {
  const now = useNow();
  return <span className="font-data">{formatSpan(Math.max(1000, now - new Date(startedAt).getTime()))}</span>;
}

/** Jobs and swarms in flight, on one line, with a ticking elapsed time. Reads ops health
 * (admin only). Operations has the rest. */
export function NowRunning() {
  const { data, isError } = useQuery(opsHealthQuery);
  if (isError) return <span>Running jobs could not be read</span>;
  if (!data) return null;
  const running = data.running ?? [];
  if (running.length === 0) return <span>Nothing is running</span>;
  return (
    <ul aria-label="Now running" className="m-0 flex list-none flex-wrap items-center gap-x-4 gap-y-1 p-0">
      {running.slice(0, SHOWN).map((job) => (
        <li key={job.run_id} title={`Started by: ${humanize(job.trigger)}`} className="flex items-center gap-1.5">
          <StatusDot tone="gain" shape="on" label="running" pulse />
          <span className="text-text">{humanize(job.agent)}</span>
          <Elapsed startedAt={job.started_at} />
        </li>
      ))}
      {running.length > SHOWN && (
        <li>
          <Link to="/ops" className="text-accent hover:underline hover:underline-offset-4">
            {running.length - SHOWN} more running
          </Link>
        </li>
      )}
    </ul>
  );
}
