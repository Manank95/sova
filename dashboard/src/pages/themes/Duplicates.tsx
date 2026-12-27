import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { themeDuplicatesQuery } from "../../api/intel";
import type { DuplicateSide, ThemeDuplicate } from "../../api/types";
import { formatDate, humanize } from "../../lib/format";
import { Button, Disclosure, EmptyState, ErrorState, SkeletonRows, Untrusted } from "../../ui";
import { checkOf, MergeDialog, refusal } from "./MergeDialog";

const pairKey = (pair: ThemeDuplicate) => `${pair.a.theme.id}:${pair.b.theme.id}`;

/** Why neither direction is allowed, once when both give the same reason. */
function blocked(pair: ThemeDuplicate): string {
  const reason = (side: "a" | "b") => refusal(checkOf(pair, side));
  if (reason("a") === reason("b")) return `${reason("a")}.`;
  return `Keeping ${pair.a.theme.ref}: ${reason("a")}. Keeping ${pair.b.theme.ref}: ${reason("b")}.`;
}

function Side({ side }: { side: DuplicateSide }) {
  return (
    <div className="flex min-w-0 flex-col">
      <Link to="/themes/$id" params={{ id: side.theme.id }} search={{}} className="text-ui font-semibold break-words hover:underline hover:underline-offset-4">
        <Untrusted>{side.theme.title}</Untrusted>
      </Link>
      <span className="font-data text-data text-muted">
        {side.stage ? humanize(side.stage) : "not analysed"}, {side.events} events, {side.open_calls} open calls, {formatDate(side.first_seen_at)} to {formatDate(side.last_event_at)} <span className="whitespace-nowrap">({side.theme.ref})</span>
      </span>
    </div>
  );
}

/**
 * Admin only: pairs of active themes whose event centroids sit close together, closest first,
 * with a Merge action. Closed until asked for, with the number of pairs on the line; a failed
 * read opens it. Not rendered at all for anyone else, or while previewing another user.
 */
export function Duplicates() {
  const { data, error, isPending, refetch } = useQuery(themeDuplicatesQuery);
  // The pair exactly as it was listed when Merge was pressed: the dialog's snapshot.
  const [merging, setMerging] = useState<ThemeDuplicate | null>(null);
  const [open, setOpen] = useState(false);
  const pairs = data?.pairs ?? [];
  const count = !data ? "" : pairs.length === 0 ? "none" : `${pairs.length} ${pairs.length === 1 ? "pair looks" : "pairs look"} like the same story`;
  return (
    <section aria-label="Possible duplicates">
      <Disclosure
        boxed
        open={open || Boolean(error)}
        onOpenChange={setOpen}
        summary={
          <>
            <span className="text-ui font-semibold text-text">Possible duplicates</span>
            <span className="ml-2.5">{count}</span>
          </>
        }
      >
        {isPending && <SkeletonRows rows={3} label="Loading possible duplicates" />}
        {error && <ErrorState compact explanation={explainError(error, "Possible duplicates")} onRetry={() => void refetch()} />}
        {data && pairs.length === 0 && (
          <EmptyState compact title="No two themes look alike">
            A pair is listed here when the events of two themes are close in meaning.
          </EmptyState>
        )}
        {pairs.length > 0 && (
          <>
            <p className="m-0 mb-3 text-data text-muted">Pairs whose events are at least {Math.round(data!.min_similarity * 100)}% alike in meaning, closest first.</p>
            <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
              {pairs.map((pair) => (
                <li key={pairKey(pair)} className="grid gap-x-6 gap-y-2 py-item first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-center">
                  <Side side={pair.a} />
                  <Side side={pair.b} />
                  <div className="flex items-center justify-between gap-3">
                    <span className="font-data text-data whitespace-nowrap text-muted">{Math.round(pair.similarity * 100)}% alike</span>
                    {(pair.merge_keep_a.allowed || pair.merge_keep_b.allowed) && <Button onClick={() => setMerging(pair)}>Merge</Button>}
                  </div>
                  {!pair.merge_keep_a.allowed && !pair.merge_keep_b.allowed && <p className="m-0 text-data sm:col-span-3">Cannot be merged in either direction. {blocked(pair)}</p>}
                </li>
              ))}
            </ul>
          </>
        )}
      </Disclosure>
      {merging && <MergeDialog key={pairKey(merging)} pair={merging} live={pairs.find((pair) => pairKey(pair) === pairKey(merging)) ?? null} onClose={() => setMerging(null)} />}
    </section>
  );
}
