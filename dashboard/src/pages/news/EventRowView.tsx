import { useId } from "react";
import type { EventRow } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { Badge, cx, Untrusted } from "../../ui";
import { InjectionFlag, Score, SymbolChip, ThemeChip } from "./marks";
import { carriedBy, IMPORTANT, outOf100, swarmWords } from "./words";

const SYMBOLS_SHOWN = 3;

interface EventRowViewProps {
  row: EventRow;
  onOpen: (id: string) => void;
}

/**
 * One event of the stream: how much it matters, the headline, one line of what happened, and
 * what it touches. The rest (type, relevance, why it was not researched, duplicates, the
 * graph) is in the drawer the row opens.
 *
 * The title is a fetched headline and the summary a model's digest of fetched text: both are
 * rendered as text. An event flagged as a possible injected instruction is framed in the
 * signal colour, says so, and shows its title only: its summary stays behind a deliberate
 * click on the row.
 */
export function EventRowView({ row, onOpen }: EventRowViewProps) {
  const now = useNow();
  const flagged = row.needs_human_review;
  const flagId = useId();
  const more = row.symbols.length - SYMBOLS_SHOWN;
  const important = (row.importance ?? 0) >= IMPORTANT;
  const researched = row.swarm.state === "opened" || row.swarm.state === "queued";
  return (
    <li
      data-event={row.id}
      data-flagged={flagged || undefined}
      onClick={() => onOpen(row.id)}
      className={cx(
        "grid cursor-pointer grid-cols-[3rem_minmax(0,1fr)] items-start gap-x-3 border-b border-line px-pad py-item last:border-b-0 hover:bg-raised sm:grid-cols-[3.5rem_minmax(0,1fr)_auto]",
        flagged && "border-l-4 border-l-signal bg-bg",
      )}
    >
      <Score value={row.importance} />
      <div className="flex min-w-0 flex-col gap-1">
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpen(row.id);
          }}
          aria-describedby={flagged ? flagId : undefined}
          className={cx("inline-flex min-h-8 items-center self-start text-left text-ui [overflow-wrap:anywhere] hover:underline sm:min-h-0", (important || flagged) && "font-semibold")}
        >
          <Untrusted>{row.title}</Untrusted>
        </button>
        {flagged && <InjectionFlag id={flagId} className="self-start" />}
        {!flagged && row.summary && <p className="m-0 line-clamp-2 text-data break-words text-muted sm:line-clamp-1">{row.summary}</p>}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-data text-muted">
          <When row={row} now={now} className="sm:hidden" />
          {row.symbols.length > 0 && (
            <span className="inline-flex flex-wrap items-center gap-1.5">
              {row.symbols.slice(0, SYMBOLS_SHOWN).map((symbol) => (
                <SymbolChip key={symbol} symbol={symbol} />
              ))}
              {more > 0 && <span title={row.symbols.slice(SYMBOLS_SHOWN).join(", ")}>and {more} more</span>}
            </span>
          )}
          {row.theme && <ThemeChip theme={row.theme} />}
          {row.watch_hit && (
            <Badge tone="info" title={`Matched something on the watch list${row.watch_hit.theme ? ` of ${row.watch_hit.theme.title}` : ""}, ${outOf100(row.watch_hit.similarity)}% alike`}>
              watch list hit
            </Badge>
          )}
          {researched && <span className={row.swarm.state === "opened" ? "text-text" : undefined}>{/* The badge beside it already says "watch list hit". */ swarmWords({ ...row.swarm, watch_boosted: row.swarm.watch_boosted && !row.watch_hit })}</span>}
          {(row.outlets > 1 || row.source_count > 1) && <span>{carriedBy(row.outlets, row.source_count)}</span>}
        </div>
      </div>
      <When row={row} now={now} className="hidden pt-px sm:inline" />
    </li>
  );
}

function When({ row, now, className }: { row: EventRow; now: number; className?: string }) {
  return (
    <time
      dateTime={row.discovered_at}
      title={`found ${formatStamp(row.discovered_at)}${row.occurred_at ? `, happened ${formatStamp(row.occurred_at)}` : ""}`}
      className={cx("text-data whitespace-nowrap text-muted", className)}
    >
      {formatRelative(row.discovered_at, now)}
    </time>
  );
}
