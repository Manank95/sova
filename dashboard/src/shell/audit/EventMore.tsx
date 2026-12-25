import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { eventQuery } from "../../api/intel";
import { formatStamp, humanize } from "../../lib/format";
import { ImportanceBar, InjectionFlag, SymbolChip, ThemeChip } from "../../pages/news/marks";
import { carriedBy, outOf100, swarmWords } from "../../pages/news/words";
import { ErrorState, SkeletonRows } from "../../ui";
import { OpenInGraph } from "../../pages/shared/OpenInGraph";
import { QueueResearch } from "../research/QueueResearch";

const LABEL = "m-0 text-data text-muted";
const TEXT = "m-0 text-ui break-words";

const sentence = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/**
 * One event in full, from `/events/{id}`: what triage made of it, what the research queue did
 * with it, who and what it names. Its documents and claims are the chain's own steps. The
 * summary and the reason are a model's digest of fetched text: shown as text.
 */
export function EventMore({ id }: { id: string }) {
  const { data, error, isPending, refetch } = useQuery(eventQuery(id));
  if (isPending) return <SkeletonRows rows={3} label="Loading the event" />;
  if (error) return <ErrorState compact explanation={explainError(error, "The event's detail")} onRetry={() => void refetch()} />;
  const themes = data.themes ?? (data.theme ? [data.theme] : []);
  const entities = data.entities ?? [];
  return (
    <div data-detail="event" className="mt-2 flex flex-col gap-3 border-t border-line pt-3">
      {data.needs_human_review && (
        <p className="m-0 flex flex-col items-start gap-1 text-data text-muted">
          <InjectionFlag />
          This text may be addressed to a model rather than to a reader. It is shown as text and was not acted on as an instruction.
        </p>
      )}
      {data.summary && <p className={TEXT}>{data.summary}</p>}
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1 font-data text-data">
        <span className="inline-flex items-center gap-2">
          <span aria-hidden="true">Importance</span>
          <ImportanceBar value={data.importance} />
        </span>
        {typeof data.market_relevance === "number" && <span>market relevance {outOf100(data.market_relevance)} out of 100</span>}
        {data.horizon && <span>matters over: {humanize(data.horizon)}</span>}
        {data.country && <span>country {data.country}</span>}
      </p>
      {data.why && (
        <div>
          <p className={LABEL}>Why it was scored this way</p>
          <p className={TEXT}>{data.why}</p>
        </div>
      )}
      <p className="m-0 font-data text-data text-muted">
        Found {formatStamp(data.discovered_at)}, {data.triaged ? `scored ${data.triaged_at ? formatStamp(data.triaged_at) : ""}`.trim() : "not scored yet"}. {sentence(swarmWords(data.swarm))}.
        {data.watch_hit && ` It matches something ${data.watch_hit.theme ? `theme ${data.watch_hit.theme.ref}` : "a theme"} is watching for (${outOf100(data.watch_hit.similarity)}% alike).`}
        {(data.duplicates ?? 0) > 0 && ` ${data.duplicates} near-identical events are counted as this one.`}
      </p>
      {(data.symbols.length > 0 || themes.length > 0) && (
        <p className="m-0 flex flex-wrap items-center gap-1.5">
          {data.symbols.map((symbol) => (
            <SymbolChip key={symbol} symbol={symbol} />
          ))}
          {themes.map((theme) => (
            <ThemeChip key={theme.id} theme={theme} />
          ))}
        </p>
      )}
      {entities.length > 0 && (
        <div>
          <p className={LABEL}>Who and what it names</p>
          <p className="m-0 flex flex-wrap gap-x-3 gap-y-0.5 text-ui break-words">
            {entities.map((entity) => (
              <span key={`${entity.id}-${entity.role}`} className="inline-flex flex-wrap items-baseline gap-1">
                {entity.name} <span className="text-data text-muted">({humanize(entity.kind)}, {humanize(entity.role)})</span>
                <OpenInGraph type="entity" id={entity.id} compact />
              </span>
            ))}
          </p>
        </div>
      )}
      <p className={LABEL}>
        Carried by {carriedBy(data.outlets, data.source_count)}
        {data.sources.length > 0 && `: ${data.sources.join(", ")}`}.
      </p>
      {(data.notes ?? []).map((note) => (
        <p key={note} className={LABEL}>
          {note}
        </p>
      ))}
      <OpenInGraph type="event" id={id} className="self-start" />
      <QueueResearch eventId={id} />
    </div>
  );
}
