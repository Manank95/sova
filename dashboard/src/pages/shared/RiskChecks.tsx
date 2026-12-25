import type { RiskCheckOut } from "../../api/types";
import { humanize } from "../../lib/format";
import { Icon } from "../../ui";

/** Every risk check a decision went through: the failed ones first, each passed or failed in
 * words and a mark, with the engine's reason. The detail is blank for a viewer who may not
 * see amounts. */
export function RiskChecks({ checks }: { checks: readonly RiskCheckOut[] }) {
  if (checks.length === 0) return <p className="m-0 text-data text-muted">No risk checks were recorded for this decision.</p>;
  const failed = checks.filter((check) => !check.passed);
  const ordered = [...failed, ...checks.filter((check) => check.passed)];
  return (
    <div className="flex flex-col gap-2">
      <p className="m-0 text-data font-semibold">{failed.length === 0 ? `All ${checks.length} risk checks passed` : `${failed.length} of ${checks.length} risk checks failed`}</p>
      <ul aria-label="Risk checks" className="m-0 grid list-none gap-x-8 gap-y-1.5 p-0 text-data sm:grid-cols-2">
        {ordered.map((check) => (
          <li key={check.check} className="flex items-start gap-2">
            <Icon name={check.passed ? "check" : "fault"} size={14} className={`mt-0.5 shrink-0 ${check.passed ? "text-muted" : "text-fault"}`} />
            <span className="min-w-0 break-words">
              <span className="sr-only">{check.passed ? "passed: " : "failed: "}</span>
              <span className={check.passed ? undefined : "font-semibold"}>{humanize(check.check)}</span>
              {check.detail && <span className="text-muted"> {check.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
