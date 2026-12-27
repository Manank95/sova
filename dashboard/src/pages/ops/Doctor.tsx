import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { opsDoctorQuery } from "../../api/ops";
import type { DoctorCheck } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { Disclosure, ErrorState, Panel, SkeletonRows, Untrusted } from "../../ui";
import { CheckStatus, Notes, ReadAgain } from "./parts";

const ORDER = ["FAIL", "WARN", "OK", "SKIP"] as const;
const COUNT: Record<(typeof ORDER)[number], string> = { FAIL: "failed", WARN: "warnings", OK: "passed", SKIP: "not run" };

/** One check: its status, its name, what was found and what to do. `detail` and `hint` are
 * the probe's own sentences and may carry a path, a hostname or an error's text: text only. */
export function CheckList({ checks, label }: { checks: readonly DoctorCheck[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col p-0">
      {checks.map((check, index) => (
        <li key={`${check.name}-${index}`} data-check={check.status} className="flex items-start gap-4 border-b border-line px-pad py-item last:border-b-0">
          <CheckStatus status={check.status} />
          <span className="flex min-w-0 flex-col">
            <span className="text-ui font-semibold [overflow-wrap:anywhere]">
              <Untrusted>{check.name}</Untrusted>
            </span>
            {check.detail && (
              <span className="text-data text-muted [overflow-wrap:anywhere]">
                <Untrusted>{check.detail}</Untrusted>
              </span>
            )}
            {check.hint && (
              <span className="mt-0.5 text-data [overflow-wrap:anywhere]">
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
 * System checks: the checks `sova doctor` runs, as the server last ran them. The server keeps one
 * answer for `ttl_seconds` (the probes shell out to docker and read several tables), so
 * "Run the checks again" inside that time returns the same answer, and the page says which
 * it got. The model call (`sova doctor --llm`) is not part of this.
 */
export default function Doctor() {
  const now = useNow();
  const doctor = useQuery(opsDoctorQuery);
  const data = doctor.data;
  const having = (...wanted: readonly DoctorCheck["status"][]) => wanted.flatMap((status) => (data?.checks ?? []).filter((check) => check.status === status));
  const wrong = having("FAIL", "WARN");
  const fine = having("OK", "SKIP");
  const skipped = having("SKIP").length;
  return (
    <div className="flex animate-rise-in flex-col gap-gap">
      {doctor.isPending && <SkeletonRows rows={8} label="Running the system checks" />}
      {doctor.error && <ErrorState explanation={explainError(doctor.error, "The system checks")} onRetry={() => void doctor.refetch()} />}
      {data && (
        <>
          <ReadAgain label="Run the checks again" busy={doctor.isFetching} onClick={() => void doctor.refetch()}>
            Checked <time dateTime={data.checked_at} title={`${formatStamp(data.checked_at)} your time`}>{formatRelative(data.checked_at, now)}</time>.{" "}
            {data.cached ? `This is the server's kept answer: it runs the checks at most once every ${data.ttl_seconds} seconds.` : `The server keeps this answer for ${data.ttl_seconds} seconds.`}
          </ReadAgain>
          <Panel
            title={wrong.length === 0 ? (skipped > 0 ? `Nothing failed, ${skipped} not run` : "Every check passed") : wrong.length === 1 ? "1 check needs a look" : `${wrong.length} checks need a look`}
            meta={
              <span data-counts className="inline-flex flex-wrap gap-x-4">
                {ORDER.map((status) => (
                  <span key={status} data-count={status}>
                    {data.counts[status] ?? 0} {COUNT[status]}
                  </span>
                ))}
              </span>
            }
            flush={wrong.length > 0}
          >
            {wrong.length > 0 ? <CheckList checks={wrong} label="Checks that need a look" /> : <p className="m-0 text-ui text-muted">Nothing to do. A call to the model is not part of these checks: run <code>sova doctor --llm</code> in a terminal to test it.</p>}
          </Panel>
          {fine.length > 0 && (
            <Disclosure boxed summary={`The other ${fine.length} checks`}>
              <div className="-m-pad">
                <CheckList checks={fine} label="Other checks" />
              </div>
            </Disclosure>
          )}
          <Notes notes={data.notes ?? []} />
        </>
      )}
    </div>
  );
}
