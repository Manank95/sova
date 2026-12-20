import { useInfiniteQuery, type UseInfiniteQueryResult, type InfiniteData } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { explainError } from "../../api/errors";
import { portfolioFillsQuery, portfolioLotsQuery, portfolioOrdersQuery, type BlotterFilters } from "../../api/queries";
import type { FillRow, LotRow, Money, OrderRow } from "../../api/types";
import { formatExchangeTime, formatPrice, formatQuantity, formatShortStamp, formatStamp } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { DataTable, EmptyState, ErrorState, MoneyText, Panel, Segmented, SelectField, SkeletonRows, TextField, type Column } from "../../ui";
import { LoadMore } from "../shared/LoadMore";

export type BlotterKind = "orders" | "fills" | "lots";

const KINDS: readonly { value: BlotterKind; label: string }[] = [
  { value: "orders", label: "Orders" },
  { value: "fills", label: "Fills" },
  { value: "lots", label: "Lots" },
];

const ORDER_STATUS = ["", "new", "submitted", "partially_filled", "filled", "cancelled", "rejected"].map((value) => ({ value, label: value ? value.replace(/_/g, " ") : "Any status" }));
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
const strategy = (value: string | null) => value ?? <span className="text-muted">manual</span>;

const ORDER_COLUMNS: Column<OrderRow>[] = [
  { id: "placed", header: "Placed", cell: (row) => when(row.placed_at), sortValue: (row) => row.placed_at },
  { id: "order", header: "Order", primary: true, cell: (row) => <span className="whitespace-nowrap"><span className="uppercase">{row.side}</span> {name(row)}</span>, sortValue: (row) => row.symbol },
  { id: "status", header: "Status", primary: true, cell: (row) => row.status.replace(/_/g, " "), sortValue: (row) => row.status },
  { id: "strategy", header: "Strategy", cell: (row) => strategy(row.strategy), sortValue: (row) => row.strategy ?? "" },
  { id: "type", header: "Type", cell: (row) => row.order_type },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => quantity(row.quantity, row.currency) },
  { id: "filled", header: "Filled", align: "right", cell: (row) => (row.filled_quantity === null ? null : formatQuantity(row.filled_quantity)) },
  { id: "limit", header: "Limit", align: "right", cell: (row) => price(row.limit_price) },
  { id: "fill", header: "Average fill", primary: true, align: "right", cell: (row) => price(row.avg_fill_price) },
  { id: "broker", header: "Broker", cell: (row) => `${row.broker}, ${row.mode}` },
];

const FILL_COLUMNS: Column<FillRow>[] = [
  { id: "filled", header: "Filled, your time", primary: true, cell: (row) => when(row.filled_at), sortValue: (row) => row.filled_at },
  { id: "fill", header: "Fill", primary: true, title: true, cell: (row) => <span className="whitespace-nowrap"><span className="uppercase">{row.side}</span> {name(row)}</span>, sortValue: (row) => row.symbol },
  { id: "strategy", header: "Strategy", cell: (row) => strategy(row.strategy), sortValue: (row) => row.strategy ?? "" },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => quantity(row.quantity, row.currency) },
  { id: "price", header: "Price", primary: true, align: "right", cell: (row) => price(row.price) },
  { id: "notional", header: "Notional", primary: true, align: "right", cell: (row) => <MoneyText value={row.notional} /> },
  { id: "fee", header: "Fee", align: "right", cell: (row) => <MoneyText value={row.fee} digits={2} /> },
  { id: "exchange", header: "Exchange time", cell: (row) => <span className="whitespace-nowrap text-muted">{formatExchangeTime(row.filled_at, row.exchange_tz)}</span> },
];

const LOT_COLUMNS: Column<LotRow>[] = [
  { id: "opened", header: "Opened", cell: (row) => when(row.opened_at), sortValue: (row) => row.opened_at },
  { id: "lot", header: "Lot", primary: true, cell: (row) => name(row), sortValue: (row) => row.symbol },
  { id: "status", header: "Status", primary: true, cell: (row) => row.status, sortValue: (row) => row.status },
  { id: "strategy", header: "Strategy", cell: (row) => strategy(row.strategy), sortValue: (row) => row.strategy ?? "" },
  { id: "quantity", header: "Quantity", align: "right", cell: (row) => quantity(row.quantity, row.currency) },
  { id: "remaining", header: "Still held", align: "right", cell: (row) => (row.quantity_remaining === null ? null : formatQuantity(row.quantity_remaining)) },
  { id: "cost", header: "Cost a unit", align: "right", cell: (row) => price(row.cost_basis) },
  { id: "realised", header: "Realised P&L", primary: true, align: "right", cell: (row) => (row.realized_pnl ? <MoneyText value={row.realized_pnl} signed /> : null) },
  { id: "closed", header: "Closed", cell: (row) => (row.closed_at ? when(row.closed_at) : null) },
  { id: "wash", header: "Wash sale", cell: (row) => (row.wash_sale_flag ? "flagged" : null) },
];

interface ListProps<T extends { id: string }> {
  result: UseInfiniteQueryResult<InfiniteData<{ items: T[] }>>;
  columns: Column<T>[];
  noun: BlotterKind;
  filtered: boolean;
}

function List<T extends { id: string }>({ result, columns, noun, filtered }: ListProps<T>): ReactNode {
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
  return <List result={useInfiniteQuery(portfolioOrdersQuery(filters))} columns={ORDER_COLUMNS} noun="orders" filtered={Boolean(filters.strategy || filters.symbol || filters.status)} />;
}

function Fills({ filters }: { filters: BlotterFilters }) {
  return <List result={useInfiniteQuery(portfolioFillsQuery(filters))} columns={FILL_COLUMNS} noun="fills" filtered={Boolean(filters.strategy || filters.symbol)} />;
}

function Lots({ filters }: { filters: BlotterFilters }) {
  return <List result={useInfiniteQuery(portfolioLotsQuery(filters))} columns={LOT_COLUMNS} noun="lots" filtered={Boolean(filters.strategy || filters.symbol || filters.status)} />;
}

interface BlotterProps {
  kind: BlotterKind;
  filters: BlotterFilters;
  /** Strategy keys for the filter list. */
  strategies: readonly string[];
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
    <Panel title="Blotter" actions={<Segmented label="Blotter list" value={kind} onChange={onKind} options={KINDS} />} flush>
      <div className="flex flex-wrap items-end gap-gap border-b border-line p-pad">
        <SelectField
          label="Strategy"
          value={filters.strategy ?? ""}
          onChange={(value) => onFilters({ ...filters, strategy: value || undefined })}
          options={[{ value: "", label: "Any strategy" }, ...strategies.map((key) => ({ value: key, label: key }))]}
        />
        <TextField label="Symbol, exact" type="search" value={filters.symbol ?? ""} onChange={(value) => onFilters({ ...filters, symbol: value.trim().toUpperCase() || undefined })} className="w-36" />
        {statuses && <SelectField label="Status" value={status ?? ""} onChange={(value) => onFilters({ ...filters, status: value || undefined })} options={statuses} />}
      </div>
      {kind === "orders" && <Orders filters={active} />}
      {kind === "fills" && <Fills filters={active} />}
      {kind === "lots" && <Lots filters={active} />}
    </Panel>
  );
}
