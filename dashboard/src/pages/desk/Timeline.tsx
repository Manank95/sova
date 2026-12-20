import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { deskTimelineQuery } from "../../api/queries";
import type { ActivityItem, ActivityKind } from "../../api/types";
import { formatClock, formatStamp } from "../../lib/format";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { EmptyState, ErrorState, InjectionFlag, Panel, SkeletonRows, StatusDot, Untrusted, type DotShape, type Tone } from "../../ui";

const KIND: Partial<Record<ActivityKind, { word: string; tone: Tone; shape: DotShape }>> = {
  fill: { word: "fill", tone: "gain", shape: "on" },
  "order.placed": { word: "order", tone: "neutral", shape: "idle" },
  "decision.approved": { word: "approved", tone: "info", shape: "on" },
  "decision.rejected": { word: "rejected", tone: "fault", shape: "alert" },
  "prediction.registered": { word: "call", tone: "neutral", shape: "partial" },
  "prediction.scored": { word: "scored", tone: "info", shape: "partial" },
};

function Entry({ item }: { item: ActivityItem }) {
  const me = useMe();
  const chain = useChainParam();
  const kind = KIND[item.kind] ?? { word: item.kind, tone: "neutral" as const, shape: "idle" as const };
  const target = me.sections.includes("positions") ? chainRefOf(item.refs) : null;
  const flagId = `activity-flag-${item.id}`;
  const body = (
    <>
      <time dateTime={item.at} title={formatStamp(item.at)} className="font-data text-data text-muted">
        {formatClock(item.at)}
      </time>
      <StatusDot tone={kind.tone} shape={kind.shape} label={kind.word} />
      {/* Plain text: a title can quote a fetched headline; a flagged one carries the flag. */}
      <span className="text-ui break-words">
        <Untrusted>{item.title}</Untrusted>
        {item.needs_human_review && (
          <>
            {" "}
            <InjectionFlag id={flagId} />
          </>
        )}
      </span>
      {item.detail && <span className="col-start-3 line-clamp-2 text-data break-words text-muted">{item.detail}</span>}
    </>
  );
  const grid = "grid w-full grid-cols-[auto_auto_minmax(0,1fr)] items-baseline gap-x-2 py-1 text-left";
  return (
    <li>
      {target ? (
        <button type="button" onClick={() => chain.open(target.kind, target.id)} aria-label={`${item.title}. Show the audit chain`} aria-describedby={item.needs_human_review ? flagId : undefined} className={`${grid} hover:bg-raised`}>
          {body}
        </button>
      ) : (
        <div className={grid}>{body}</div>
      )}
    </li>
  );
}

/** Decisions, orders, fills and calls of the last 24 hours, newest first, fed live. */
export function Timeline() {
  const { data, error, isPending, refetch } = useQuery(deskTimelineQuery);
  return (
    <Panel title="Today" meta="last 24 hours, your time" flush>
      <div className="max-h-[32rem] overflow-auto px-pad py-1">
        {isPending && <SkeletonRows rows={5} label="Loading today's activity" />}
        {error && <ErrorState compact explanation={explainError(error, "Today's activity")} onRetry={() => void refetch()} />}
        {data && data.length === 0 && (
          <EmptyState compact title="No decisions, orders, fills or calls in the last 24 hours">
            They appear here as the worker makes them, without a reload.
          </EmptyState>
        )}
        {data && data.length > 0 && (
          <ol className="m-0 list-none divide-y divide-line p-0">
            {data.map((item) => (
              <Entry key={item.id} item={item} />
            ))}
          </ol>
        )}
      </div>
    </Panel>
  );
}
