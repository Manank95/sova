import { Link } from "@tanstack/react-router";
import type { Money, PositionGroup, PositionRow, PositionsOut } from "../../api/types";
import { currencySymbol, formatDate, formatExchangeTime, formatPrice, formatQuantity, formatShortStamp24 } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { useChainParam } from "../../shell/audit/chainRef";
import { EmptyState, Icon, MoneyText, Pct, Stat, type Column } from "../../ui";
import { horizonText } from "../calls/horizon";
import { ExpandableGroups } from "./ExpandableGroups";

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

/** When the call behind the position ends; with several, the next one to end and the last. */
function CallEnds({ row }: { row: PositionRow }) {
  const now = useNow();
  if (!row.call_ends_at) return <span className="text-muted">no call</span>;
  const more = row.calls > 1 && row.last_call_ends_at ? `, last of ${row.calls} on ${formatDate(row.last_call_ends_at)}` : "";
  return (
    <span className="flex flex-col whitespace-nowrap">
      <time dateTime={row.call_ends_at}>{formatDate(row.call_ends_at)}</time>
      <span className="text-muted">
        {horizonText(row.call_ends_at, now)}
        {more}
      </span>
    </span>
  );
}

/** What the columns leave out: how much is held, what it cost, and how it was converted. */
function Detail({ row, base }: { row: PositionRow; base: string }) {
  return (
    <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
      <Stat label="Quantity">{row.quantity === null ? <MoneyText value={{ amount: null, currency: row.currency }} /> : formatQuantity(row.quantity)}</Stat>
      {row.opened_at && (
        <Stat label="First bought" sub={`${formatShortStamp24(row.opened_at)} your time`}>
          <time dateTime={row.opened_at}>{formatExchangeTime(row.opened_at, row.exchange_tz)}</time>
        </Stat>
      )}
      <Stat label="Fees">
        <MoneyText value={row.fees} digits={2} />
      </Stat>
      {row.currency !== base && (
        <Stat label="Exchange rate" sub={row.fx_note}>
          {row.fx_rate === null || Number(row.fx_rate) === 0 ? "no rate" : `1 ${base} = ${(1 / Number(row.fx_rate)).toFixed(2)} ${row.currency}`}
        </Stat>
      )}
    </dl>
  );
}

function columns(base: string, withStrategy: boolean, withCalls: boolean, nameOf: (key: string) => string): Column<PositionRow>[] {
  const out: Column<PositionRow>[] = [
    { id: "instrument", header: "Position", primary: true, cell: (row) => <Instrument row={row} /> },
    {
      id: "last",
      header: "Price",
      help: "The last stored price, with the average price paid under it, both in the currency it trades in.",
      align: "right",
      cell: (row) => (
        <span className="flex flex-col items-end whitespace-nowrap">
          <Price value={row.mark} />
          <span className="text-muted">{row.mark_source === "cost" ? "no price yet, at cost" : <>paid <Price value={row.avg_cost} /></>}</span>
        </span>
      ),
    },
    {
      id: "return",
      header: "Price change",
      help: "How far the price has moved from the average price paid, in the currency it trades in.",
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
    { id: "pnl", header: "Profit or loss", help: "Not yet realised: what closing the position at the last price would add or take away.", align: "right", cell: (row) => <Both native={row.unrealized} base={row.unrealized_base} signed /> },
    { id: "weight", header: "Share of book", align: "right", cell: (row) => <Pct value={row.weight_pct} digits={2} /> },
  ];
  if (withCalls) out.splice(3, 0, { id: "call_ends", header: "Call ends", help: "The date the prediction it was bought on runs out. Call follower sells then at the latest: sooner if the target or the stop is reached, or after 10 trading days.", primary: true, blank: (row) => row.calls === 0, cell: (row) => <CallEnds row={row} /> });
  if (withStrategy) out.splice(1, 0, { id: "strategy", header: "Strategy", cell: (row) => (row.strategy ? <span title={row.strategy}>{nameOf(row.strategy)}</span> : <span className="text-muted">manual</span>) });
  return out;
}

function GroupHeader({ group, base, name }: { group: PositionGroup; base: string; name: string }) {
  const native = group.currency && group.currency !== base && group.value && group.unrealized;
  return (
    <span className="flex flex-wrap items-baseline gap-x-5 gap-y-0.5">
      <span className="font-ui text-ui font-semibold" title={group.key}>{name}</span>
      <span className="text-muted">{group.count === 1 ? "1 position" : `${group.count} positions`}</span>
      {native && (
        <span>
          <MoneyText value={group.value!} /> <MoneyText value={group.unrealized!} signed />
        </span>
      )}
      <span>
        {native && "\u2248 "}
        <MoneyText value={group.value_base} /> <MoneyText value={group.unrealized_base} signed />
      </span>
      {typeof group.weight_pct === "number" && (
        <span className="text-muted">
          <Pct value={group.weight_pct} digits={2} /> of the book
        </span>
      )}
    </span>
  );
}

interface PositionsGridProps {
  data: PositionsOut;
  /** Show the strategy column (off when the rows are already grouped by, or belong to, one). */
  withStrategy: boolean;
  /** A strategy's readable name for its key; the key itself by default. */
  nameOf?: (key: string) => string;
}

const same = (key: string) => key;

/**
 * Holdings, native side first (plan §7.3): the price, the price paid and the change are in the
 * instrument's currency; value and profit show that currency with the base currency under it.
 * The arrow opens quantity, first purchase (exchange time with the viewer's under it), fees
 * and the exchange rate. There is no FX-effect figure: the ledger is constant-currency. A row
 * opens its audit chain.
 */
export function PositionsGrid({ data, withStrategy, nameOf = same }: PositionsGridProps) {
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
      <ExpandableGroups
        label="Positions"
        columns={columns(data.base_currency, withStrategy, data.groups.some((group) => group.rows.some((row) => row.calls > 0)), nameOf)}
        groups={data.groups.map((group) => ({ key: group.key, header: <GroupHeader group={group} base={data.base_currency} name={data.group === "strategy" && group.label === group.key ? nameOf(group.key) : group.key === "all" ? "All positions" : group.label} />, rows: group.rows }))}
        expand={(row) => <Detail row={row} base={data.base_currency} />}
        expandLabel="quantity, fees and first purchase"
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
