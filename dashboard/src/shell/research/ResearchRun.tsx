import { useQuery } from "@tanstack/react-query";
import { researchRunQuery } from "../../api/chat";
import { ApiError } from "../../api/client";
import type { ResearchRunOut } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { InjectionFlag, StatusDot, Untrusted } from "../../ui";
import { useChainParam } from "../audit/chainRef";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Where the run stands, from what the server reports. A skip always carries the worker's reason. */
function stateWords(run: ResearchRunOut): string {
  if (run.state === "queued") return "Queued: waiting for the worker's next intelligence pass. Nothing has run yet.";
  if (run.state === "skipped") return `Skipped by the worker, no research ran: ${run.detail || "it gave no reason"}.`;
  const status = run.swarm_status ? `, ${run.swarm_status}` : "";
  const calls = (run.predictions ?? []).length;
  return `Opened${status}${run.claimed_at ? ` at ${formatStamp(run.claimed_at)}` : ""}${calls > 0 ? `; ${plural(calls, "call", "calls")} registered so far` : ""}.`;
}

/**
 * One research run and its live state, read from `/research/runs/{id}` and asked again every
 * few seconds while it is queued. The event title is a headline: text only.
 */
export function ResearchRun({ id }: { id: string }) {
  const chain = useChainParam();
  const { data, error, isPending } = useQuery(researchRunQuery(id));
  if (isPending) return <p role="status" className="m-0 text-data text-muted">Loading the research run</p>;
  if (error) {
    const gone = error instanceof ApiError && error.status === 404;
    return <p className="m-0 text-data text-muted">{gone ? "This research run is not on record." : "The state of this research run did not load; it is listed under the event in News."}</p>;
  }
  const tone = data.state === "queued" ? "info" : data.state === "opened" ? "gain" : "neutral";
  const flagId = `run-flag-${id}`;
  return (
    <div data-run={data.state} className="flex min-w-0 flex-col gap-0.5 text-data">
      <p className="m-0 flex min-w-0 flex-wrap items-baseline gap-x-1.5">
        <span className="shrink-0 text-muted">Research on</span>
        <button type="button" aria-describedby={data.needs_human_review ? flagId : undefined} onClick={() => chain.open("event", data.event_id)} className="min-w-0 text-left text-accent underline underline-offset-2 [overflow-wrap:anywhere]">
          <Untrusted>{data.event_title || data.event_id}</Untrusted>
        </button>
        {data.needs_human_review && <InjectionFlag id={flagId} />}
      </p>
      <p role="status" className="m-0 flex items-start gap-1.5">
        <span className="mt-0.5">
          <StatusDot tone={tone} shape={data.state === "queued" ? "idle" : data.state === "opened" ? "on" : "partial"} label={data.state} />
        </span>
        <span className="min-w-0 [overflow-wrap:anywhere]">{stateWords(data)}</span>
      </p>
    </div>
  );
}
