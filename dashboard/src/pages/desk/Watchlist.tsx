import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useMemo } from "react";
import { explainError } from "../../api/errors";
import { watchlistQuery } from "../../api/queries";
import type { WatchRow } from "../../api/types";
import { formatPct, formatPrice } from "../../lib/format";
import { DataTable, ErrorState, Panel, Pct, SkeletonRows, Sparkline, type Column } from "../../ui";

const dayText = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const none = <span className="text-muted">no strategy</span>;

const COLUMNS: Column<WatchRow>[] = [
  {
    id: "symbol",
    header: "Name",
    primary: true,
    cell: (row) => (
      <span className="flex min-w-0 flex-col">
        <span className="font-semibold">{row.symbol}</span>
        <span className="truncate text-muted">{row.name}</span>
      </span>
    ),
  },
  {
    id: "close",
    width: "w-32",
    header: "Last close",
    primary: true,
    align: "right",
    cell: (row) =>
      row.close === null ? (
        <span className="text-muted">no price yet</span>
      ) : (
        <span className="flex flex-col items-end whitespace-nowrap">
          {formatPrice(row.close, row.currency)}
          {row.session && <span className="text-muted">{dayText.format(new Date(`${row.session}T00:00:00Z`))}</span>}
        </span>
      ),
  },
  { id: "day", header: "1 day", width: "w-28", primary: true, align: "right", cell: (row) => <Pct value={row.change_pct} signed /> },
  { id: "month", header: "1 month", width: "w-28", primary: true, align: "right", cell: (row) => <Pct value={row.month_pct} signed /> },
  {
    id: "trend",
    header: "Last month",
    width: "w-36",
    className: "hidden @min-[48rem]:table-cell",
    cell: (row) => (row.closes.length > 1 ? <Sparkline values={row.closes} width={88} height={24} label={`${row.symbol} over ${row.closes.length} closes${row.month_pct === null ? "" : `, ${formatPct(row.month_pct, 1)}`}`} /> : null),
  },
  { id: "held", header: "Held by", width: "w-52", help: "The paper strategies that own it now.", cell: (row) => (row.held_by && row.held_by.length > 0 ? row.held_by.join(", ") : none), blank: (row) => row.held_by === null },
  { id: "calls", header: "Open calls", width: "w-32", help: "Predictions about it that are still running. Call follower buys about $1,000 on each new one.", align: "right", cell: (row) => row.open_calls, blank: (row) => row.open_calls === null },
];

/** Groups of instruments to keep an eye on, each a small table. A row opens its page, with the
 * chart, the news and the calls. The groups are the seed file's (`watchlists.yaml`). */
export function Watchlist() {
  const navigate = useNavigate();
  const { data, error, isPending, refetch } = useQuery(watchlistQuery);
  const groups = (data ?? []).filter((group) => group.rows.length > 0);
  const first = groups[0]?.rows[0];
  const columns = useMemo(() => COLUMNS.filter((column) => !(column.id === "held" && first?.held_by === null) && !(column.id === "calls" && first?.open_calls === null)), [first]);
  if (data && groups.length === 0) return null;
  return (
    <Panel title="Watchlist" hint="Last daily closes, not live prices. Open a row for its chart, news and calls." flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={6} label="Loading the watchlist" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "The watchlist")} onRetry={() => void refetch()} />
        </div>
      )}
      {groups.length > 0 && (
        <div className="grid @min-[80rem]:grid-cols-2 @min-[80rem]:divide-x @min-[80rem]:divide-line">
          {groups.map((group) => (
            <section key={group.name} aria-label={group.name} className="min-w-0">
              <h3 className="m-0 px-pad pt-3 pb-1 text-ui font-semibold">{group.name}</h3>
              <DataTable label={group.name} columns={columns} rows={group.rows} rowKey={(row) => `${row.exchange}:${row.symbol}`} onRowClick={(row) => void navigate({ to: "/instruments/$symbol", params: { symbol: row.symbol }, search: { exchange: row.exchange } })} rowActionLabel="Open its page" />
            </section>
          ))}
        </div>
      )}
    </Panel>
  );
}
