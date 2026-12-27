import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useRef, type ReactNode } from "react";
import { explainError } from "../../api/errors";
import { deskAttentionQuery } from "../../api/queries";
import type { AttentionItem, Severity } from "../../api/types";
import { formatStamp } from "../../lib/format";
import { chainRefOf, useChainParam } from "../../shell/audit/chainRef";
import { useMe } from "../../shell/MeContext";
import { Disclosure, EmptyState, ErrorState, Icon, Panel, SkeletonRows, type IconName } from "../../ui";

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

const LINK = "text-accent hover:underline hover:underline-offset-4";

/** A title can run on after a semicolon with the working; the first clause is the point. */
function split(title: string): [string, string] {
  const at = title.indexOf("; ");
  return at < 0 ? [title, ""] : [title.slice(0, at), title.slice(at + 2)];
}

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

function Item({ item }: { item: AttentionItem }) {
  const mark = MARK[item.severity];
  const [head, rest] = split(item.title);
  return (
    <li className="flex items-start gap-3 px-pad py-item">
      <Icon name={KIND_ICON[item.kind] ?? mark.icon} className={`mt-0.5 shrink-0 ${mark.tone}`} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <p className="m-0 text-ui break-words">
          <span className="sr-only">{mark.word}: </span>
          {head}
        </p>
        {item.since && <p className="m-0 text-data text-muted">since {formatStamp(item.since)}</p>}
        <p className="m-0 text-data empty:hidden">
          <Follow item={item} />
        </p>
        {(rest || item.detail) && (
          <Disclosure summary="Details">
            <div className="flex flex-col gap-1.5 text-data [overflow-wrap:anywhere] text-muted">
              {rest && <p className="m-0">{rest}</p>}
              {item.detail && <p className="m-0">{item.detail}</p>}
            </div>
          </Disclosure>
        )}
      </div>
    </li>
  );
}

/** What is waiting on the owner. Titles and details are rendered as plain text only. The flag
 * in the top bar leads to `#attention`. */
export function Attention() {
  const { data, error, isPending, refetch } = useQuery(deskAttentionQuery);
  const box = useRef<HTMLDivElement>(null);
  const settled = !isPending;
  // The router looks for the address's anchor before this panel exists: an address opened
  // directly is followed here, once.
  useEffect(() => {
    if (settled && window.location.hash === "#attention") box.current?.scrollIntoView({ block: "start" });
  }, [settled]);
  return (
    <div ref={box} id="attention" className="scroll-mt-4">
      <Panel title="Needs attention" meta={data && data.length > 0 ? String(data.length) : undefined} flush>
        {isPending && (
          <div className="p-pad">
            <SkeletonRows rows={2} label="Loading attention items" />
          </div>
        )}
        {error && (
          <div className="p-pad">
            <ErrorState compact explanation={explainError(error, "The attention list")} onRetry={() => void refetch()} />
          </div>
        )}
        {data && data.length === 0 && (
          <div className="p-pad">
            <EmptyState compact title="Nothing needs you">
              Trades refused again and again, failed jobs, overdue positions, changed limits and expiring keys show up here.
            </EmptyState>
          </div>
        )}
        {data && data.length > 0 && (
          <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
            {data.map((item) => (
              <Item key={`${item.kind}:${item.title}`} item={item} />
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
