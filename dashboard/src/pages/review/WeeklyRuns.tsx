import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { reviewRunsQuery } from "../../api/review";
import type { ReviewRunOut } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { Badge, cx, Disclosure, EmptyState, ErrorState, Icon, SkeletonRows, Untrusted } from "../../ui";
import { Group } from "./Group";
import { WRAP } from "./parts";

const usd = (value: number | null | undefined, digits = 4) => (value === null || value === undefined ? "not priced" : `$${value.toFixed(digits)}`);

const STATUS: Record<string, string> = { succeeded: "Finished", failed: "Failed", running: "Running" };
const AREA: Record<string, string> = { skill: "Skill version", param: "Parameter", allocation: "Allocation" };

/** "Saturday 06:00 UTC" for the default schedule; the cron string otherwise. */
function scheduleWords(cron: string): string {
  return cron.trim() === "0 6 * * 6" ? "Saturdays at 06:00 UTC" : `cron ${cron} (UTC)`;
}

function counts(run: ReviewRunOut): string {
  if (run.dry_run) {
    const would = run.would ?? {};
    const parts = [`${would.skill_versions ?? 0} skill version(s)`, `${would.params ?? 0} parameter`, `${would.allocations ?? 0} allocation proposal(s)`];
    return `Practice run, nothing written. It would have drafted ${parts.join(", ")}.`;
  }
  return `Drafted ${(run.skill_versions ?? []).length} skill version(s) and ${(run.proposals ?? []).length} parameter or allocation proposal(s).`;
}

function Run({ run }: { run: ReviewRunOut }) {
  const refused = run.refused ?? [];
  const leftOut = run.left_out ?? [];
  return (
    <article data-run={run.run_id} className="flex min-w-0 flex-col gap-3 rounded-panel border border-line bg-surface p-pad">
      <header className="flex flex-wrap items-center gap-2">
        <h3 className="m-0 text-ui font-semibold">{formatStamp(run.started_at)}</h3>
        <Badge tone={run.status === "failed" ? "fault" : run.status === "running" ? "info" : "neutral"}>{STATUS[run.status] ?? run.status}</Badge>
        <span className="text-data text-muted">{run.trigger === "manual" ? "started by hand" : run.trigger === "schedule" ? "on schedule" : run.trigger}</span>
        {run.dry_run && <Badge tone="info">Practice run</Badge>}
      </header>
      {run.skipped && <p className="m-0 text-ui">Skipped: {run.skipped}</p>}
      {run.error && (
        <p role="note" className="m-0 flex items-start gap-1.5 text-ui">
          <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
          <span className={WRAP}>
            <Untrusted>{run.error}</Untrusted>
          </span>
        </p>
      )}
      {!run.skipped && !run.error && <p className="m-0 text-ui">{counts(run)}</p>}
      {run.summary && (
        <div>
          <p className="m-0 text-data text-muted">The reviewer&apos;s summary (model-written)</p>
          <p className={`m-0 text-ui ${WRAP}`}>
            <Untrusted>{run.summary}</Untrusted>
          </p>
        </div>
      )}
      {refused.length > 0 && (
        <div>
          <p className="m-0 text-data text-muted">Refused by Sova&apos;s policy ({refused.length}): written nowhere</p>
          <ul aria-label="Refused drafts" className="m-0 flex list-disc flex-col gap-0.5 pl-5 text-ui">
            {refused.map((r, index) => (
              // The target and the reason can quote what the model named: isolated text.
              <li key={index} className={WRAP}>
                {AREA[r.area] ?? r.area}{" "}
                <code className="font-data text-data break-all">
                  <Untrusted>{r.target}</Untrusted>
                </code>
                : <Untrusted>{r.why}</Untrusted>
              </li>
            ))}
          </ul>
        </div>
      )}
      {leftOut.length > 0 && (
        <Disclosure summary={`What the reviewer was not shown (${leftOut.length})`}>
          <ul className="m-0 flex list-disc flex-col gap-0.5 p-0 pl-4 text-data text-muted">
            {leftOut.map((line, index) => (
              <li key={index} className={WRAP}>
                {line}
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
      <Disclosure summary={`Cost ${usd(run.cost_usd)}`}>
        <dl className="m-0 flex flex-wrap gap-x-6 gap-y-1 text-data">
          <div>
            <dt className="text-muted">Model</dt>
            <dd className="m-0">{run.model ?? "none"}</dd>
          </div>
          <div>
            <dt className="text-muted">Cost</dt>
            <dd className="m-0">{usd(run.cost_usd)}</dd>
          </div>
          <div>
            <dt className="text-muted">Estimate before the call</dt>
            <dd className="m-0">{run.estimate_usd === null || run.estimate_usd === undefined ? "none" : `at most ${usd(run.estimate_usd)}`}</dd>
          </div>
          <div>
            <dt className="text-muted">Tokens in / out</dt>
            <dd className="m-0">
              {run.tokens_in ?? 0} / {run.tokens_out ?? 0}
            </dd>
          </div>
        </dl>
      </Disclosure>
    </article>
  );
}

/** Review › Weekly review (M5): the reviewer's runs, what each cost and drafted, what was refused. */
export default function WeeklyRuns() {
  const { data, error, isPending, refetch } = useQuery(reviewRunsQuery);
  if (isPending) return <SkeletonRows rows={4} label="Loading the weekly review's runs" />;
  if (error) return <ErrorState explanation={explainError(error, "The weekly review")} onRetry={() => void refetch()} />;
  return (
    <Group
      title="Weekly review runs"
      note={
        <>
          A model looks over the week and drafts improvements for you to decide. Runs {scheduleWords(data.schedule)}
          {data.next_run ? `; next ${formatStamp(data.next_run)}` : ""}.
        </>
      }
      help="One model call per run, inside the daily budget. It writes drafts only: staged skill versions and proposals, nothing that changes how Sova behaves."
    >
      {data.items.length === 0 ? (
        <EmptyState compact title="No weekly review has run yet">
          The first runs at the next scheduled time. To try one without writing anything, run <code>sova review weekly --dry-run</code> in a terminal.
        </EmptyState>
      ) : (
        <ul className={cx("m-0 grid list-none grid-cols-1 items-start gap-gap p-0", data.items.length > 1 && "@min-[60rem]:grid-cols-2")}>
          {data.items.map((run) => (
            <li key={run.run_id}>
              <Run run={run} />
            </li>
          ))}
        </ul>
      )}
    </Group>
  );
}
