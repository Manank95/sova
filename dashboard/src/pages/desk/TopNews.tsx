import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useId } from "react";
import { explainError } from "../../api/errors";
import { eventsHeadQuery } from "../../api/intel";
import type { EventRow } from "../../api/types";
import { formatRelative, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { useChainParam } from "../../shell/audit/chainRef";
import { cx, EmptyState, ErrorState, InjectionFlag, Panel, SkeletonRows, Term, Untrusted } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";

/** News scored below this is left to the News page. */
const FLOOR = 0.5;
/** Research opens on news from here up. */
const HIGH = 0.6;
const SHOWN = 7;
/** "rss.bloomberg.markets" -> "bloomberg markets". */
const sourceName = (source: string) => humanize(source.replace(/^rss\./, ""));

const points = (importance: number | null) => Math.round((importance ?? 0) * 100);
/** When Sova found it, as on the News page: one story has one age everywhere. */
const foundAt = (row: EventRow) => row.discovered_at;

/** Most important first; of equals, the newest. */
function ranked(items: readonly EventRow[]): EventRow[] {
  return [...items].sort((a, b) => (b.importance ?? 0) - (a.importance ?? 0) || Date.parse(foundAt(b)) - Date.parse(foundAt(a))).slice(0, SHOWN);
}

function Importance({ row, lead }: { row: EventRow; lead: boolean }) {
  const score = points(row.importance);
  const high = (row.importance ?? 0) >= HIGH;
  return (
    <span className="flex w-12 shrink-0 flex-col gap-1.5">
      <span className={cx("font-data leading-none", lead ? "text-figure font-semibold tracking-[-0.02em]" : "text-ui", high ? "font-semibold" : "text-muted")}>
        <span className="sr-only">importance </span>
        {score}
      </span>
      <span aria-hidden="true" className="block h-1 bg-raised">
        <span className={cx("block h-full", high ? "bg-accent" : "bg-muted")} style={{ width: `${score}%` }} />
      </span>
    </span>
  );
}

function Facts({ row }: { row: EventRow }) {
  const now = useNow();
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-data text-muted">
      {row.source && <span title={row.source} className="first-letter:uppercase">{sourceName(row.source)}</span>}
      <time dateTime={foundAt(row)} title={formatStamp(foundAt(row))}>
        {formatRelative(foundAt(row), now)}
      </time>
      {row.symbols.length > 0 && <Untrusted className="font-data text-text">{row.symbols.slice(0, 4).join("  ")}</Untrusted>}
    </span>
  );
}

function Item({ row, lead, onOpen }: { row: EventRow; lead: boolean; onOpen: (id: string) => void }) {
  const flagId = useId();
  const flagged = row.needs_human_review;
  return (
    <li data-event={row.id} data-lead={lead || undefined}>
      <button type="button" onClick={() => onOpen(row.id)} aria-describedby={flagged ? flagId : undefined} className={cx("flex w-full items-start gap-4 px-pad text-left hover:bg-raised", lead ? "py-4" : "py-2.5")}>
        <Importance row={row} lead={lead} />
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          {/* A fetched headline: text only. */}
          <span className={cx("[overflow-wrap:anywhere]", lead ? "text-body font-semibold text-balance" : "line-clamp-2 text-ui")}>
            <Untrusted>{row.title}</Untrusted>
          </span>
          {flagged && <InjectionFlag id={flagId} className="self-start" />}
          {/* The digest of a flagged item stays behind the click, as on the News page. */}
          {lead && !flagged && row.summary && (
            <span className="line-clamp-2 text-ui text-muted [overflow-wrap:anywhere]">
              <Untrusted>{row.summary}</Untrusted>
            </span>
          )}
          <Facts row={row} />
        </span>
      </button>
    </li>
  );
}

/** The latest news that could matter, the most important first and largest. */
export default function TopNews() {
  const chain = useChainParam();
  const { data, error, isPending, refetch } = useQuery(eventsHeadQuery({ min_importance: FLOOR }));
  const items = ranked(data?.items ?? []);
  return (
    <Panel
      title={<Term id="importance">Top news</Term>}
      meta={items.length > 0 ? `the most important of the latest ${data!.items.length}` : undefined}
      actions={
        <Link to="/news" search={{}} className="text-data text-accent hover:underline hover:underline-offset-4">
          All news
        </Link>
      }
      flush
      className="h-full"
    >
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={6} label="Loading top news" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "Top news")} onRetry={() => void refetch()} />
        </div>
      )}
      {data?.delayed_until && (
        <div className="px-pad pt-3">
          <DelayNote until={data.delayed_until} />
        </div>
      )}
      {data && items.length === 0 && (
        <div className="p-pad">
          <EmptyState compact title="No important news yet">
            News that scores {FLOOR * 100} or more out of 100 appears here. The rest is on the News page.
          </EmptyState>
        </div>
      )}
      {items.length > 0 && (
        <ol aria-label="Top news" className="m-0 list-none divide-y divide-line p-0">
          {items.map((row, index) => (
            <Item key={row.id} row={row} lead={index === 0} onOpen={(id) => chain.open("event", id)} />
          ))}
        </ol>
      )}
    </Panel>
  );
}
