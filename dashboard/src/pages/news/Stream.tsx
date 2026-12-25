import { useInfiniteQuery, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { useRef } from "react";
import { explainError, isInvalidRequest } from "../../api/errors";
import { eventsHeadQuery, eventsQuery, HEAD_SIZE, type EventFilters } from "../../api/intel";
import type { EventPage } from "../../api/types";
import { useChainParam } from "../../shell/audit/chainRef";
import { Button, EmptyState, ErrorState, SkeletonRows } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { LoadMore } from "../shared/LoadMore";
import { EventRowView } from "./EventRowView";

/**
 * The stream for one set of filters. Rows already on screen never move by themselves: when
 * the feed reports newer events, a "n new events" pill appears above the list and the reader
 * decides when to load them. Older pages come with "Load more".
 */
export function Stream({ filters, onClear }: { filters: EventFilters; onClear: () => void }) {
  const chain = useChainParam();
  const client = useQueryClient();
  const top = useRef<HTMLDivElement>(null);
  const options = eventsQuery(filters);
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage, isRefetching } = useInfiniteQuery(options);
  const head = useQuery({ ...eventsHeadQuery(filters), enabled: data !== undefined });

  if (isPending) {
    return (
      <div className="p-pad">
        <SkeletonRows rows={10} label="Loading the stream" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="p-pad">
        <ErrorState compact explanation={explainError(error, "The news stream")} onRetry={isInvalidRequest(error) ? undefined : () => void refetch()}>
          {isInvalidRequest(error) && <Button onClick={onClear}>Clear filters</Button>}
        </ErrorState>
      </div>
    );
  }
  const rows = data.pages.flatMap((page) => page.items);
  const loaded = new Set(rows.map((row) => row.id));
  // The head is the newest rows under the same filters; whatever it holds that the loaded
  // stream does not has arrived since.
  const fresh = (head.data?.items ?? []).filter((item) => !loaded.has(item.id)).length;
  const showNew = () => {
    // Keep only the first page, then refetch it: the list is rebuilt from the top once.
    client.setQueryData<InfiniteData<EventPage, string | null>>(options.queryKey, (current) => (current ? { pages: current.pages.slice(0, 1), pageParams: current.pageParams.slice(0, 1) } : current));
    void refetch();
    top.current?.scrollIntoView?.({ block: "start" });
  };
  const filtered = Object.values(filters).some((value) => value !== undefined);

  return (
    <div ref={top} className="scroll-mt-2">
      {data.pages[0]?.delayed_until && (
        <div className="px-pad pt-2">
          <DelayNote until={data.pages[0].delayed_until} />
        </div>
      )}
      {fresh > 0 && (
        <div className="sticky top-0 z-10 flex justify-center border-b border-line bg-surface py-1.5">
          <Button variant="primary" icon="sortUp" onClick={showNew} disabled={isRefetching}>
            {fresh >= HEAD_SIZE ? `${HEAD_SIZE} or more new events` : `${fresh} new ${fresh === 1 ? "event" : "events"}`}
          </Button>
        </div>
      )}
      {rows.length === 0 ? (
        <div className="p-pad">
          <EmptyState compact title={filtered ? "No news matches these filters" : "No news has been scored yet"}>
            {filtered ? "Loosen or clear a filter. Only scored news is shown unless you choose Not scored yet under Filters." : "News appears here once it has been scored; new items are announced above the list."}
          </EmptyState>
        </div>
      ) : (
        <ol aria-label="Events" className="m-0 list-none p-0">
          {rows.map((row) => (
            <EventRowView key={row.id} row={row} onOpen={(id) => chain.open("event", id)} />
          ))}
        </ol>
      )}
      {rows.length > 0 && <LoadMore shown={rows.length} noun="events" hasMore={Boolean(hasNextPage)} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
    </div>
  );
}
