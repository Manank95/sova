import { Link } from "@tanstack/react-router";
import type { Money, PositionGroup, PositionRow, PositionsOut } from "../../api/types";
import { currencySymbol, formatExchangeTime, formatPrice, formatQuantity, formatShortStamp24 } from "../../lib/format";
import { useChainParam } from "../../shell/audit/chainRef";
import { EmptyState, GroupedTable, Icon, MoneyText, Pct, type Column } from "../../ui";

/** A per-unit price in the instrument currency. Prices are market data: never hidden. */
function Price({ value }: { value: Money }) {
  if (value.amount === null) return null;
  return <>{formatPrice(Number(value.amount), value.currency)}</>;
}

/** The native amount, with the base-currency value beside it when the two differ (§7.3). */
function Both({ native, base, signed = false }: { native: Money; base: Money; signed?: boolean }) {
  return (
    <span className="flex flex-col items-end">
      <MoneyText value={native} signed={signed} />
      {native.currency !== base.currency && (
        <span className="whitespace-nowrap text-muted">
          ≈ <MoneyText value={base} signed={signed} className="text-muted" />
        </span>
      )}
    </span>
  );
}

function Instrument({ row }: { row: PositionRow }) {
  return (
    <span className="flex min-w-0 flex-col">
      <span className="whitespace-nowrap">
        <Link
          to="/instruments/$symbol"
          params={{ symbol: row.symbol }}
          search={{ exchange: row.exchange }}
          onClick={(event) => event.stopPropagation()}
          className="font-ui text-ui font-semibold underline decoration-line underline-offset-2 hover:decoration-text"
        >
          {row.symbol}
        </Link>{" "}
        <span className="text-muted">{row.exchange}</span>
      </span>
      <span className="max-w-52 truncate text-muted" title={row.name ?? undefined}>
        {row.name}
      </span>
    </span>
  );
}

function Filled({ row }: { row: PositionRow }) {
  if (!row.opened_at) return null;
  return (
    <span className="flex flex-col whitespace-nowrap">
      <time dateTime={row.opened_at}>{formatExchangeTime(row.opened_at, row.exchange_tz)}</time>
      <span className="text-muted">{formatShortStamp24(row.opened_at)} your time</span>
    </span>
  );
}

function Fx({ row, base }: { row: PositionRow; base: string }) {
  if (row.currency === base) return null;
  return (
    <span className="flex flex-col">
      <span className="whitespace-nowrap">{row.fx_rate === null || Number(row.fx_rate) === 0 ? "no rate" : `1 ${base} = ${(1 / Number(row.fx_rate)).toFixed(2)} ${row.currency}`}</span>
      <span className="max-w-44 text-muted">{row.fx_note}</span>
    </span>
  );
}

function columns(base: string, withStrategy: boolean): Column<PositionRow>[] {
  const out: Column<PositionRow>[] = [
    { id: "instrument", header: "Instrument", primary: true, cell: (row) => <Instrument row={row} /> },
    { id: "quantity", header: "Quantity", align: "right", cell: (row) => (row.quantity === null ? <MoneyText value={{ amount: null, currency: row.currency }} /> : formatQuantity(row.quantity)) },
    { id: "cost", header: "Average cost", align: "right", cell: (row) => <Price value={row.avg_cost} /> },
    {
      id: "last",
      header: "Last",
      align: "right",
      cell: (row) => (
        <span className="flex flex-col items-end">
          <Price value={row.mark} />
          {row.mark_source === "cost" && <span className="text-muted">no bar, at cost</span>}
        </span>
      ),
    },
    {
      id: "return",
      header: "Price return",
      primary: true,
      align: "right",
      cell: (row) => (
        <span className="whitespace-nowrap">
          <Pct value={row.return_pct} signed />
          {row.currency !== base && row.return_pct !== null && <span className="text-muted"> in {currencySymbol(row.currency)}</span>}
        </span>
      ),
    },
    { id: "value", header: "Value", primary: true, align: "right", cell: (row) => <Both native={row.value} base={row.value_base} /> },
    { id: "weight", header: "Weight", align: "right", cell: (row) => <Pct value={row.weight_pct} digits={2} /> },
    { id: "pnl", header: "Unrealised P&L", align: "right", cell: (row) => <Both native={row.unrealized} base={row.unrealized_base} signed /> },
    { id: "fees", header: "Fees", align: "right", cell: (row) => <MoneyText value={row.fees} digits={2} /> },
    // The two widest and least-read columns leave a narrow table (beside the docked chat at
    // 1440 px) so Value and P&L stay in view; the rate is still in the notes under the table
    // and in the row's audit chain, and a phone card keeps both behind "More".
    { id: "fx", header: "FX rate", className: "hidden @min-[66rem]:table-cell", cell: (row) => <Fx row={row} base={base} /> },
    { id: "filled", header: "First fill", className: "hidden @min-[66rem]:table-cell", cell: (row) => <Filled row={row} /> },
  ];
  if (withStrategy) out.splice(1, 0, { id: "strategy", header: "Strategy", cell: (row) => row.strategy ?? <span className="text-muted">manual</span> });
  return out;
}

function GroupHeader({ group, base }: { group: PositionGroup; base: string }) {
  const native = group.currency && group.currency !== base && group.value && group.unrealized;
  return (
    <span className="flex flex-wrap items-baseline gap-x-5 gap-y-0.5">
      <span className="font-ui text-ui font-semibold">{group.label}</span>
      <span className="text-muted">{group.count === 1 ? "1 position" : `${group.count} positions`}</span>
      {native && (
        <span>
          <MoneyText value={group.value!} /> <MoneyText value={group.unrealized!} signed />
        </span>
      )}
      <span>
        {native && "≈ "}
        <MoneyText value={group.value_base} /> <MoneyText value={group.unrealized_base} signed />
      </span>
      {typeof group.weight_pct === "number" && (
        <span className="text-muted">
          <Pct value={group.weight_pct} digits={2} /> of equity
        </span>
      )}
    </span>
  );
}

interface PositionsGridProps {
  data: PositionsOut;
  /** Show the strategy column (off when the rows are already grouped by, or belong to, one). */
  withStrategy: boolean;
}

/**
 * Holdings, native side first (plan §7.3): quantity, average cost, last price and the price
 * return are in the instrument's currency; value and P&L show that currency and the base
 * currency beside it; the fill is stamped in exchange time with the viewer's time under it.
 * There is no FX-effect column: the ledger is constant-currency. A row opens its audit chain.
 */
export function PositionsGrid({ data, withStrategy }: PositionsGridProps) {
  const chain = useChainParam();
  const notes = data.notes ?? [];
  if (data.count === 0) {
    return (
      <div className="p-pad">
        <EmptyState compact title="No open positions">
          Holdings appear here after the first paper fill.
        </EmptyState>
      </div>
    );
  }
  return (
    <>
      <GroupedTable
        label="Positions"
        columns={columns(data.base_currency, withStrategy)}
        groups={data.groups.map((group) => ({ key: group.key, header: <GroupHeader group={group} base={data.base_currency} />, rows: group.rows }))}
        rowKey={(row) => row.id}
        onRowClick={(row) => chain.open("position", row.id)}
        rowActionLabel="Show why we hold this"
      />
      {notes.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-1 border-t border-line p-pad text-data text-muted">
          {notes.map((note) => (
            <li key={note} className="flex items-start gap-1.5">
              <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
              {note}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
