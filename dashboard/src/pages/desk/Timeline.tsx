import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { deskTimelineQuery } from "../../api/queries";
import type { ActivityItem, ActivityKind } from "../../api/types";
import { formatClock, formatStamp } from "../../lib/format";
import { EmptyState, ErrorState, Panel, SkeletonRows, StatusDot, type DotShape, type Tone } from "../../ui";

const KIND: Partial<Record<ActivityKind, { word: string; tone: Tone; shape: DotShape }>> = {
  fill: { word: "fill", tone: "gain", shape: "on" },
  "order.placed": { word: "order", tone: "neutral", shape: "idle" },
  "decision.approved": { word: "approved", tone: "info", shape: "on" },
  "decision.rejected": { word: "rejected", tone: "fault", shape: "alert" },
  "prediction.registered": { word: "call", tone: "neutral", shape: "partial" },
  "prediction.scored": { word: "scored", tone: "info", shape: "partial" },
};

function Entry({ item }: { item: ActivityItem }) {
  const kind = KIND[item.kind] ?? { word: item.kind, tone: "neutral" as const, shape: "idle" as const };
  return (
    <li className="grid grid-cols-[auto_auto_minmax(0,1fr)] items-baseline gap-x-2 py-1">
      <time dateTime={item.at} title={formatStamp(item.at)} className="font-data text-data text-muted">
        {formatClock(item.at)}
      </time>
      <StatusDot tone={kind.tone} shape={kind.shape} label={kind.word} />
      {/* Plain text: a title can quote a fetched headline. */}
      <p className="m-0 text-ui break-words">{item.title}</p>
      {item.detail && <p className="col-start-3 m-0 line-clamp-2 text-data break-words text-muted">{item.detail}</p>}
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
