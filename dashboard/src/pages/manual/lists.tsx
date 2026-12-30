import { useInfiniteQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { explainError } from "../../api/errors";
import { cancelManualOrder, manualTradesQuery } from "../../api/manual";
import type { ManualHolding, ManualTrade, ManualWaiting, Money } from "../../api/types";
import { formatPrice, formatShortStamp, formatStamp } from "../../lib/format";
import { Button, DataTable, EmptyState, ErrorState, MoneyText, Panel, Pct, SkeletonRows, Untrusted, useToast, type Column } from "../../ui";
import { LoadMore } from "../shared/LoadMore";
import { useAttempt } from "./useAttempt";
import { formatUnits, lotWords, waitWords } from "./words";

const number = (value: Money | null | undefined) => (value?.amount ? Number(value.amount) : undefined);
const unit = (value: Money | null | undefined) => (value?.amount ? formatPrice(Number(value.amount), value.currency) : null);

/** Two lines: what it is, and a quieter fact under it. */
function Two({ children, under, right = false }: { children: ReactNode; under?: ReactNode; right?: boolean }) {
  return (
    <span className={`flex min-w-0 flex-col ${right ? "items-end whitespace-nowrap" : ""}`}>
      <span>{children}</span>
      {under && <span className="max-w-full truncate text-muted">{under}</span>}
    </span>
  );
}

const name = (symbol: string, full: string | null) => <Two under={full && <Untrusted>{full}</Untrusted>}><span className="font-semibold">{symbol}</span></Two>;

function priceUnder(row: ManualHolding): ReactNode {
  if (row.price_source === "live") return <Pct value={row.change_pct} signed />;
  return <span title={row.price_note}>{row.price_source === "last_close" ? "last close" : "not live: what you paid"}</span>;
}

const HOLDINGS: Column<ManualHolding>[] = [
  { id: "symbol", header: "Holding", primary: true, cell: (row) => name(row.symbol, row.name), sortValue: (row) => row.symbol },
  { id: "quantity", header: "Held", help: "Shares, or units of a coin.", align: "right", cell: (row) => formatUnits(row.quantity), sortValue: (row) => Number(row.quantity) },
  { id: "paid", header: "Paid", help: "The average price of what you still hold, without fees.", align: "right", cell: (row) => unit(row.avg_cost) },
  { id: "price", header: "Price now", help: "The live price, with today's move under it.", live: true, primary: true, align: "right", cell: (row) => <Two right under={priceUnder(row)}>{unit(row.price)}</Two>, sortValue: (row) => row.change_pct ?? undefined },
  { id: "value", header: "Value", live: true, primary: true, align: "right", cell: (row) => <MoneyText value={row.value} digits={2} />, sortValue: (row) => number(row.value) },
  { id: "gain", header: "Gain", help: "Against what you paid. For Indian stocks the rupee's own move is part of it.", live: true, primary: true, align: "right", cell: (row) => <Two right under={<Pct value={row.gain_pct} signed />}><MoneyText value={row.gain} signed digits={2} /></Two>, sortValue: (row) => number(row.gain) },
];

export function Holdings({ rows, notes, onPick }: { rows: readonly ManualHolding[]; notes: readonly string[]; onPick: (symbol: string) => void }) {
  return (
    <Panel title="Holdings" meta={rows.length > 0 ? String(rows.length) : undefined} hint={rows.length > 0 ? "Open one to sell it or buy more." : undefined} flush>
      <DataTable
        label="Holdings"
        columns={HOLDINGS}
        rows={rows}
        rowKey={(row) => row.symbol}
        onRowClick={(row) => onPick(row.symbol)}
        rowActionLabel="Trade it"
        empty={
          <div className="p-pad">
            <EmptyState compact title="Nothing held yet">
              Type a ticker under Trade to buy your first one.
            </EmptyState>
          </div>
        }
      />
      {notes.length > 0 && <p className="m-0 border-t border-line px-pad py-item text-data text-muted">Not at live prices: {notes.join("; ")}.</p>}
    </Panel>
  );
}

function CancelOrder({ row }: { row: ManualWaiting }) {
  const toast = useToast();
  // A refusal goes to a toast: the refreshed list may no longer have this row to show it in.
  const { send, retry, state, failure, locked } = useAttempt({ onDone: () => toast(`The order to ${row.side} ${lotWords(row.quantity, row.symbol)} is cancelled`), onRefused: toast });
  return (
    <span className="flex flex-col items-end gap-1">
      <Button state={state} aria-label={`Cancel the order to ${row.side} ${lotWords(row.quantity, row.symbol)}`} onClick={() => void (locked ? retry() : send(cancelManualOrder(row.id)))}>
        {locked ? "Try again" : "Cancel"}
      </Button>
      {failure && (
        <span role="alert" className="max-w-56 text-right whitespace-normal">
          {failure}
        </span>
      )}
    </span>
  );
}

const WAITING: Column<ManualWaiting>[] = [
  { id: "order", header: "Order", primary: true, cell: (row) => <Two under={row.note ? <Untrusted>{row.note}</Untrusted> : `placed ${formatShortStamp(row.placed_at)}`}><span className="font-semibold">{row.side === "buy" ? "Buy" : "Sell"} {lotWords(row.quantity, row.symbol)}</span></Two> },
  { id: "when", header: "Trades", primary: true, cell: waitWords },
  { id: "price", header: "Price now", align: "right", live: true, cell: (row) => unit(row.price) ?? <span className="text-muted">none</span>, sortValue: (row) => number(row.price) },
  { id: "kept", header: "Cash kept", help: "Set aside until the order trades or is cancelled.", align: "right", blank: (row) => !row.reserved, cell: (row) => (row.reserved ? <MoneyText value={row.reserved} digits={2} /> : null) },
  { id: "cancel", header: "Action", primary: true, align: "right", cell: (row) => <CancelOrder row={row} /> },
];

export function Waiting({ rows }: { rows: readonly ManualWaiting[] }) {
  if (rows.length === 0) return null;
  return (
    <Panel title="Waiting orders" meta={String(rows.length)} hint="Checked once a minute while their market is open." flush>
      <DataTable label="Waiting orders" columns={WAITING} rows={rows} rowKey={(row) => row.id} />
    </Panel>
  );
}

const TRADES: Column<ManualTrade>[] = [
  { id: "at", header: "When", cell: (row) => <time dateTime={row.at} title={formatStamp(row.at)} className="whitespace-nowrap">{formatShortStamp(row.at)}</time>, sortValue: (row) => row.at },
  { id: "trade", header: "Trade", primary: true, title: true, cell: (row) => <Two under={row.note ? <Untrusted>{row.note}</Untrusted> : row.name && <Untrusted>{row.name}</Untrusted>}><span className="font-semibold">{row.side === "buy" ? "Bought" : "Sold"} {lotWords(row.quantity, row.symbol)}</span></Two>, sortValue: (row) => row.symbol },
  { id: "price", header: "Price", primary: true, align: "right", cell: (row) => unit(row.price) },
  { id: "amount", header: "Amount", primary: true, align: "right", cell: (row) => <MoneyText value={row.amount} digits={2} />, sortValue: (row) => number(row.amount) },
  { id: "fee", header: "Fee", align: "right", cell: (row) => <MoneyText value={row.fee} digits={2} /> },
  { id: "gain", header: "Gain", help: "What a sale made against what those shares cost, after its own fee.", primary: true, align: "right", blank: (row) => !row.gain, cell: (row) => (row.gain ? <MoneyText value={row.gain} signed digits={2} /> : null), sortValue: (row) => number(row.gain) },
];

export function Trades() {
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery(manualTradesQuery);
  const rows = data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <Panel title="Trades" hint="Every buy and sell, at the price it was made." flush>
      {isPending && (
        <div className="p-pad">
          <SkeletonRows rows={4} label="Loading your trades" />
        </div>
      )}
      {error && (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, "The trades list")} onRetry={() => void refetch()} />
        </div>
      )}
      {data && (
        <DataTable
          label="Trades"
          columns={TRADES}
          rows={rows}
          rowKey={(row) => row.id}
          empty={
            <div className="p-pad">
              <EmptyState compact title="No trades yet">
                Each buy and sell is listed here with its price, amount and fee.
              </EmptyState>
            </div>
          }
        />
      )}
      {rows.length > 0 && <LoadMore shown={rows.length} noun={rows.length === 1 ? "trade" : "trades"} hasMore={hasNextPage} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
    </Panel>
  );
}
