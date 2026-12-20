import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { opsDoctorQuery } from "../../api/ops";
import type { DoctorCheck } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { ErrorState, Panel, SkeletonRows, Untrusted } from "../../ui";
import { CheckStatus, Notes, ReadAgain } from "./parts";

const ORDER = ["FAIL", "WARN", "OK", "SKIP"] as const;

/** One check: its status, its name, what was found and what to do. `detail` and `hint` are
 * the probe's own sentences and may carry a path, a hostname or an error's text: text only. */
export function CheckList({ checks, label }: { checks: readonly DoctorCheck[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col p-0">
      {checks.map((check, index) => (
        <li key={`${check.name}-${index}`} data-check={check.status} className="flex items-start gap-2 border-b border-line px-pad py-1.5 last:border-b-0">
          <CheckStatus status={check.status} />
          <span className="flex min-w-0 flex-col">
            <span className="text-ui font-semibold [overflow-wrap:anywhere]">
              <Untrusted>{check.name}</Untrusted>
            </span>
            {check.detail && (
              <span className="text-ui [overflow-wrap:anywhere]">
                <Untrusted>{check.detail}</Untrusted>
              </span>
            )}
            {check.hint && (
              <span className="text-data text-muted [overflow-wrap:anywhere]">
                To fix: <Untrusted>{check.hint}</Untrusted>
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Doctor: the checks `sova doctor` runs, as the server last ran them. The server keeps one
 * answer for `ttl_seconds` (the probes shell out to docker and read several tables), so
 * "Run the checks again" inside that time returns the same answer, and the page says which
 * it got. The model call (`sova doctor --llm`) is not part of this.
 */
export default function Doctor() {
  const now = useNow();
  const doctor = useQuery(opsDoctorQuery);
  const data = doctor.data;
  // Failures first, then warnings: what needs doing is at the top.
  const checks = data ? [...data.checks].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status)) : [];
  return (
    <div className="flex flex-col gap-gap">
      {doctor.isPending && <SkeletonRows rows={8} label="Running the doctor's checks" />}
      {doctor.error && <ErrorState explanation={explainError(doctor.error, "The doctor's checks")} onRetry={() => void doctor.refetch()} />}
      {data && (
        <>
          <ReadAgain label="Run the checks again" busy={doctor.isFetching} onClick={() => void doctor.refetch()}>
            Checked <time dateTime={data.checked_at}>{formatStamp(data.checked_at)}</time> your time ({formatRelative(data.checked_at, now)}).{" "}
            {data.cached ? `This is the server's kept answer: it runs the checks at most once every ${data.ttl_seconds} seconds.` : `Freshly run. The server keeps this answer for ${data.ttl_seconds} seconds, so a press inside that time returns it again.`}
          </ReadAgain>
          <p data-counts className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-ui">
            {ORDER.map((status) => (
              <span key={status} className="inline-flex items-center gap-1.5">
                <CheckStatus status={status} />
                <span className="font-data">{data.counts[status] ?? 0}</span>
              </span>
            ))}
          </p>
          <Panel title="Checks" meta={`${data.checks.length} checks, failures first`} flush>
            <CheckList checks={checks} label="Doctor checks" />
          </Panel>
          <Notes notes={[...(data.notes ?? []), "The model itself is not called from here. Run `sova doctor --llm` in a terminal for that check."]} />
        </>
      )}
    </div>
  );
}
