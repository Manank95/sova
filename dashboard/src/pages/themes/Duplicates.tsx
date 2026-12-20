import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { themeDuplicatesQuery } from "../../api/intel";
import type { DuplicateSide, ThemeDuplicate } from "../../api/types";
import { formatDate, humanize } from "../../lib/format";
import { Button, EmptyState, ErrorState, Panel, SkeletonRows, Untrusted } from "../../ui";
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
      <Link to="/themes/$id" params={{ id: side.theme.id }} search={{}} className="text-ui font-semibold break-words underline decoration-line underline-offset-2 hover:decoration-text">
        <Untrusted>{side.theme.title}</Untrusted>
      </Link>
      <span className="font-data text-data text-muted">
        {side.theme.ref}, {side.stage ? humanize(side.stage) : "not analysed"}, {side.events} events, {side.open_calls} open calls, {formatDate(side.first_seen_at)} to {formatDate(side.last_event_at)}
      </span>
    </div>
  );
}

/**
 * Admin only: pairs of active themes whose event centroids sit close together, closest first,
 * with a Merge action. Not rendered at all for anyone else, or while previewing another user.
 */
export function Duplicates() {
  const { data, error, isPending, refetch } = useQuery(themeDuplicatesQuery);
  // The pair exactly as it was listed when Merge was pressed: the dialog's snapshot.
  const [merging, setMerging] = useState<ThemeDuplicate | null>(null);
  const pairs = data?.pairs ?? [];
  return (
    <Panel title="Possible duplicates" meta={data ? `${pairs.length} pairs at or above ${data.min_similarity.toFixed(2)} similarity` : undefined}>
      {isPending && <SkeletonRows rows={3} label="Loading possible duplicates" />}
      {error && <ErrorState compact explanation={explainError(error, "Possible duplicates")} onRetry={() => void refetch()} />}
      {data && pairs.length === 0 && (
        <EmptyState compact title="No two themes look alike">
          A pair is listed here when the events of two themes are close in meaning.
        </EmptyState>
      )}
      {pairs.length > 0 && (
        <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
          {pairs.map((pair) => (
            <li key={pairKey(pair)} className="grid gap-x-4 gap-y-1.5 py-2 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-center">
              <Side side={pair.a} />
              <Side side={pair.b} />
              <div className="flex items-center gap-3">
                <span className="font-data text-data whitespace-nowrap text-muted">similarity {pair.similarity.toFixed(2)}</span>
                {(pair.merge_keep_a.allowed || pair.merge_keep_b.allowed) && <Button onClick={() => setMerging(pair)}>Merge</Button>}
              </div>
              {!pair.merge_keep_a.allowed && !pair.merge_keep_b.allowed && <p className="m-0 text-data sm:col-span-3">Cannot be merged in either direction. {blocked(pair)}</p>}
            </li>
          ))}
        </ul>
      )}
      {merging && <MergeDialog key={pairKey(merging)} pair={merging} live={pairs.find((pair) => pairKey(pair) === pairKey(merging)) ?? null} onClose={() => setMerging(null)} />}
    </Panel>
  );
}
