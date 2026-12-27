import { useQuery } from "@tanstack/react-query";
import { eventsHeadQuery, HEAD_SIZE } from "../../api/intel";
import { formatRelative } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { useChainParam } from "../../shell/audit/chainRef";
import { Button, Panel, Untrusted } from "../../ui";
import { sinceOf } from "./Filters";
import { Score } from "./marks";
import { IMPORTANT } from "./words";

const SHOWN = 4;

/**
 * The highest scored news of the last day, ahead of the stream, which is in time order. A
 * flagged event is left to the stream, where its warning has room. The panel is an extra: with
 * nothing to show, or when its request fails, the stream below stands alone.
 */
export function TopNews({ onAll }: { onAll: () => void }) {
  const chain = useChainParam();
  const now = useNow();
  // Whole hours, so the window moves on with the clock and the request changes once an hour.
  const since = sinceOf("24h", now);
  const { data } = useQuery(eventsHeadQuery({ since, min_importance: IMPORTANT }));
  const items = (data?.items ?? []).filter((row) => !row.needs_human_review);
  if (items.length === 0) return null;
  const top = [...items].sort((a, b) => (b.importance ?? 0) - (a.importance ?? 0)).slice(0, SHOWN);
  return (
    <Panel
      title="Most important in the last day"
      hint={data!.items.length >= HEAD_SIZE ? `Highest scored of the newest ${HEAD_SIZE} important items.` : undefined}
      actions={
        <Button variant="ghost" onClick={onAll} aria-label="See all important news">
          See all
        </Button>
      }
      flush
    >
      <ol aria-label="Most important" className="m-0 grid list-none gap-px bg-line p-0 @min-[56rem]:grid-cols-2">
        {top.map((row) => (
          <li key={row.id} className="bg-surface last:odd:col-span-full">
            <button type="button" onClick={() => chain.open("event", row.id)} className="grid h-full w-full grid-cols-[3.5rem_minmax(0,1fr)] items-start gap-x-3 px-pad py-item text-left hover:bg-raised">
              <Score value={row.importance} />
              <span className="flex min-w-0 flex-col gap-1">
                <span className="line-clamp-2 text-ui font-semibold [overflow-wrap:anywhere]">
                  <Untrusted>{row.title}</Untrusted>
                </span>
                <span className="truncate text-data text-muted">{[formatRelative(row.discovered_at, now), ...row.symbols.slice(0, 3)].join(", ")}</span>
              </span>
            </button>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
