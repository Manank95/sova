import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { ApiError } from "../../api/client";
import { explainError } from "../../api/errors";
import { opsJobRunsQuery, opsJobsQuery } from "../../api/ops";
import type { OpsJob, OpsJobRun, OpsJobsOut } from "../../api/types";
import { formatClock, formatRelative, formatSpan, formatStamp } from "../../lib/format";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { useNow } from "../../lib/useNow";
import { Button, DataTable, Drawer, EmptyState, ErrorState, isolate, Panel, SkeletonRows, Stat, StatTile, StatusDot, TileRow, Untrusted, type Column } from "../../ui";
import { jobName } from "./names";
import { Notes, RunStatus, seconds, usd } from "./parts";

const route = getRouteApi("/ops");
const NARROW = "(max-width: 1023px)";

/** The run has an error, a skip reason or a count of skipped items to show. */
const said = (run: OpsJobRun | null | undefined): boolean => Boolean(run && (run.error || run.skipped || (run.skipped_count ?? 0) > 0));

/** A run's error or skip reason. It can quote a fetched headline or a model's words: text
 * only, isolated, and broken anywhere so one long token cannot widen the page. */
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

/** A moment as the time from now; the full stamp is its title and in the opened row. */
function Soon({ at, now }: { at: string; now: number }) {
  return (
    <time dateTime={at} title={`${formatStamp(at)} your time`} className="whitespace-nowrap">
      {formatRelative(at, now)}
    </time>
  );
}

function jobColumns(now: number): Column<OpsJob>[] {
  return [
    {
      id: "job",
      header: "Job",
      primary: true,
      width: "min-w-56",
      sortValue: (row) => jobName(row.key),
      cell: (row) => (
        <span className="flex min-w-0 flex-col">
          <span className="font-ui text-ui font-semibold [overflow-wrap:anywhere]">{jobName(row.key)}</span>
          <span className="text-muted [overflow-wrap:anywhere]">{row.key}</span>
        </span>
      ),
    },
    {
      id: "status",
      header: "Last run",
      primary: true,
      sortValue: (row) => row.last_run?.status,
      cell: (row) => (
        <span className="flex flex-col">
          {row.last_run ? <RunStatus status={row.last_run.status} /> : <span className="text-muted">never ran</span>}
          {!row.registered && <span data-unregistered className="text-muted">not in the running worker</span>}
        </span>
      ),
    },
    {
      id: "started",
      header: "Started",
      // The pass: the earliest start among the agents' newest runs, and their time added up.
      // The worst run's own start and duration are in the row's expanded list.
      sortValue: (row) => row.pass_started_at ?? undefined,
      cell: (row) => (row.pass_started_at ? <Soon at={row.pass_started_at} now={now} /> : null),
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
      header: "Next run",
      primary: true,
      align: "right",
      sortValue: (row) => row.next_fire ?? undefined,
      cell: (row) => (row.next_fire ? <Soon at={row.next_fire} now={now} /> : <span className="text-muted">not known</span>),
    },
  ];
}

function runColumns(now: number, several: boolean): Column<OpsJobRun>[] {
  const columns: Column<OpsJobRun>[] = [
    { id: "started", header: "Started, your time", primary: true, cell: (row) => <When at={row.started_at} now={now} /> },
    { id: "status", header: "Status", primary: true, cell: (row) => <RunStatus status={row.status} /> },
    { id: "trigger", header: "Started by", cell: (row) => row.trigger },
    { id: "duration", header: "Took", align: "right", primary: true, cell: (row) => (row.status === "running" ? "still running" : seconds(row.seconds)) },
    { id: "cost", header: "Model cost", align: "right", cell: (row) => (typeof row.cost_usd === "number" ? usd(row.cost_usd) : <span className="text-muted">none</span>) },
    { id: "said", header: "What it said", primary: true, blank: (row) => !said(row), cell: (row) => <RunText run={row} /> },
  ];
  if (several) columns.splice(1, 0, { id: "agent", header: "Agent", cell: (row) => row.agent });
  return columns;
}

/** The runs of the job's latest scheduled pass, one per agent step, in the order they ran. */
function Steps({ job, now }: { job: OpsJob; now: number }) {
  const steps = job.last_runs ?? [];
  const shared = job.shared_with ?? [];
  return (
    <div className="flex flex-col gap-4">
      <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
        <Stat label="Schedule (cron, UTC)">{job.schedule}</Stat>
        {job.pass_started_at && <Stat label="Last started, your time">{formatStamp(job.pass_started_at)}</Stat>}
        {job.next_fire && <Stat label="Next run, your time">{formatStamp(job.next_fire)}</Stat>}
        <Stat label={job.agents.length === 1 ? "Runs the agent" : "Runs the agents"}>
          <span className="[overflow-wrap:anywhere]">{job.agents.join(", ") || "none"}</span>
        </Stat>
      </dl>
      {shared.length > 0 && <Notes notes={[`Shared with ${shared.join(", ")}: they record runs under the same agent.`]} />}
      {steps.length === 0 ? (
        <p className="m-0 text-ui text-muted">No scheduled run of this job is recorded.</p>
      ) : (
        <div className="flex flex-col gap-1">
          {steps.length > 1 && <p className="m-0 text-data text-muted">The newest scheduled run of each of this job's {steps.length} agents, in the job's order. The row's status is the worst of them.</p>}
          <DataTable label={`Newest scheduled runs of ${job.key}`} columns={runColumns(now, true)} rows={steps} rowKey={(row) => row.run_id} />
        </div>
      )}
    </div>
  );
}

/** One job's recorded runs, newest first, every trigger, a page at a time. */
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

/** What is wrong, in one place; or that nothing is. */
function Health({ data, now, onOpen }: { data: OpsJobsOut; now: number; onOpen: (job: string) => void }) {
  const failed = data.jobs.filter((job) => job.last_run?.status === "failed");
  const problems = data.worker.problems ?? [];
  // Without a healthy worker nothing is registered; that is one problem, not one per job.
  const missing = data.worker.healthy ? data.jobs.filter((job) => !job.registered) : [];
  const wrong = failed.length + (data.worker.healthy ? 0 : 1) + (missing.length > 0 ? 1 : 0);
  const ran = data.jobs.filter((job) => job.last_run).length;
  const fine = data.jobs.filter((job) => job.last_run?.status === "succeeded" && !job.last_run.skipped).length;
  const other = ran - fine - failed.length;
  const next = data.jobs.filter((job) => job.next_fire && job.key !== "heartbeat").sort((a, b) => a.next_fire!.localeCompare(b.next_fire!))[0];
  const age = data.worker.age_seconds;
  const beat = age === null || age === undefined ? "no heartbeat yet" : `last heartbeat ${formatSpan(age * 1000)} ago`;
  return (
    <>
      <Panel
        title={
          <span className="inline-flex items-center gap-2.5">
            <StatusDot tone={wrong === 0 ? "gain" : "fault"} shape={wrong === 0 ? "on" : "alert"} label={wrong === 0 ? "All well" : "Needs attention"} />
            {wrong === 0 ? "Everything is running" : wrong === 1 ? "1 thing needs attention" : `${wrong} things need attention`}
          </span>
        }
        meta={`read ${formatRelative(data.as_of, now)}`}
        flush={wrong > 0}
      >
        {wrong > 0 ? (
          <ul aria-label="What needs attention" className="m-0 list-none divide-y divide-line p-0">
            {!data.worker.healthy && (
              <li className="flex flex-col gap-1 px-pad py-item">
                <span className="text-ui font-semibold">The worker is not healthy, {beat}</span>
                {problems.map((problem) => (
                  <span key={problem} className="text-data text-muted [overflow-wrap:anywhere]">{problem}</span>
                ))}
                {problems.length === 0 && <span className="text-data text-muted">Nothing runs on schedule until it is back.</span>}
              </li>
            )}
            {missing.length > 0 && (
              <li className="flex flex-col gap-1 px-pad py-item">
                <span className="text-ui font-semibold">{missing.length === 1 ? "1 job is" : `${missing.length} jobs are`} not in the running worker</span>
                <span className="text-data text-muted">{missing.map((job) => jobName(job.key)).join(", ")}. The worker may be older than this code; restart it to pick them up.</span>
              </li>
            )}
            {failed.map((job) => (
              <li key={job.key} data-failed-job={job.key} className="flex flex-wrap items-start gap-x-6 gap-y-2 px-pad py-item">
                <span className="flex min-w-0 flex-1 basis-64 flex-col gap-1">
                  <span className="text-ui font-semibold">{jobName(job.key)} failed{job.pass_started_at && ` ${formatRelative(job.pass_started_at, now)}`}</span>
                  <RunText run={job.last_run!} />
                </span>
                <Button onClick={() => onOpen(job.key)}>Show its runs</Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="m-0 text-ui text-muted">The worker is healthy and no job failed the last time it ran.</p>
        )}
      </Panel>
      <TileRow label="Health">
        <StatTile label="Worker" sub={beat}>
          {data.worker.healthy ? "Healthy" : "Not healthy"}
        </StatTile>
        <StatTile label="Last runs" sub={`${failed.length === 0 ? "none" : failed.length} failed${other > 0 ? `, ${other} skipped or still running` : ""}`}>
          {fine} of {ran} fine
        </StatTile>
        <StatTile label="Next job" sub={next ? `${jobName(next.key)}, at ${formatClock(next.next_fire!)}` : "the worker has not said"}>
          {next ? formatRelative(next.next_fire!, now) : "Not known"}
        </StatTile>
        <StatTile label="Jobs" sub="on the schedule">
          {data.jobs.length}
        </StatTile>
      </TileRow>
    </>
  );
}

/**
 * Health and jobs: what is wrong first, then every job this code registers with its newest
 * scheduled run and when the running worker fires it next (from the worker's heartbeat). A
 * job can run several agents: the row's status is the worst of each agent's newest scheduled
 * run (`last_run`) and the arrow lists them (`last_runs`) with the schedule. The table follows
 * the activity feed; a row opens the job's run history, whose address is `?job=<key>`.
 */
export default function Jobs() {
  const now = useNow();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const jobs = useQuery(opsJobsQuery);
  const open = (job: string | undefined) => void navigate({ search: (previous) => ({ ...previous, job }), replace: job === undefined });
  const data = jobs.data;
  const narrow = useMediaQuery(NARROW);
  const notes = [...(data?.notes ?? []), ...((data?.unknown ?? []).length > 0 ? [`The running worker also has jobs this code does not register: ${(data?.unknown ?? []).join(", ")}.`] : [])];
  return (
    <div className="flex animate-rise-in flex-col gap-gap">
      {jobs.isPending && <SkeletonRows rows={8} label="Loading the jobs" />}
      {jobs.error && <ErrorState explanation={explainError(jobs.error, "The jobs")} onRetry={() => void jobs.refetch()} />}
      {data && (
        <>
          <Health data={data} now={now} onOpen={open} />
          <Notes notes={notes} />
          <Panel title="Jobs" hint="Select a row for its past runs; the arrow shows its schedule and what it runs." flush>
            <DataTable
              label="Jobs"
              columns={jobColumns(now)}
              rows={data.jobs}
              rowKey={(row) => row.key}
              onRowClick={(row) => open(row.key)}
              rowActionLabel="Show the run history"
              cards={narrow}
              expand={(row) => <Steps job={row} now={now} />}
              expandLabel="the schedule and the newest runs"
            />
          </Panel>
        </>
      )}
      {search.job && <RunHistory jobKey={search.job} shared={data?.jobs.find((job) => job.key === search.job)?.shared_with ?? []} onClose={() => open(undefined)} />}
    </div>
  );
}
