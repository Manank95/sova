import { Link, useNavigate } from "@tanstack/react-router";
import type { ReactNode } from "react";
import type { ThemeRow } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { DataTable, Untrusted, type Column } from "../../ui";
import { Stage, Watch } from "./cells";
import { ThemeExposure } from "./ThemeExposure";
import { attentionLabel, attentionWords } from "./words";

function LastEvent({ at }: { at: string }) {
  const now = useNow();
  return (
    <time dateTime={at} title={formatStamp(at)} className="whitespace-nowrap">
      {formatRelative(at, now)}
    </time>
  );
}

// Titles and summaries are model-written and quote headlines: text only.
function Attention({ row }: { row: ThemeRow }) {
  const now = useNow();
  const reading = row.attention;
  // An old reading says how old in the cell itself, not only in the tooltip.
  const stale = reading.status === "ok" && !reading.fresh && reading.fetched_at;
  return (
    <span title={attentionWords(reading)} className="flex max-w-56 min-w-32 flex-col">
      <span>{attentionLabel(reading)}</span>
      {stale && <span className="text-muted">read {formatRelative(reading.fetched_at!, now)}</span>}
    </span>
  );
}

const columns = (delayed: boolean): Column<ThemeRow>[] => [
  {
    id: "title",
    header: "Theme",
    primary: true,
    width: "min-w-64",
    cell: (row) => (
      <span className="flex min-w-0 flex-col py-0.5 font-ui">
        <Link to="/themes/$id" params={{ id: row.id }} search={{}} onClick={(event) => event.stopPropagation()} className="font-semibold [overflow-wrap:anywhere] underline decoration-line underline-offset-2 hover:decoration-text">
          <Untrusted>{row.title}</Untrusted>
        </Link>
        {row.merged_into && <span className="text-data text-muted">merged into {row.merged_into.ref}</span>}
      </span>
    ),
    sortValue: (row) => row.title,
  },
  { id: "stage", header: "Stage", primary: true, cell: (row) => <Stage row={row} />, sortValue: (row) => row.stage ?? undefined },
  {
    id: "events",
    header: "Events, last 72 h",
    align: "right",
    primary: true,
    cell: (row) => (
      <span className="whitespace-nowrap">
        {row.events}
        <span className="text-muted">, {row.events_72h} recent</span>
      </span>
    ),
    sortValue: (row) => row.events_72h,
  },
  { id: "last", header: "Last event", cell: (row) => <LastEvent at={row.last_event_at} />, sortValue: (row) => row.last_event_at },
  { id: "watch", header: "Watch items, resolved", cell: (row) => <Watch row={row} delayed={delayed} />, sortValue: (row) => row.watch?.rate_resolved ?? undefined },
  {
    id: "attention",
    header: "GDELT attention",
    cell: (row) => <Attention row={row} />,
    sortValue: (row) => row.attention.coverage_ratio ?? undefined,
  },
  {
    id: "exposure",
    header: "Call-linked exposure",
    cell: (row) => (row.exposure ? <ThemeExposure bar={row.exposure} /> : <span className="text-muted">none</span>),
    sortValue: (row) => row.exposure?.pct_of_capital ?? undefined,
  },
  { id: "calls", header: "Open calls", align: "right", cell: (row) => row.open_calls ?? <span className="text-muted">hidden</span>, sortValue: (row) => row.open_calls ?? undefined },
];

/** The themes list. A row, or its title, opens the theme page. */
export function ThemeTable({ rows, sections, delayed, empty }: { rows: readonly ThemeRow[]; sections: readonly string[]; delayed: boolean; empty: ReactNode }) {
  const navigate = useNavigate();
  // A column whose section the viewer lacks would be all "none": leave it out.
  const shown = columns(delayed).filter((column) => (column.id !== "exposure" || sections.includes("portfolio")) && (column.id !== "calls" || sections.includes("calls")));
  return (
    <DataTable
      label="Themes"
      columns={shown}
      rows={rows}
      rowKey={(row) => row.id}
      onRowClick={(row) => void navigate({ to: "/themes/$id", params: { id: row.id }, search: {} })}
      rowActionLabel="Open the theme"
      empty={<div className="p-pad">{empty}</div>}
    />
  );
}
