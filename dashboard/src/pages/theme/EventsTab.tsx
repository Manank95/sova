import { useInfiniteQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { themeEventsQuery } from "../../api/intel";
import type { ThemeEventRow } from "../../api/types";
import { formatShortStamp, formatStamp, humanize } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { DataTable, EmptyState, ErrorState, Panel, SkeletonRows, Untrusted, type Column } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { ImportanceBar, InjectionFlag } from "../news/marks";
import { carriedBy } from "../news/words";
import { LoadMore } from "../shared/LoadMore";

const when = (row: ThemeEventRow) => row.event.occurred_at ?? row.event.discovered_at ?? null;
const ROLE: Record<string, string> = { current: "part of the story", antecedent: "earlier cause or precedent" };

// Titles are fetched headlines and notes are model-written: text only.
const COLUMNS: Column<ThemeEventRow>[] = [
  { id: "when", header: "When", cell: (row) => (when(row) ? <span className="whitespace-nowrap" title={formatStamp(when(row)!)}>{formatShortStamp(when(row)!)}</span> : <span className="text-muted">unknown</span>), sortValue: (row) => when(row) ?? undefined },
  {
    id: "title",
    header: "Event",
    primary: true,
    width: "min-w-64",
    cell: (row) => (
      <span className="flex flex-col items-start gap-0.5 py-0.5 font-ui">
        <Untrusted className="text-ui [overflow-wrap:anywhere]">{row.event.title}</Untrusted>
        {(row.needs_human_review || row.event.needs_human_review) && <InjectionFlag />}
        {row.note && <span className="text-data [overflow-wrap:anywhere] text-muted">{row.note}</span>}
      </span>
    ),
  },
  { id: "role", header: "Role", primary: true, cell: (row) => ROLE[row.role] ?? row.role, sortValue: (row) => row.role },
  { id: "importance", header: "Importance", primary: true, cell: (row) => <ImportanceBar value={row.event.importance} />, sortValue: (row) => row.event.importance ?? undefined },
  { id: "type", header: "Type", cell: (row) => humanize(row.event_type), sortValue: (row) => row.event_type },
  { id: "outlets", header: "Carried by", cell: (row) => carriedBy(row.outlets, row.source_count), sortValue: (row) => row.outlets },
];

/** Every event filed under the theme, newest first, a page at a time. A row opens the event. */
export function EventsTab({ id }: { id: string }) {
  const chain = useChainParam();
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery(themeEventsQuery(id));
  const rows = data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <Panel title="Events" flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={6} label="Loading the theme's events" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "The theme's events")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && (
        <>
          {data.pages[0]?.delayed_until && (
            <div className="px-pad pt-2">
              <DelayNote until={data.pages[0].delayed_until} />
            </div>
          )}
          <DataTable
            label="Events of this theme"
            columns={COLUMNS}
            rows={rows}
            rowKey={(row) => `${row.event.id}:${row.role}`}
            onRowClick={(row) => chain.open("event", row.event.id)}
            rowActionLabel="Open the event"
            empty={
              <div className="p-pad">
                <EmptyState compact title="No event is filed under this theme">
                  Events are filed here when the theme map next runs.
                </EmptyState>
              </div>
            }
          />
          {rows.length > 0 && <LoadMore shown={rows.length} noun="events" hasMore={Boolean(hasNextPage)} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
        </>
      )}
    </Panel>
  );
}
