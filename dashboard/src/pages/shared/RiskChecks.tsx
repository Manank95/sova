import type { RiskCheckOut } from "../../api/types";
import { humanize } from "../../lib/format";
import { Icon } from "../../ui";

/** Every risk check a decision went through: passed or failed in words and a mark, with the
 * engine's reason. The detail is blank for a viewer who may not see amounts. */
export function RiskChecks({ checks }: { checks: readonly RiskCheckOut[] }) {
  if (checks.length === 0) return <p className="m-0 text-data text-muted">No risk checks were recorded for this decision.</p>;
  const failed = checks.filter((check) => !check.passed).length;
  return (
    <div className="mt-1">
      <p className="m-0 text-data text-muted">
        {failed === 0 ? `All ${checks.length} risk checks passed` : `${failed} of ${checks.length} risk checks failed`}
      </p>
      <ul aria-label="Risk checks" className="m-0 mt-1 grid list-none gap-x-6 gap-y-0.5 p-0 text-data sm:grid-cols-2">
        {checks.map((check) => (
          <li key={check.check} className="flex items-start gap-1.5">
            <Icon name={check.passed ? "check" : "fault"} size={14} className={`mt-px shrink-0 ${check.passed ? "text-gain" : "text-fault"}`} />
            <span className="min-w-0 break-words">
              <span className="sr-only">{check.passed ? "passed: " : "failed: "}</span>
              {humanize(check.check)}
              {check.detail && <span className="text-muted"> {check.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
