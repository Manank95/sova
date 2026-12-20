import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { deskAttentionQuery } from "../../api/queries";
import type { Severity } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { EmptyState, ErrorState, Icon, Panel, SkeletonRows, type IconName } from "../../ui";

const MARK: Record<Severity, { icon: IconName; tone: string; word: string }> = {
  fault: { icon: "fault", tone: "text-fault", word: "Fault" },
  warn: { icon: "warn", tone: "text-signal", word: "Warning" },
  info: { icon: "info", tone: "text-info", word: "Note" },
};

/** What is waiting on the owner. Titles and details are rendered as plain text only. */
export function Attention() {
  const { data, error, isPending, refetch } = useQuery(deskAttentionQuery);
  return (
    <Panel title="Needs attention" meta={data && data.length > 0 ? String(data.length) : undefined}>
      <div id="attention" className="scroll-mt-4">
        {isPending && <SkeletonRows rows={2} label="Loading attention items" />}
        {error && <ErrorState compact explanation={explainError(error, "The attention list")} onRetry={() => void refetch()} />}
        {data && data.length === 0 && (
          <EmptyState compact title="Nothing needs you">
            Repeated risk rejections, stale orders, failed jobs and expiring keys show up here.
          </EmptyState>
        )}
        {data && data.length > 0 && (
          <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
            {data.map((item) => {
              const mark = MARK[item.severity];
              return (
                <li key={`${item.kind}:${item.title}`} className="flex items-start gap-2">
                  <Icon name={mark.icon} className={`mt-0.5 shrink-0 ${mark.tone}`} />
                  <div className="min-w-0">
                    <p className="m-0 text-ui break-words">
                      <span className="sr-only">{mark.word}: </span>
                      {item.title}
                    </p>
                    {item.detail && <p className="m-0 text-data break-words text-muted">{item.detail}</p>}
                    {item.since && <p className="m-0 text-data text-muted">since {formatStamp(item.since)}</p>}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Panel>
  );
}
