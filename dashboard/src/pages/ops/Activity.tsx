import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { explainError } from "../../api/errors";
import { opsActivityQuery } from "../../api/ops";
import type { ActivityItem, ActivityKind } from "../../api/types";
import { formatRelative, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { ACTIVITY_GROUPS } from "../../router";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { EmptyState, ErrorState, InjectionFlag, Panel, SelectField, SkeletonRows, Untrusted } from "../../ui";
import { ReadAgain } from "./parts";

const route = getRouteApi("/ops");
type Group = (typeof ACTIVITY_GROUPS)[number];

/** The kinds each filter asks the feed for. Every kind of the feed is in exactly one group. */
export const GROUP_KINDS: Record<Group, readonly ActivityKind[]> = {
  runs: ["run.started", "run.finished", "run.failed"],
  trading: ["decision.approved", "decision.rejected", "order.placed", "fill"],
  calls: ["prediction.registered", "prediction.scored"],
  news: ["event.triaged", "theme.updated"],
  review: ["proposal.drafted", "proposal.accepted", "proposal.rejected", "research.queued", "memory.proposed", "memory.accepted", "memory.rejected", "memory.changed", "memory.deleted", "skill.staged", "skill.activated", "skill.rejected", "review.weekly"],
  audit: ["audit"],
};
const GROUP_LABEL: Record<Group, string> = {
  runs: "Job runs",
  trading: "Decisions, orders and fills",
  calls: "Calls",
  news: "Events and themes",
  review: "Proposals, notes, skills and the weekly review",
  audit: "Audit entries",
};
const OPTIONS = [{ value: "", label: "Everything" }, ...ACTIVITY_GROUPS.map((group) => ({ value: group, label: GROUP_LABEL[group] }))];

/** The kinds whose `status` is the outcome of that very item. For the others the feed sends
 * the row's status as it is now (a "run started" item of a run that has since succeeded), or
 * repeats the kind's own word (approved, rejected), so it is not shown. */
const OWN_STATUS: ReadonlySet<ActivityKind> = new Set<ActivityKind>(["run.finished", "run.failed", "prediction.scored"]);

function Entry({ item, now }: { item: ActivityItem; now: number }) {
  const chain = useChainParam();
  const target = chainRefOf(item.refs);
  const flagId = `ops-activity-flag-${item.id}`;
  return (
    <li data-kind={item.kind} className="grid grid-cols-1 gap-x-3 gap-y-0.5 px-pad py-1.5 sm:grid-cols-[11rem_minmax(0,1fr)]">
      <span className="flex flex-wrap gap-x-2 font-data text-data text-muted sm:flex-col">
        <time dateTime={item.at}>{formatStamp(item.at)}</time>
        <span>{formatRelative(item.at, now)}</span>
      </span>
      <span className="flex min-w-0 flex-col gap-0.5">
        <span className="font-data text-data text-muted">
          {humanize(item.kind)}
          {item.status && OWN_STATUS.has(item.kind) ? `, ${item.status}` : ""}
        </span>
        {/* A title or detail can quote a fetched headline: text only, and a flagged one says so. */}
        <span className="text-ui [overflow-wrap:anywhere]">
          <Untrusted>{item.title}</Untrusted>
          {item.needs_human_review && (
            <>
              {" "}
              <InjectionFlag id={flagId} />
            </>
          )}
        </span>
        {item.detail && (
          <span className="text-data text-muted [overflow-wrap:anywhere]">
            <Untrusted>{item.detail}</Untrusted>
          </span>
        )}
        {target && (
          <span>
            <button type="button" onClick={() => chain.open(target.kind, target.id)} aria-describedby={item.needs_human_review ? flagId : undefined} className="inline-flex min-h-6 items-center text-data text-accent underline underline-offset-2">
              Show the audit chain
            </button>
          </span>
        )}
      </span>
    </li>
  );
}

/**
 * Activity: the feed that keeps the screens live, as a list with a filter. It reads the
 * newest 200 items of the last 24 hours (`GET /activity` goes no further back) once, and
 * again when asked: it is a list being read, so it does not move by itself.
 */
export default function Activity() {
  const now = useNow();
  const { kinds } = route.useSearch();
  const navigate = route.useNavigate();
  const feed = useQuery(opsActivityQuery(kinds ? GROUP_KINDS[kinds].join(",") : undefined));
  // The feed answers oldest first; a log is read newest first.
  const items = feed.data ? [...feed.data.items].reverse() : [];
  return (
    <div className="flex flex-col gap-gap">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:gap-3">
        <div className="w-full sm:max-w-xs">
          <SelectField label="Show" value={kinds ?? ""} onChange={(value) => void navigate({ search: (previous) => ({ ...previous, kinds: (value || undefined) as Group | undefined }), replace: true })} options={OPTIONS} />
        </div>
        <div className="min-w-0 flex-1">
          <ReadAgain label="Read the activity again" busy={feed.isFetching} onClick={() => void feed.refetch()}>
            {feed.data ? `${items.length} ${items.length === 1 ? "item" : "items"} of the last 24 hours, newest first${items.length >= 200 ? " (the newest 200; older ones are not listed)" : ""}. New items are not added until you read again.` : ""}
          </ReadAgain>
        </div>
      </div>
      {feed.isPending && <SkeletonRows rows={8} label="Loading the activity" />}
      {feed.error && <ErrorState explanation={explainError(feed.error, "The activity")} onRetry={() => void feed.refetch()} />}
      {feed.data && (
        <Panel title="Activity" meta={`${kinds ? GROUP_LABEL[kinds] : "everything"}; times are your time`} flush>
          {items.length === 0 ? (
            <div className="p-pad">
              <EmptyState compact title={kinds ? "Nothing of this kind in the last 24 hours" : "Nothing happened in the last 24 hours"}>
                {kinds ? 'Choose "Everything" to see the other kinds.' : "Items appear as the worker runs jobs, makes calls and trades."}
              </EmptyState>
            </div>
          ) : (
            <ol className="m-0 list-none divide-y divide-line p-0">
              {items.map((item) => (
                <Entry key={item.id} item={item} now={now} />
              ))}
            </ol>
          )}
        </Panel>
      )}
    </div>
  );
}
