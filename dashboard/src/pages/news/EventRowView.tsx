import { useId } from "react";
import type { EventRow } from "../../api/types";
import { formatShortStamp, formatStamp, humanize } from "../../lib/format";
import { Badge, cx, Untrusted } from "../../ui";
import { OpenInGraph } from "../shared/OpenInGraph";
import { ImportanceBar, InjectionFlag, SymbolChip, ThemeChip } from "./marks";
import { carriedBy, swarmWords } from "./words";

const SYMBOLS_SHOWN = 4;

interface EventRowViewProps {
  row: EventRow;
  onOpen: (id: string) => void;
}

/**
 * One event of the stream. The title is a fetched headline and the summary a model's digest of
 * fetched text: both are rendered as text. An event triage flagged as a possible injected
 * instruction is framed in the signal colour, says so, and shows its title only: its summary
 * stays behind a deliberate click on the row.
 */
export function EventRowView({ row, onOpen }: EventRowViewProps) {
  const flagged = row.needs_human_review;
  const flagId = useId();
  const more = row.symbols.length - SYMBOLS_SHOWN;
  return (
    <li
      data-event={row.id}
      data-flagged={flagged || undefined}
      onClick={() => onOpen(row.id)}
      className={cx(
        "grid cursor-pointer grid-cols-[minmax(0,1fr)] items-start gap-x-3 gap-y-1 border-b border-line px-pad py-1.5 last:border-b-0 hover:bg-raised sm:grid-cols-[6.5rem_4.5rem_minmax(0,1fr)]",
        flagged && "border-l-4 border-l-signal bg-bg",
      )}
    >
      <div className="flex items-center gap-3 pt-0.5 sm:contents">
        <time dateTime={row.discovered_at} title={`found ${formatStamp(row.discovered_at)}${row.occurred_at ? `, happened ${formatStamp(row.occurred_at)}` : ""}`} className="font-data text-data whitespace-nowrap text-muted">
          {formatShortStamp(row.discovered_at)}
        </time>
        <ImportanceBar value={row.importance} />
      </div>
      <div className="flex min-w-0 flex-col gap-1">
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpen(row.id);
          }}
          aria-describedby={flagged ? flagId : undefined}
          className="inline-flex min-h-8 items-center self-start text-left text-ui font-semibold [overflow-wrap:anywhere] hover:underline sm:min-h-0"
        >
          <Untrusted>{row.title}</Untrusted>
        </button>
        {flagged && <InjectionFlag id={flagId} className="self-start" />}
        {!flagged && row.summary && <p className="m-0 line-clamp-1 text-data break-words text-muted">{row.summary}</p>}
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-data text-data text-muted">
          {row.symbols.slice(0, SYMBOLS_SHOWN).map((symbol) => (
            <SymbolChip key={symbol} symbol={symbol} />
          ))}
          {more > 0 && <span>and {more} more</span>}
          {row.theme && <ThemeChip theme={row.theme} />}
          {row.watch_hit && <Badge tone="info" title={`Matched a watch item${row.watch_hit.theme ? ` of ${row.watch_hit.theme.title}` : ""}, similarity ${row.watch_hit.similarity.toFixed(2)}`}>watch hit</Badge>}
          {typeof row.market_relevance === "number" && <span>market relevance {row.market_relevance.toFixed(2)}</span>}
          <span>{swarmWords(row.swarm)}</span>
          <span>{carriedBy(row.outlets, row.source_count)}</span>
          <span>{humanize(row.event_type)}</span>
          {row.country && <span>{row.country}</span>}
          {(row.duplicates ?? 0) > 0 && <span>{row.duplicates} near-identical folded in</span>}
          <OpenInGraph type="event" id={row.id} compact />
        </div>
      </div>
    </li>
  );
}
