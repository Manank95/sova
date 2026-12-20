import { useNavigate } from "@tanstack/react-router";
import type { StrategyRow } from "../../api/types";
import { formatClock, formatPct, formatRelative, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { Badge, DataTable, EmptyState, MoneyText, Pct, RangeBar, Sparkline, StatusDot, type Column } from "../../ui";
import { statusLook } from "./strategyStatus";

const pct = (value: number | null | undefined, digits = 0) => (typeof value === "number" ? formatPct(value, digits) : "none");

/** The figure the bucket is sized from (the base target plus the allocator's live tilt, inside
 * the bounds), when the server gives one and it is not the base target itself. */
function effectiveOf(row: StrategyRow): number | null {
  const { target_pct: target, effective_pct: effective } = row;
  return typeof effective === "number" && typeof target === "number" && Math.abs(effective - target) >= 0.05 ? effective : null;
}

function allocationLabel(row: StrategyRow): string {
  const effective = effectiveOf(row);
  return `Target ${pct(row.target_pct)} within ${pct(row.min_pct)} to ${pct(row.max_pct)}${effective === null ? "" : `, ${pct(effective, 1)} effective after the allocator's tilt`}, ${pct(row.used_pct, 1)} in use`;
}

function Name({ row }: { row: StrategyRow }) {
  const look = statusLook(row.status);
  const flags = row.flags ?? [];
  return (
    <span className="flex min-w-0 items-center gap-2">
      <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
      <span className="flex min-w-0 flex-col">
        <span className="flex items-center gap-1.5 whitespace-nowrap">
          <span className="font-ui text-ui font-semibold">{row.key}</span> <span className="text-muted">{row.markets.join(", ")}</span>
          {flags.map((flag) => (
            <Badge key={flag} tone="signal">
              {humanize(flag)}
            </Badge>
          ))}
        </span>
        <span className="max-w-[min(100%,70vw)] truncate text-muted sm:max-w-44 xl:max-w-52" title={row.name}>
          {row.name}
        </span>
      </span>
    </span>
  );
}

function Allocation({ row }: { row: StrategyRow }) {
  return (
    <span className="flex items-center gap-2">
      <span className="w-12 shrink-0">
        <RangeBar value={row.used_pct} target={row.target_pct} min={row.min_pct} max={row.max_pct} scaleMax={100} label={allocationLabel(row)} />
      </span>
      {typeof row.target_pct === "number" ? (
        <span className="flex flex-col whitespace-nowrap">
          <span>{pct(row.target_pct)} target</span>
          {/* The owner's base target stays; the tilted figure is added beside it, labelled. */}
          {effectiveOf(row) !== null && <span data-effective>{pct(effectiveOf(row), 1)} effective</span>}
          <span className="text-muted">{pct(row.used_pct, 1)} used</span>
        </span>
      ) : (
        <span className="whitespace-nowrap text-muted">no allocation</span>
      )}
    </span>
  );
}

function Total({ row }: { row: StrategyRow }) {
  return (
    <span className="flex flex-col items-end">
      <MoneyText value={row.total_pnl} signed />
      {typeof row.return_on_bucket_pct === "number" && (
        <span title="Total P&L over initial capital times the target">
          <Pct value={row.return_on_bucket_pct} signed />
        </span>
      )}
    </span>
  );
}

function Positions({ row }: { row: StrategyRow }) {
  if (row.positions_open === null) return null;
  return (
    <span className="flex flex-col items-end whitespace-nowrap">
      {row.positions_open}
      {(row.pending_orders ?? 0) > 0 && <span className="text-muted">+{row.pending_orders} pending</span>}
    </span>
  );
}

function LastDecision({ row }: { row: StrategyRow }) {
  const decision = row.last_decision;
  if (!decision) return <span className="text-muted">none yet</span>;
  const failed = decision.failed_checks ?? [];
  const rejected = decision.status === "rejected";
  return (
    <span className="flex flex-col" title={formatStamp(decision.at)}>
      <span className="flex items-center gap-1.5 whitespace-nowrap">
        {rejected && <StatusDot tone="fault" shape="alert" label="rejected" />}
        <span className="uppercase">{decision.action}</span> {decision.symbol} {decision.status}
      </span>
      <span className="whitespace-nowrap text-muted">
        {formatClock(decision.at)}
        {failed.length > 0 && `, failed: ${failed.map(humanize).join(", ")}`}
      </span>
    </span>
  );
}

function Calls({ row }: { row: StrategyRow }) {
  const calls = row.calls;
  if (!calls) return <span className="text-muted">no calls</span>;
  return (
    <span className="flex flex-col whitespace-nowrap" title={`Agent ${calls.agent}`}>
      <span>{calls.scored} scored</span>
      <span className="text-muted">
        {[calls.hit_rate !== null && `${formatPct(calls.hit_rate * 100, 0)} hit`, calls.brier !== null && `Brier ${calls.brier.toFixed(2)}`].filter(Boolean).join(", ")}
      </span>
    </span>
  );
}

function NextRun({ at }: { at: string | null | undefined }) {
  const now = useNow();
  if (!at) return <span className="whitespace-nowrap text-muted" title="No scheduled job runs this strategy">no job</span>;
  return (
    <time dateTime={at} title={formatStamp(at)} className="whitespace-nowrap">
      {formatRelative(at, now)}
    </time>
  );
}

/** "+1.44%" or "\u22120.36%": a change read aloud needs its sign. */
const signedPct = (value: number) => `${value > 0 ? "+" : value < 0 ? "\u2212" : ""}${formatPct(value, 2)}`;

function Trend({ row }: { row: StrategyRow }) {
  const values = row.sparkline ?? [];
  if (values.length < 2) return null;
  return <Sparkline values={values} width={56} height={20} label={`Cumulative return on the bucket, ${values.length} days, now ${signedPct(values[values.length - 1]!)}`} />;
}

const amount = (value: { amount: string | null } | null | undefined) => (value?.amount ? Number(value.amount) : undefined);

/** The board is about 1060 px wide in full. Narrower (the Desk at 1440 px, or any page beside
 * the docked chat) it leaves out columns that a strategy's own page repeats instead of hiding
 * the rest behind a scroll: the sparkline and the next run first, then the calls. */
const WIDE_ONLY = "hidden @min-[67rem]:table-cell";
const MID_ONLY = "hidden @min-[58rem]:table-cell";

const COLUMNS: Column<StrategyRow>[] = [
  { id: "strategy", header: "Strategy", primary: true, cell: (row) => <Name row={row} />, sortValue: (row) => row.key },
  { id: "allocation", header: "Allocation", primary: true, cell: (row) => <Allocation row={row} />, sortValue: (row) => row.target_pct ?? undefined },
  { id: "day", header: "Today", align: "right", cell: (row) => (row.day_pnl ? <MoneyText value={row.day_pnl} signed /> : null), sortValue: (row) => amount(row.day_pnl) },
  { id: "pnl", header: "Total P&L", primary: true, align: "right", cell: (row) => <Total row={row} />, sortValue: (row) => amount(row.total_pnl) ?? row.return_on_bucket_pct ?? undefined },
  { id: "trend", header: "Trend", cell: (row) => <Trend row={row} />, className: WIDE_ONLY },
  { id: "positions", header: "Positions", align: "right", cell: (row) => <Positions row={row} />, sortValue: (row) => row.positions_open ?? undefined },
  { id: "decision", header: "Last decision", cell: (row) => <LastDecision row={row} />, sortValue: (row) => row.last_decision?.at },
  { id: "calls", header: "Calls", cell: (row) => <Calls row={row} />, sortValue: (row) => row.calls?.scored, className: MID_ONLY },
  { id: "next", header: "Next run", cell: (row) => <NextRun at={row.next_run} />, sortValue: (row) => row.next_run ?? undefined, className: WIDE_ONLY },
];

/** One row per strategy, sortable; a row opens the strategy's page. Used by the Desk and by
 * the Strategies list. */
export function StrategyTable({ rows, empty }: { rows: readonly StrategyRow[]; empty?: { title: string; body: string } }) {
  const navigate = useNavigate();
  return (
    <DataTable
      label="Strategies"
      columns={COLUMNS}
      rows={rows}
      rowKey={(row) => row.key}
      onRowClick={(row) => void navigate({ to: "/strategies/$key", params: { key: row.key } })}
      rowActionLabel="Open strategy"
      empty={
        empty && (
          <div className="p-pad">
            <EmptyState compact title={empty.title}>
              {empty.body}
            </EmptyState>
          </div>
        )
      }
    />
  );
}
