import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { explainError } from "../../api/errors";
import { deskAttentionQuery } from "../../api/queries";
import type { AttentionItem, Severity } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { EmptyState, ErrorState, Icon, Panel, SkeletonRows, type IconName } from "../../ui";

const MARK: Record<Severity, { icon: IconName; tone: string; word: string }> = {
  fault: { icon: "fault", tone: "text-fault", word: "Fault" },
  warn: { icon: "warn", tone: "text-signal", word: "Warning" },
  info: { icon: "info", tone: "text-info", word: "Note" },
};

/** Kinds with a mark of their own; the rest take the severity's mark. */
const KIND_ICON: Record<string, IconName> = {
  "position.past_horizon": "clock",
  "calendar.coverage": "calendar",
  "limits.changed": "lock",
  "strategy.paused": "pause",
};

const LINK = "text-accent underline underline-offset-2";

/** Where an item leads: the strategy, the audit chain of the call behind a position, or the
 * risk limits. Null when its screen is a later milestone (jobs, the audit log). */
function Follow({ item }: { item: AttentionItem }): ReactNode {
  const me = useMe();
  const chain = useChainParam();
  const target = chainRefOf(item.ref);
  if (item.kind === "limits.changed" && me.is_admin) {
    return (
      <Link to="/portfolio" search={{ tab: "limits" }} className={LINK}>
        See the risk limits
      </Link>
    );
  }
  if (item.ref?.kind === "strategy" && item.ref.id) {
    return (
      <Link to="/strategies/$key" params={{ key: item.ref.id }} search={{ tab: item.kind === "risk.repeated_rejection" ? "decisions" : undefined }} className={LINK}>
        Open {item.ref.id}
      </Link>
    );
  }
  if (target && me.sections.includes("positions")) {
    return (
      <button type="button" onClick={() => chain.open(target.kind, target.id)} className={LINK}>
        Show the audit chain
      </button>
    );
  }
  return null;
}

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
            Repeated risk rejections, stale orders, failed jobs, positions past their horizon, changed limits and expiring keys show up here.
          </EmptyState>
        )}
        {data && data.length > 0 && (
          <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
            {data.map((item) => {
              const mark = MARK[item.severity];
              return (
                <li key={`${item.kind}:${item.title}`} className="flex items-start gap-2">
                  <Icon name={KIND_ICON[item.kind] ?? mark.icon} className={`mt-0.5 shrink-0 ${mark.tone}`} />
                  <div className="min-w-0">
                    <p className="m-0 text-ui break-words">
                      <span className="sr-only">{mark.word}: </span>
                      {item.title}
                    </p>
                    {item.detail && <p className="m-0 text-data break-words text-muted">{item.detail}</p>}
                    {item.since && <p className="m-0 text-data text-muted">since {formatStamp(item.since)}</p>}
                    <p className="m-0 text-data empty:hidden">
                      <Follow item={item} />
                    </p>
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
