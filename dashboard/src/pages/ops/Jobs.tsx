import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { ApiError } from "../../api/client";
import { explainError } from "../../api/errors";
import { opsJobRunsQuery, opsJobsQuery } from "../../api/ops";
import type { OpsJob, OpsJobRun } from "../../api/types";
import { formatRelative, formatSpan, formatStamp } from "../../lib/format";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { useNow } from "../../lib/useNow";
import { Button, DataTable, Drawer, EmptyState, ErrorState, isolate, Panel, SkeletonRows, StatusDot, Untrusted, type Column } from "../../ui";
import { Notes, RunStatus, seconds, usd } from "./parts";

const route = getRouteApi("/ops");
const NARROW = "(max-width: 1023px)";

/** A run's error or skip reason. It can quote a fetched headline or a model's words: text
 * only, isolated, and broken anywhere so one long token cannot widen the page. */
/** The run has an error, a skip reason or a count of skipped items to show. */
const said = (run: OpsJobRun | null | undefined): boolean => Boolean(run && (run.error || run.skipped || (run.skipped_count ?? 0) > 0));

function RunText({ run }: { run: OpsJobRun }) {
  if (!said(run)) return null;
  return (
    <span className="block max-w-prose font-ui text-data [overflow-wrap:anywhere] whitespace-pre-wrap">
      {run.error && (
        <span data-run-error className="block">
          <span className="text-muted">error: </span>
          <Untrusted>{run.error}</Untrusted>
        </span>
      )}
      {run.skipped && (
        <span className="block">
          <span className="text-muted">skipped: </span>
          <Untrusted>{run.skipped}</Untrusted>
        </span>
      )}
      {/* A count of what the run left out, not a reason: said as a count. */}
      {typeof run.skipped_count === "number" && run.skipped_count > 0 && <span data-skipped-count className="block">{run.skipped_count} skipped</span>}
    </span>
  );
}

function When({ at, now }: { at: string; now: number }) {
  return (
    <span className="flex flex-col whitespace-nowrap">
      <time dateTime={at}>{formatStamp(at)}</time>
      <span className="text-muted">{formatRelative(at, now)}</span>
    </span>
  );
}

function jobColumns(now: number): Column<OpsJob>[] {
  return [
    {
      id: "job",
      header: "Job",
      primary: true,
      width: "min-w-44",
      sortValue: (row) => row.key,
      cell: (row) => (
        <span className="flex min-w-0 flex-col">
          <span className="font-ui text-ui font-semibold [overflow-wrap:anywhere]">{row.key}</span>
          {(row.agents.length !== 1 || row.agents[0] !== row.key) && <span className="text-muted [overflow-wrap:anywhere]">runs {row.agents.join(", ") || "no agent"}</span>}
          {(row.shared_with ?? []).length > 0 && <span data-shared className="text-muted [overflow-wrap:anywhere]">shared with {(row.shared_with ?? []).join(", ")}: they record runs under the same agent</span>}
          {!row.registered && <span data-unregistered>not in the running worker</span>}
        </span>
      ),
    },
    { id: "schedule", header: "Schedule (cron, UTC)", cell: (row) => <span className="whitespace-nowrap">{row.schedule}</span> },
    {
      id: "status",
      header: "Last scheduled runs",
      primary: true,
      sortValue: (row) => row.last_run?.status,
      cell: (row) =>
        row.last_run ? (
          <span className="flex flex-col">
            <RunStatus status={row.last_run.status} />
            {/* Several agents: the status is the worst of their newest runs; the arrow lists each. */}
            {(row.last_runs ?? []).length > 1 && <span className="whitespace-nowrap text-muted">worst of {(row.last_runs ?? []).length} agents</span>}
          </span>
        ) : (
          <span className="text-muted">never ran</span>
        ),
    },
    {
      id: "started",
      header: "Started, your time",
      // The pass: the earliest start among the agents' newest runs, and their time added up.
      // The worst run's own start and duration are in the row's expanded list.
      sortValue: (row) => row.pass_started_at ?? undefined,
      cell: (row) => (row.pass_started_at ? <When at={row.pass_started_at} now={now} /> : null),
    },
    {
      id: "duration",
      header: "Took",
      align: "right",
      sortValue: (row) => row.pass_seconds ?? undefined,
      cell: (row) => (typeof row.pass_seconds === "number" ? seconds(row.pass_seconds) : (row.last_runs ?? []).some((run) => run.status === "running") ? "still running" : ""),
    },
    {
      id: "next",
      header: "Next fire, your time",
      primary: true,
      sortValue: (row) => row.next_fire ?? undefined,
      cell: (row) => (row.next_fire ? <When at={row.next_fire} now={now} /> : <span className="text-muted">not known</span>),
    },
    // Only a failure or a skip has something to say; it is the row's last line.
    { id: "said", header: "Error or skip reason", primary: true, blank: (row) => !said(row.last_run), cell: (row) => (row.last_run ? <RunText run={row.last_run} /> : null) },
  ];
}

function runColumns(now: number, several: boolean): Column<OpsJobRun>[] {
  const columns: Column<OpsJobRun>[] = [
    { id: "started", header: "Started, your time", primary: true, cell: (row) => <When at={row.started_at} now={now} /> },
    { id: "status", header: "Status", primary: true, cell: (row) => <RunStatus status={row.status} /> },
    { id: "trigger", header: "Trigger", cell: (row) => row.trigger },
    { id: "duration", header: "Took", align: "right", primary: true, cell: (row) => (row.status === "running" ? "still running" : seconds(row.seconds)) },
    { id: "cost", header: "Model cost", align: "right", cell: (row) => (typeof row.cost_usd === "number" ? usd(row.cost_usd) : <span className="text-muted">none</span>) },
    { id: "said", header: "Error or skip reason", primary: true, blank: (row) => !said(row), cell: (row) => <RunText run={row} /> },
  ];
  if (several) columns.splice(1, 0, { id: "agent", header: "Agent", cell: (row) => row.agent });
  return columns;
}

/** One job's recorded runs, newest first, every trigger, a page at a time. */
/** The runs of the job's latest scheduled pass, one per agent step, in the order they ran. */
function Steps({ job, now }: { job: OpsJob; now: number }) {
  const steps = job.last_runs ?? [];
  if (steps.length === 0) return <p className="m-0 text-ui text-muted">No scheduled run of this job is recorded.</p>;
  return (
    <div className="flex flex-col gap-1">
      <p className="m-0 text-data text-muted">
        {steps.length === 1 ? "The newest scheduled run of this job's one agent." : `The newest scheduled run of each of this job's ${steps.length} agents, in the job's order. The row's status is the worst of them.`}
      </p>
      <DataTable label={`Newest scheduled runs of ${job.key}`} columns={runColumns(now, true)} rows={steps} rowKey={(row) => row.run_id} />
    </div>
  );
}

function RunHistory({ jobKey, shared, onClose }: { jobKey: string; shared: readonly string[]; onClose: () => void }) {
  const now = useNow();
  const runs = useInfiniteQuery(opsJobRunsQuery(jobKey));
  const pages = runs.data?.pages ?? [];
  const items = pages.flatMap((page) => page.items);
  const agents = pages[0]?.agents ?? [];
  const missing = runs.error instanceof ApiError && runs.error.status === 404;
  return (
    // The key comes from the address, so it is isolated like any text we did not write.
    <Drawer open onOpenChange={(open) => !open && onClose()} title={`Runs of ${isolate(jobKey)}`} description="Every recorded run of this job's agents, newest first: scheduled, manual and event-triggered. The list does not change by itself while you read it.">
      <div className="flex flex-col gap-gap">
        {runs.isPending && <SkeletonRows rows={6} label="Loading the runs" />}
        {missing && (
          <EmptyState compact title="This code registers no job with that key">
            The link may be old, or the job was renamed. The jobs table lists the keys that exist.
          </EmptyState>
        )}
        {runs.error && !missing && <ErrorState compact explanation={explainError(runs.error, "The run history")} onRetry={() => void runs.refetch()} />}
        {shared.length > 0 && <Notes notes={[`Shared with ${shared.join(", ")}: those jobs record their runs under the same agent, so this history holds their runs too.`]} />}
        {runs.data && (
          <>
            <DataTable
              label={`Runs of ${jobKey}`}
              columns={runColumns(now, agents.length > 1)}
              rows={items}
              rowKey={(row) => row.run_id}
              empty={
                <EmptyState compact title="No run of this job is recorded">
                  It appears here after the worker first fires it.
                </EmptyState>
              }
            />
            <div className="flex flex-wrap items-center gap-3">
              {runs.hasNextPage ? (
                <Button disabled={runs.isFetchingNextPage} onClick={() => void runs.fetchNextPage()}>
                  {runs.isFetchingNextPage ? "Loading" : "Load older runs"}
                </Button>
              ) : (
                items.length > 0 && <span className="text-data text-muted">That is every recorded run ({items.length}).</span>
              )}
              <Button variant="ghost" disabled={runs.isFetching} onClick={() => void runs.refetch()}>
                Read the runs again
              </Button>
            </div>
          </>
        )}
      </div>
    </Drawer>
  );
}

/**
 * Jobs: every job this code registers, its cron schedule, the newest scheduled run and when
 * the running worker fires it next (from the worker's heartbeat). A job can run several
 * agents: the row's status is the worst of each agent's newest scheduled run (`last_run`)
 * and the arrow lists them (`last_runs`). The table follows the activity feed; a row opens the job's
 * run history, whose address is `?job=<key>`.
 */
export default function Jobs() {
  const now = useNow();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const jobs = useQuery(opsJobsQuery);
  const open = (job: string | undefined) => void navigate({ search: (previous) => ({ ...previous, job }), replace: job === undefined });
  const data = jobs.data;
  // Below 1024 px seven columns leave the name and the error a few characters each: every
  // job is a card there, with the error on its own full-width line.
  const narrow = useMediaQuery(NARROW);
  const failed = data?.jobs.filter((job) => job.last_run?.status === "failed").length ?? 0;
  const age = data?.worker.age_seconds;
  return (
    <div className="flex flex-col gap-gap">
      {jobs.isPending && <SkeletonRows rows={8} label="Loading the jobs" />}
      {jobs.error && <ErrorState explanation={explainError(jobs.error, "The jobs")} onRetry={() => void jobs.refetch()} />}
      {data && (
        <>
          <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-ui">
            {data.worker.healthy ? <StatusDot tone="gain" shape="on" label="Worker healthy" /> : <StatusDot tone="fault" shape="alert" label="Worker not healthy" />}
            <span>
              Worker {data.worker.healthy ? "healthy" : "not healthy"}, {age === null || age === undefined ? "no heartbeat yet" : `last heartbeat ${formatSpan(age * 1000)} ago`}.
            </span>
            <span className="text-muted">
              {data.jobs.length} jobs, {failed === 0 ? "none" : failed} with a failed last run. Read {formatRelative(data.as_of, now)}.
            </span>
          </p>
          {(data.worker.problems ?? []).length > 0 && <Notes notes={data.worker.problems ?? []} />}
          <Notes notes={data.notes ?? []} />
          {(data.unknown ?? []).length > 0 && <Notes notes={[`The running worker also has jobs this code does not register: ${(data.unknown ?? []).join(", ")}.`]} />}
          <Panel title="Jobs" meta="a row opens its run history" flush>
            <DataTable
              label="Jobs"
              columns={jobColumns(now)}
              rows={data.jobs}
              rowKey={(row) => row.key}
              onRowClick={(row) => open(row.key)}
              rowActionLabel="Show the run history"
              cards={narrow}
              expand={(row) => <Steps job={row} now={now} />}
              expandLabel="each agent's newest scheduled run"
            />
          </Panel>
        </>
      )}
      {search.job && <RunHistory jobKey={search.job} shared={data?.jobs.find((job) => job.key === search.job)?.shared_with ?? []} onClose={() => open(undefined)} />}
    </div>
  );
}
