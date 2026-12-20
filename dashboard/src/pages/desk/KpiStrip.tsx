import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { deskSummaryQuery } from "../../api/queries";
import { formatClock, formatStamp } from "../../lib/format";
import { ErrorState, Icon, MoneyText, Pct, Skeleton, Stat } from "../../ui";

/** One compact strip of book-level figures; the strategy board below it is the centrepiece. */
export function KpiStrip() {
  const { data, error, isPending, refetch } = useQuery(deskSummaryQuery);

  if (isPending) {
    return (
      <div role="status" className="rounded-panel border border-line bg-surface p-pad">
        <span className="sr-only">Loading the book summary</span>
        <Skeleton className="h-10 w-full" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="rounded-panel border border-line bg-surface p-pad">
        <ErrorState compact explanation={explainError(error, "The book summary")} onRetry={() => void refetch()} />
      </div>
    );
  }

  const notes = data.notes ?? [];
  return (
    <section aria-label="Book summary" className="rounded-panel border border-line bg-surface">
      <dl className="m-0 grid grid-cols-2 gap-x-8 gap-y-3 p-pad sm:flex sm:flex-wrap sm:items-start">
        <Stat
          label="Equity"
          sub={
            <>
              <MoneyText value={data.day_pnl} signed /> <Pct value={data.day_pnl_pct} signed /> today
            </>
          }
        >
          <MoneyText value={data.equity} />
        </Stat>
        <Stat
          label="Since start"
          sub={
            data.benchmark ? (
              <>
                {data.benchmark.symbol} <Pct value={data.benchmark.return_pct} signed />
              </>
            ) : (
              "no benchmark"
            )
          }
        >
          <Pct value={data.total_return_pct} signed />
        </Stat>
        <Stat label="Deployed" sub={<>{data.strategies_trading} strategies trading</>}>
          <Pct value={data.deployed_pct} digits={1} />
        </Stat>
        <Stat label="Reserve" sub={<MoneyText value={data.reserve} />}>
          <Pct value={data.reserve_pct} digits={1} />
        </Stat>
        {data.positions_open !== null && <Stat label="Open positions">{data.positions_open}</Stat>}
        {data.calls_open !== null && <Stat label="Open calls">{data.calls_open}</Stat>}
        <p className="col-span-2 m-0 text-data text-muted sm:ml-auto sm:self-end" title={formatStamp(data.as_of)}>
          {data.portfolio}, as of {formatClock(data.as_of)}
        </p>
      </dl>
      {notes.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1 border-t border-line p-pad text-ui">
          {notes.map((note) => (
            <li key={note} className="flex items-start gap-1.5">
              <Icon name="info" size={14} className="mt-0.5 shrink-0 text-info" />
              {note}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
