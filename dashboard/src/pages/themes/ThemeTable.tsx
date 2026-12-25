import { Link, useNavigate } from "@tanstack/react-router";
import type { ReactNode } from "react";
import type { ThemeRow } from "../../api/types";
import { formatRelative, formatStamp } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { cx, DataTable, GLOSSARY, Untrusted, type Column } from "../../ui";
import { Stage, STAGE_NOTE, Watch } from "./cells";
import { EXPOSURE_NOTE, ThemeExposure } from "./ThemeExposure";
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
  const known = typeof reading.coverage_ratio === "number" && reading.status === "ok";
  return (
    <span title={attentionWords(reading)} className={cx("flex max-w-48 min-w-28 flex-col", !known && "text-muted")}>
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
    width: "w-1/3 min-w-64",
    cell: (row) => (
      <span className="flex min-w-0 flex-col">
        <Link to="/themes/$id" params={{ id: row.id }} search={{}} onClick={(event) => event.stopPropagation()} title={row.title} className="line-clamp-2 text-ui font-semibold [overflow-wrap:anywhere] hover:underline hover:underline-offset-4">
          <Untrusted>{row.title}</Untrusted>
        </Link>
        {row.merged_into && <span className="text-data text-muted">merged into {row.merged_into.ref}</span>}
      </span>
    ),
    sortValue: (row) => row.title,
  },
  { id: "stage", header: "Stage", help: STAGE_NOTE, primary: true, cell: (row) => <Stage row={row} />, sortValue: (row) => row.stage ?? undefined },
  {
    id: "events",
    header: "News in 3 days",
    help: "News items filed under the theme in the last 72 hours, then all of them and when the newest one came in.",
    primary: true,
    cell: (row) => (
      <span className="flex flex-col whitespace-nowrap">
        <span>{row.events_72h}</span>
        <span className="text-muted">
          of {row.events}, last <LastEvent at={row.last_event_at} />
        </span>
      </span>
    ),
    sortValue: (row) => row.events_72h,
  },
  {
    id: "attention",
    header: "Press coverage",
    help: "How much the world's press writes about the theme against its own weekly average, from GDELT, a public news index. It is read in turn, so some themes have no reading yet.",
    cell: (row) => <Attention row={row} />,
    sortValue: (row) => row.attention.coverage_ratio ?? undefined,
  },
  { id: "watch", header: "Watch list hits", help: GLOSSARY.watchHitRate.text, cell: (row) => <Watch row={row} delayed={delayed} />, sortValue: (row) => row.watch?.rate_resolved ?? undefined },
  {
    id: "exposure",
    header: "Money on it",
    help: EXPOSURE_NOTE,
    cell: (row) => (row.exposure && (row.exposure.over || (row.exposure.pct_of_capital ?? row.exposure.pct ?? 0) > 0) ? <ThemeExposure bar={row.exposure} /> : <span className="text-muted">none</span>),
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
