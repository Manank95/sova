import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useId, useState } from "react";
import { explainError } from "../../api/errors";
import { themeWatchQuery } from "../../api/intel";
import type { ThemeDetail, WatchItemOut } from "../../api/types";
import { formatDate, formatShortStamp } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { Badge, EmptyState, ErrorState, SkeletonRows, Untrusted } from "../../ui";
import { DelayNote } from "../intel/IntelFrame";
import { InjectionFlag } from "../news/marks";
import { groupWatch, WATCH_GROUPS, watchWords } from "../themes/words";

/** Matched headlines shown per item. */
const HITS_SHOWN = 3;
/** Items shown per group before "Show all". */
const PER_GROUP = 4;

/** The analyst writes the date as "2027-01-06"; anything else it wrote is shown as written. */
const byWhen = (text: string) => (/^\d{4}-\d{2}-\d{2}$/.test(text) ? formatDate(`${text}T12:00:00Z`) : text);

/** A text button that is at least 32 px tall on a phone. */
const TAP = "inline-flex min-h-8 items-center sm:min-h-0";

function Hit({ hit }: { hit: NonNullable<WatchItemOut["hits"]>[number] }) {
  const chain = useChainParam();
  const flagId = useId();
  const flagged = hit.event.needs_human_review;
  return (
    <li className="flex flex-col items-start gap-0.5">
      {/* A fetched headline: text only. It opens the event in the drawer. */}
      <button type="button" aria-describedby={flagged ? flagId : undefined} onClick={() => chain.open("event", hit.event.id)} className={`${TAP} text-left text-ui [overflow-wrap:anywhere] hover:underline hover:underline-offset-4`}>
        <Untrusted>{hit.event.title}</Untrusted>
      </button>
      <span className="font-data text-data text-muted">
        matched {formatShortStamp(hit.matched_at)}, {Math.round(hit.similarity * 100)}% alike
      </span>
      {flagged && <InjectionFlag id={flagId} />}
    </li>
  );
}

/** The analysis that wrote this item was shown owner notes (M4). The ids reach an admin only,
 * who is pointed at the notes; anyone else sees that it was steered. */
function Steered({ item }: { item: WatchItemOut }) {
  const ids = item.memory_ids ?? [];
  const which = ids.length > 0 ? ` (${ids.map((id) => id.slice(0, 8)).join(", ")})` : "";
  return (
    <p data-steered className="m-0 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-data text-muted">
      <Badge title={`Written with owner notes in the prompt${which}`}>with notes</Badge>
      {ids.length > 0 && (
        <span>
          {ids.length === 1 ? "note" : "notes"} <span className="font-data">{ids.map((id) => id.slice(0, 8)).join(", ")}</span>, listed under{" "}
          <Link to="/review" search={{ tab: "notes" }} className="underline underline-offset-2 hover:text-text">
            Review, Owner notes
          </Link>
        </span>
      )}
    </p>
  );
}

function Item({ item }: { item: WatchItemOut }) {
  const hits = (item.hits ?? []).slice(0, HITS_SHOWN);
  return (
    <li className="flex flex-col gap-1 py-item first:pt-0 last:pb-0">
      {/* Model-written: text only. */}
      <p className="m-0 text-ui break-words">{item.what}</p>
      <p className="m-0 font-data text-data text-muted">
        {formatDate(item.issued_at)} to {formatDate(item.expires_at)}
        {item.by_when && `, expected by ${byWhen(item.by_when)}`}
      </p>
      {item.steered && <Steered item={item} />}
      {item.status === "retired" && <p className="m-0 font-data text-data text-muted">{item.counts_as === "open" ? "Retired by a later analysis, still scoreable until its window ends." : "Retired by a later analysis."}</p>}
      {hits.length > 0 && (
        <ul aria-label="Matched headlines" className="m-0 flex list-none flex-col gap-2 border-l border-line p-0 pl-3">
          {hits.map((hit) => (
            <Hit key={hit.event.id} hit={hit} />
          ))}
        </ul>
      )}
    </li>
  );
}

function Group({ title, note, items }: { title: string; note: string; items: WatchItemOut[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, PER_GROUP);
  return (
    <section aria-label={`${title} watch items`} className="flex min-w-0 flex-col gap-1.5">
      <h3 className="m-0 border-b border-line pb-2 text-ui font-semibold">
        {title} <span className="font-data">{items.length}</span>
        <span className="block text-data font-normal text-muted">{note}</span>
      </h3>
      {items.length === 0 ? (
        <p className="m-0 text-data text-muted">None.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
          {shown.map((item) => (
            <Item key={item.id} item={item} />
          ))}
        </ul>
      )}
      {items.length > PER_GROUP && (
        <button type="button" aria-expanded={all} onClick={() => setAll((open) => !open)} className={`${TAP} self-start text-data text-accent underline underline-offset-2`}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </button>
      )}
    </section>
  );
}

/** What the analysis said to watch for, in the three groups the hit rate counts: hit, open,
 * missed. The group sizes are the numbers of the headline. */
function Matched({ id }: { id: string }) {
  const { data, error, isPending, refetch } = useQuery(themeWatchQuery(id));
  if (isPending) return <SkeletonRows rows={4} label="Loading the watch list" />;
  if (error) return <ErrorState compact explanation={explainError(error, "The watch list")} onRetry={() => void refetch()} />;
  if (data.items.length === 0) {
    return (
      <EmptyState compact title="No watch item has been issued for this theme">
        The analyst lists what to watch for when it next reads the theme.
      </EmptyState>
    );
  }
  const groups = groupWatch(data.items);
  const words = watchWords(data.rate);
  return (
    <div className="flex flex-col gap-gap">
      <DelayNote until={data.delayed_until} />
      {words && (
        <p className="m-0 text-ui">
          <span className="font-semibold">{words.headline}</span>
          <span className="text-muted">, {words.open}. An open item counts once its time is up.</span>
        </p>
      )}
      {data.steered > 0 && (
        <p data-steered-count className="m-0 text-ui">
          {data.steered} of these watch items {data.steered === 1 ? "was" : "were"} written with owner notes in the prompt: the rate is the notes&apos; judgement as much as the analyst&apos;s.
        </p>
      )}
      <div className="grid gap-x-8 gap-y-6 @min-[56rem]:grid-cols-3">
        {WATCH_GROUPS.map((entry) => (
          <Group key={entry.group} title={entry.title} note={entry.note} items={groups[entry.group]} />
        ))}
      </div>
    </div>
  );
}

/** The watch list. Matched headlines are news; without that section the latest analysis'
 * own list is shown, with no match status. */
export function WatchList({ theme, withNews }: { theme: ThemeDetail; withNews: boolean }) {
  if (withNews) return <Matched id={theme.id} />;
  const next = theme.watch_next ?? [];
  if (next.length === 0) return <p className="m-0 text-ui text-muted">The latest analysis lists nothing to watch for.</p>;
  return (
    <div className="flex flex-col gap-2">
      <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
        {next.map((item, index) => (
          <li key={`${index}:${item.what}`} className="py-1.5 first:pt-0 last:pb-0">
            <p className="m-0 text-ui break-words">{item.what}</p>
            {item.by_when && <p className="m-0 font-data text-data text-muted">expected by {byWhen(item.by_when)}</p>}
          </li>
        ))}
      </ul>
      <p className="m-0 text-data text-muted">Which items were hit or missed, and the headlines that matched, need the news section.</p>
    </div>
  );
}
