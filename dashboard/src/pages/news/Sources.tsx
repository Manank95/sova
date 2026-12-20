import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { sourcesQuery } from "../../api/intel";
import type { SourceRow } from "../../api/types";
import { formatPct, formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { DataTable, EmptyState, ErrorState, Panel, SkeletonRows, StatusDot, type Column } from "../../ui";
import { DelayNote, Notes } from "../intel/IntelFrame";

const later = (a: string | null, b: string | null) => a !== null && (b === null || new Date(a).getTime() > new Date(b).getTime());

/** What a source is doing now, from its newest record: off, skipped, failing, fetching, never run. */
export function sourceState(row: SourceRow): { word: string; tone: "gain" | "fault" | "neutral" | "info"; detail: string } {
  if (!row.active) return { word: "switched off", tone: "neutral", detail: "not polled" };
  if (later(row.last_skip_at, row.last_fetch_at) && !later(row.last_error_at, row.last_skip_at)) return { word: "skipped", tone: "info", detail: row.last_skip ?? "the last poll was skipped" };
  if (later(row.last_error_at, row.last_fetch_at)) return { word: "failing", tone: "fault", detail: row.last_error ?? "the last poll failed" };
  if (row.last_fetch_at) return { word: "fetching", tone: "gain", detail: row.last_stats?.fetched === 0 ? "the last poll returned nothing new" : "the last poll succeeded" };
  return { word: "never fetched", tone: "neutral", detail: "no poll has run for this source" };
}

function When({ at }: { at: string | null }) {
  const now = useNow();
  if (!at) return <span className="text-muted">never</span>;
  return (
    <time dateTime={at} title={formatStamp(at)} className="whitespace-nowrap">
      {formatRelative(at, now)}
    </time>
  );
}

function State({ row }: { row: SourceRow }) {
  const state = sourceState(row);
  return (
    <span className="flex max-w-[26rem] min-w-40 flex-col">
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
        <StatusDot tone={state.tone} shape={state.tone === "fault" ? "alert" : state.tone === "gain" ? "on" : "idle"} label={state.word} />
        {state.word}
      </span>
      {/* Our own log line with a vendor's message in it: text only. */}
      <span className="line-clamp-2 break-words text-muted" title={state.detail}>{state.detail}</span>
    </span>
  );
}

function columns(high: number): Column<SourceRow>[] {
  return [
    {
      id: "name",
      header: "Source",
      primary: true,
      cell: (row) => (
        <span className="flex flex-col">
          <span className="font-ui font-semibold break-all">{row.name}</span>
          <span className="text-muted">{[row.kind, ...(row.tags ?? [])].join(", ")}</span>
        </span>
      ),
      sortValue: (row) => row.name,
    },
    { id: "state", header: "Now", primary: true, cell: (row) => <State row={row} />, sortValue: (row) => sourceState(row).word },
    { id: "reliability", header: "Reliability", align: "right", cell: (row) => row.reliability.toFixed(2), sortValue: (row) => row.reliability },
    { id: "fetch", header: "Last fetch", cell: (row) => <When at={row.last_fetch_at} />, sortValue: (row) => row.last_fetch_at ?? undefined },
    { id: "skip", header: "Last skip", cell: (row) => <When at={row.last_skip_at} />, sortValue: (row) => row.last_skip_at ?? undefined },
    { id: "error", header: "Last error", cell: (row) => <When at={row.last_error_at} />, sortValue: (row) => row.last_error_at ?? undefined },
    { id: "day", header: "Events, 24 h", align: "right", primary: true, cell: (row) => row.events_24h, sortValue: (row) => row.events_24h },
    { id: "week", header: "Events, 7 d", align: "right", cell: (row) => row.events_7d, sortValue: (row) => row.events_7d },
    {
      id: "high",
      header: `Triaged at ${high.toFixed(1)} or above, 30 d`,
      align: "right",
      cell: (row) =>
        row.high_share_30d === null ? (
          <span className="text-muted">none triaged</span>
        ) : (
          <span className="whitespace-nowrap">
            {formatPct(row.high_share_30d * 100, 0)}
            <span className="text-muted"> of {row.triaged_30d}</span>
          </span>
        ),
      sortValue: (row) => row.high_share_30d ?? undefined,
    },
  ];
}

/** Every feed: whether it is being polled, what its last skip or error said, and how much of
 * what it brings is worth a research swarm. */
export function Sources() {
  const { data, error, isPending, refetch } = useQuery(sourcesQuery);
  return (
    <div className="flex flex-col gap-gap">
      <Panel title="Sources" meta={data ? `${data.items.length} feeds, ${data.items.filter((row) => row.active).length} active` : undefined} flush>
        {isPending && (
          <div className="p-pad">
            <SkeletonRows rows={8} label="Loading sources" />
          </div>
        )}
        {error && (
          <div className="p-pad">
            <ErrorState compact explanation={explainError(error, "Sources")} onRetry={() => void refetch()} />
          </div>
        )}
        {data && (
          <DataTable
            label="Sources"
            columns={columns(data.high_importance)}
            rows={data.items}
            rowKey={(row) => row.name}
            empty={
              <div className="p-pad">
                <EmptyState compact title="No source is registered">
                  Seed the feeds with make seed; each appears here after its first poll.
                </EmptyState>
              </div>
            }
          />
        )}
      </Panel>
      {data && (
        <div className="flex flex-col gap-1">
          <DelayNote until={data.delayed_until} />
          <Notes notes={data.notes} />
        </div>
      )}
    </div>
  );
}
