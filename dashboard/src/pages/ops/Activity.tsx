import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { opsActivityQuery } from "../../api/ops";
import type { ActivityItem, ActivityKind } from "../../api/types";
import { formatRelative, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { ACTIVITY_GROUPS } from "../../router";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { Button, Disclosure, EmptyState, ErrorState, InjectionFlag, Panel, SelectField, SkeletonRows, Untrusted } from "../../ui";
import { capital } from "../portfolio/names";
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

/** A detail past this many characters opens on a click. */
const LONG = 160;
/** Items drawn at first and added by each "Show more". */
const PAGE = 50;

function Entry({ item, now }: { item: ActivityItem; now: number }) {
  const chain = useChainParam();
  const target = chainRefOf(item.refs);
  const flagId = `ops-activity-flag-${item.id}`;
  return (
    <li data-kind={item.kind} className="grid grid-cols-1 gap-x-6 gap-y-0.5 px-pad py-item sm:grid-cols-[6.5rem_11rem_minmax(0,1fr)_auto]">
      <time dateTime={item.at} title={`${formatStamp(item.at)} your time`} className="text-data text-muted">
        {formatRelative(item.at, now)}
      </time>
      <span className="text-data text-muted">
        {capital(humanize(item.kind))}
        {item.status && OWN_STATUS.has(item.kind) ? `, ${item.status}` : ""}
      </span>
      <span className="flex min-w-0 flex-col gap-0.5">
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
        {item.detail &&
          (item.detail.length > LONG ? (
            <Disclosure summary="More">
              <span className="text-data text-muted [overflow-wrap:anywhere]">
                <Untrusted>{item.detail}</Untrusted>
              </span>
            </Disclosure>
          ) : (
            <span className="text-data text-muted [overflow-wrap:anywhere]">
              <Untrusted>{item.detail}</Untrusted>
            </span>
          ))}
      </span>
      {target && (
        <span>
          <button type="button" onClick={() => chain.open(target.kind, target.id)} aria-describedby={item.needs_human_review ? flagId : undefined} className="inline-flex min-h-6 items-center text-data underline decoration-line underline-offset-4 hover:decoration-text">
            Show the audit chain
          </button>
        </span>
      )}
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
  const [limit, setLimit] = useState(PAGE);
  const items = feed.data ? [...feed.data.items].reverse() : [];
  return (
    <div className="flex animate-rise-in flex-col gap-gap">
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
        <Panel title="Activity" meta={kinds ? GROUP_LABEL[kinds] : "everything"} flush>
          {items.length === 0 ? (
            <div className="p-pad">
              <EmptyState compact title={kinds ? "Nothing of this kind in the last 24 hours" : "Nothing happened in the last 24 hours"}>
                {kinds ? 'Choose "Everything" to see the other kinds.' : "Items appear as the worker runs jobs, makes calls and trades."}
              </EmptyState>
            </div>
          ) : (
            <ol className="m-0 list-none divide-y divide-line p-0">
              {items.slice(0, limit).map((item) => (
                <Entry key={item.id} item={item} now={now} />
              ))}
            </ol>
          )}
          {items.length > limit && (
            <div className="flex items-center gap-3 border-t border-line px-pad py-item text-data text-muted">
              <Button onClick={() => setLimit((current) => current + PAGE)}>Show more</Button>
              {limit} of {items.length} shown
            </div>
          )}
        </Panel>
      )}
    </div>
  );
}
