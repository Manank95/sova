import { useQuery } from "@tanstack/react-query";
import { Fragment } from "react";
import { explainError } from "../../api/errors";
import { sourcesQuery } from "../../api/intel";
import type { SourceRow } from "../../api/types";
import { formatPct, formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { DataTable, EmptyState, ErrorState, Panel, SkeletonRows, StatusDot, type Column } from "../../ui";
import { DelayNote, Notes } from "../intel/IntelFrame";
import { outOf100 } from "./words";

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
    <span className="flex max-w-[24rem] min-w-40 flex-col">
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
        <StatusDot tone={state.tone} shape={state.tone === "fault" ? "alert" : state.tone === "gain" ? "on" : "idle"} label={state.word} />
        {state.word}
      </span>
      {/* Our own log line with a vendor's message in it: text only. */}
      <span className="line-clamp-1 break-all text-muted" title={state.detail}>{state.detail}</span>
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
          <span className="font-semibold break-all">{row.name}</span>
          <span className="text-muted">{[row.kind, ...(row.tags ?? [])].join(", ")}</span>
        </span>
      ),
      sortValue: (row) => row.name,
    },
    { id: "state", header: "Now", primary: true, cell: (row) => <State row={row} />, sortValue: (row) => sourceState(row).word },
    { id: "fetch", header: "Last fetched", cell: (row) => <When at={row.last_fetch_at} />, sortValue: (row) => row.last_fetch_at ?? undefined },
    {
      id: "week",
      header: "News in 7 days",
      align: "right",
      primary: true,
      cell: (row) => (
        <span className="flex flex-col items-end">
          <span>{row.events_7d}</span>
          <span className="text-muted">{row.events_24h} in 24 hours</span>
        </span>
      ),
      sortValue: (row) => row.events_7d,
    },
    {
      id: "high",
      header: "Important",
      help: `The share of its scored news of the last 30 days that reached ${outOf100(high)} of 100. A feed that never does is a candidate to drop.`,
      align: "right",
      cell: (row) =>
        row.high_share_30d === null ? (
          <span className="text-muted">none scored</span>
        ) : (
          <span className="flex flex-col items-end whitespace-nowrap">
            <span>{formatPct(row.high_share_30d * 100, 0)}</span>
            <span className="text-muted">of {row.triaged_30d}</span>
          </span>
        ),
      sortValue: (row) => row.high_share_30d ?? undefined,
    },
    { id: "reliability", header: "Trust", help: "How far the source is trusted, from 0 to 100.", align: "right", cell: (row) => outOf100(row.reliability), sortValue: (row) => row.reliability },
  ];
}

/** What the row has no room for: the last skip and the last error in full. */
function Record({ row }: { row: SourceRow }) {
  const facts: { label: string; at: string | null; text: string | null }[] = [
    { label: "Last skipped", at: row.last_skip_at, text: row.last_skip },
    { label: "Last error", at: row.last_error_at, text: row.last_error },
  ];
  return (
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2 text-data">
      {facts.map((fact) => (
        <Fragment key={fact.label}>
          <dt className="text-muted">{fact.label}</dt>
          <dd className="m-0 break-words">
            <When at={fact.at} />
            {fact.text && <span className="block max-w-measure text-muted">{fact.text}</span>}
          </dd>
        </Fragment>
      ))}
    </dl>
  );
}

/** Every feed: whether it is being polled, what its last skip or error said, and how much of
 * what it brings is important. */
export function Sources() {
  const { data, error, isPending, refetch } = useQuery(sourcesQuery);
  return (
    <div className="flex flex-col gap-gap">
      <Panel title="Sources" meta={data ? `${data.items.length} feeds, ${data.items.filter((row) => row.active).length} switched on` : undefined} flush>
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
            expand={(row) => <Record row={row} />}
            expandLabel="last skip and last error"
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
