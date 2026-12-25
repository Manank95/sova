import { cx } from "../../ui";
import { readStep } from "./chain";

const dayOnly = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
const dayAndYear = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "2-digit", timeZone: "UTC" });

/** The year is said unless it is this one. */
function dayWords(day: string): string {
  const at = new Date(`${day}T00:00:00Z`);
  return Number.isNaN(at.getTime()) ? day : (at.getUTCFullYear() === new Date().getUTCFullYear() ? dayOnly : dayAndYear).format(at);
}

/** The analysis' causal chain as connected steps, in the order the analyst gave them, each
 * with its day in front when it has one. Model-written and quoting headlines: text only. */
export function CausalChain({ steps }: { steps: readonly string[] }) {
  const read = steps.map(readStep);
  const dated = read.some((step) => step.day);
  return (
    <ol aria-label="Causal chain" className="m-0 list-none p-0">
      {read.map((step, index) => {
        const last = index === read.length - 1;
        return (
          <li key={index} className={cx("relative grid gap-x-3 pb-4 last:pb-0", dated ? "grid-cols-[4.75rem_0.75rem_minmax(0,1fr)]" : "grid-cols-[0.75rem_minmax(0,1fr)]")}>
            {dated && (
              <span title={step.day ?? undefined} className="pt-px text-right font-data text-data whitespace-nowrap text-muted">
                {step.day ? dayWords(step.day) : ""}
              </span>
            )}
            <span aria-hidden="true" className="relative">
              {!last && <span className="absolute top-3 -bottom-5 left-[4px] w-px bg-line" />}
              {/* The last step is where the story stands now. */}
              <span className={cx("absolute top-1.5 left-0 size-[9px] rounded-full border-2", last ? "border-accent bg-accent" : "border-muted bg-surface")} />
            </span>
            <p className="m-0 max-w-[80ch] text-ui break-words">{step.text}</p>
          </li>
        );
      })}
    </ol>
  );
}
