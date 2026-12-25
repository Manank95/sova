import { useInfiniteQuery, type UseInfiniteQueryResult, type InfiniteData } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { explainError } from "../../api/errors";
import { portfolioFillsQuery, portfolioLotsQuery, portfolioOrdersQuery, type BlotterFilters } from "../../api/queries";
import type { FillRow, LotRow, Money, OrderRow } from "../../api/types";
import { formatExchangeTime, formatPrice, formatQuantity, formatShortStamp, formatStamp } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { DataTable, EmptyState, ErrorState, MoneyText, Panel, Segmented, SelectField, SkeletonRows, Stat, TextField, type Column } from "../../ui";
import { strategyTitle } from "../strategies/strategyName";
import { LoadMore } from "../shared/LoadMore";
import { capital, useStrategyName } from "./names";

export type BlotterKind = "orders" | "fills" | "lots";

const KINDS: readonly { value: BlotterKind; label: string }[] = [
  { value: "orders", label: "Orders" },
  { value: "fills", label: "Fills" },
  { value: "lots", label: "Purchases" },
];
const TITLE: Record<BlotterKind, string> = { orders: "Orders", fills: "Fills", lots: "Purchases" };
const HINT: Record<BlotterKind, string> = {
  orders: "What the strategies asked to buy or sell, newest first. Select a row to see what led to it.",
  fills: "What was bought and sold, newest first. Select a row to see what led to it.",
  lots: "Each purchase and what its sale made or lost. Select a row to see what led to it.",
};

/** An order the broker has not acted on yet is "new" in the book. */
const orderStatus = (status: string) => (status === "new" ? "waiting to fill" : status.replace(/_/g, " "));
const ORDER_STATUS = ["", "new", "submitted", "partially_filled", "filled", "cancelled", "rejected"].map((value) => ({ value, label: value ? capital(orderStatus(value)) : "Any status" }));
const LOT_STATUS = [
  { value: "", label: "Open and closed" },
  { value: "open", label: "Open" },
  { value: "closed", label: "Closed" },
];

const price = (value: Money | null | undefined) => (value?.amount ? formatPrice(Number(value.amount), value.currency) : null);
const quantity = (value: string | null, currency: string) => (value === null ? <MoneyText value={{ amount: null, currency }} /> : formatQuantity(value));
const when = (iso: string) => (
  <time dateTime={iso} title={formatStamp(iso)} className="whitespace-nowrap">
    {formatShortStamp(iso)}
  </time>
);
const name = (row: { symbol: string; exchange: string }) => (
  <span className="whitespace-nowrap">
    <span className="font-ui font-semibold">{row.symbol}</span> <span className="text-muted">{row.exchange}</span>
  </span>
);
const manual = <span className="text-muted">manual</span>;
const side = (value: string) => (value === "buy" ? "Bought" : value === "sell" ? "Sold" : value);
/** The instrument and what was done with it, over the strategy that did it. */
const what = (verb: string | null, row: { symbol: string; exchange: string; strategy: string | null }, nameOf: NameOf) => (
  <span className="flex flex-col">
    <span className="whitespace-nowrap">
      {verb && <span className="font-ui text-ui">{verb} </span>}
      {name(row)}
    </span>
    <span className="text-muted" title={row.strategy ?? undefined}>{row.strategy ? nameOf(row.strategy) : manual}</span>
  </span>
);
type NameOf = (key: string) => string;

const orderColumns = (nameOf: NameOf): Column<OrderRow>[] => [
  { id: "placed", header: "Placed", cell: (row) => when(row.placed_at), sortValue: (row) => row.placed_at },
  { id: "order", header: "Order", primary: true, title: true, cell: (row) => what(row.side === "buy" ? "Buy" : row.side === "sell" ? "Sell" : row.side, row, nameOf), sortValue: (row) => row.symbol },
  { id: "status", header: "Status", primary: true, cell: (row) => orderStatus(row.status), sortValue: (row) => row.status },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => quantity(row.quantity, row.currency) },
  { id: "fill", header: "Filled at", help: "The average price paid or received.", primary: true, align: "right", blank: (row) => !row.avg_fill_price, cell: (row) => price(row.avg_fill_price) },
];

const fillColumns = (nameOf: NameOf): Column<FillRow>[] => [
  { id: "filled", header: "When, your time", primary: true, cell: (row) => when(row.filled_at), sortValue: (row) => row.filled_at },
  { id: "fill", header: "Fill", primary: true, title: true, cell: (row) => what(side(row.side), row, nameOf), sortValue: (row) => row.symbol },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => quantity(row.quantity, row.currency) },
  { id: "price", header: "Price", primary: true, align: "right", cell: (row) => price(row.price) },
  { id: "notional", header: "Amount", primary: true, align: "right", cell: (row) => <MoneyText value={row.notional} /> },
];

const lotColumns = (nameOf: NameOf): Column<LotRow>[] => [
  { id: "opened", header: "Bought", cell: (row) => when(row.opened_at), sortValue: (row) => row.opened_at },
  { id: "lot", header: "Purchase", primary: true, title: true, cell: (row) => what(null, row, nameOf), sortValue: (row) => row.symbol },
  { id: "status", header: "Status", primary: true, cell: (row) => row.status, sortValue: (row) => row.status },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => quantity(row.quantity, row.currency) },
  { id: "cost", header: "Cost a unit", align: "right", cell: (row) => price(row.cost_basis) },
  { id: "realised", header: "Profit or loss", help: "What the sold part made or lost.", primary: true, align: "right", cell: (row) => (row.realized_pnl ? <MoneyText value={row.realized_pnl} signed /> : <span className="text-muted">still held</span>) },
];

const Facts = ({ children }: { children: ReactNode }) => <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">{children}</dl>;

const orderDetail = (row: OrderRow) => (
  <Facts>
    <Stat label="Order type">{row.order_type}</Stat>
    <Stat label="Limit price">{price(row.limit_price) ?? "none"}</Stat>
    <Stat label="Quantity filled">{row.filled_quantity === null ? <MoneyText value={{ amount: null, currency: row.currency }} /> : formatQuantity(row.filled_quantity)}</Stat>
    <Stat label="Sent to">{row.broker}, {row.mode}</Stat>
    <Stat label="Strategy key">{row.strategy ?? manual}</Stat>
  </Facts>
);
const fillDetail = (row: FillRow) => (
  <Facts>
    <Stat label="Fee"><MoneyText value={row.fee} digits={2} /></Stat>
    <Stat label="Time at the exchange">{formatExchangeTime(row.filled_at, row.exchange_tz)}</Stat>
    <Stat label="Strategy key">{row.strategy ?? manual}</Stat>
  </Facts>
);
const lotDetail = (row: LotRow) => (
  <Facts>
    <Stat label="Still held">{row.quantity_remaining === null ? <MoneyText value={{ amount: null, currency: row.currency }} /> : formatQuantity(row.quantity_remaining)}</Stat>
    <Stat label="Closed">{row.closed_at ? when(row.closed_at) : "not yet"}</Stat>
    <Stat label="Wash sale">{row.wash_sale_flag ? "flagged" : "no"}</Stat>
    <Stat label="Strategy key">{row.strategy ?? manual}</Stat>
  </Facts>
);

interface ListProps<T extends { id: string }> {
  result: UseInfiniteQueryResult<InfiniteData<{ items: T[] }>>;
  columns: Column<T>[];
  detail: (row: T) => ReactNode;
  noun: BlotterKind;
  filtered: boolean;
}

function List<T extends { id: string }>({ result, columns, detail, noun, filtered }: ListProps<T>): ReactNode {
  const chain = useChainParam();
  const { data, error, isPending, refetch, hasNextPage, isFetchingNextPage, fetchNextPage } = result;
  if (isPending) {
    return (
      <div className="p-pad">
        <SkeletonRows rows={6} label={`Loading ${noun}`} />
      </div>
    );
  }
  if (error) {
    return (
      <div className="p-pad">
        <ErrorState compact explanation={explainError(error, `The ${noun} list`)} onRetry={() => void refetch()} />
      </div>
    );
  }
  const rows = data.pages.flatMap((page) => page.items);
  return (
    <>
      <DataTable
        label={noun}
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        onRowClick={(row) => chain.open(noun.slice(0, -1), row.id)}
        rowActionLabel="Show the audit chain"
        expand={detail}
        expandLabel="the other details"
        empty={
          <div className="p-pad">
            <EmptyState compact title={filtered ? `No ${noun} match these filters` : `No ${noun} yet`}>
              {filtered ? "Clear a filter to see more." : "They are listed here as the paper book trades."}
            </EmptyState>
          </div>
        }
      />
      {rows.length > 0 && <LoadMore shown={rows.length} noun={noun} hasMore={Boolean(hasNextPage)} loading={isFetchingNextPage} onMore={() => void fetchNextPage()} />}
    </>
  );
}

function Orders({ filters }: { filters: BlotterFilters }) {
  return <List result={useInfiniteQuery(portfolioOrdersQuery(filters))} columns={orderColumns(useStrategyName())} detail={orderDetail} noun="orders" filtered={Boolean(filters.strategy || filters.symbol || filters.status)} />;
}

function Fills({ filters }: { filters: BlotterFilters }) {
  return <List result={useInfiniteQuery(portfolioFillsQuery(filters))} columns={fillColumns(useStrategyName())} detail={fillDetail} noun="fills" filtered={Boolean(filters.strategy || filters.symbol)} />;
}

function Lots({ filters }: { filters: BlotterFilters }) {
  return <List result={useInfiniteQuery(portfolioLotsQuery(filters))} columns={lotColumns(useStrategyName())} detail={lotDetail} noun="lots" filtered={Boolean(filters.strategy || filters.symbol || filters.status)} />;
}

interface BlotterProps {
  kind: BlotterKind;
  filters: BlotterFilters;
  /** Strategies for the filter list. */
  strategies: readonly { key: string; name: string }[];
  onKind: (kind: BlotterKind) => void;
  onFilters: (filters: BlotterFilters) => void;
}

/** Orders, fills and lots, newest first, filtered by strategy, symbol and status, paged with
 * "Load more". A row opens its audit chain. */
export function Blotter({ kind, filters, strategies, onKind, onFilters }: BlotterProps) {
  const statuses = kind === "orders" ? ORDER_STATUS : kind === "lots" ? LOT_STATUS : null;
  // A status from another list (an order status on the lots tab) is not sent.
  const status = statuses?.some((option) => option.value === filters.status) ? filters.status : undefined;
  const active = { ...filters, status };
  return (
    <Panel title={TITLE[kind]} hint={HINT[kind]} actions={<Segmented label="List" value={kind} onChange={onKind} options={KINDS} />} flush>
      <div className="grid items-end gap-gap border-b border-line p-pad sm:flex sm:flex-wrap">
        <SelectField
          label="Strategy"
          value={filters.strategy ?? ""}
          onChange={(value) => onFilters({ ...filters, strategy: value || undefined })}
          options={[{ value: "", label: "Any strategy" }, ...strategies.map((row) => ({ value: row.key, label: strategyTitle(row.name, row.key) }))]}
        />
        <TextField label="Symbol" type="search" value={filters.symbol ?? ""} onChange={(value) => onFilters({ ...filters, symbol: value.trim().toUpperCase() || undefined })} placeholder="AAPL" className="w-40" />
        {statuses && <SelectField label="Status" value={status ?? ""} onChange={(value) => onFilters({ ...filters, status: value || undefined })} options={statuses} />}
      </div>
      {kind === "orders" && <Orders filters={active} />}
      {kind === "fills" && <Fills filters={active} />}
      {kind === "lots" && <Lots filters={active} />}
    </Panel>
  );
}
