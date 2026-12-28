import { useNavigate } from "@tanstack/react-router";
import type { StrategyRow } from "../../api/types";
import { formatPct, formatRelative, formatShortStamp, formatStamp, humanize } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import type { ReactNode } from "react";
import { Accuracy, AllocationMeter, Badge, countOf, DataTable, EmptyState, GLOSSARY, MoneyText, Pct, Sparkline, StatusDot, type Column } from "../../ui";
import { strategyMethod, strategyTitle } from "./strategyName";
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
  return `${pct(row.used_pct, 1)} of the book is invested. Target ${pct(row.target_pct)}${effective === null ? "" : `, adjusted to ${pct(effective, 1)} by the allocator`}, limits ${pct(row.min_pct)} to ${pct(row.max_pct)}`;
}

function Name({ row }: { row: StrategyRow }) {
  const look = statusLook(row.status);
  const flags = row.flags ?? [];
  return (
    <span className="flex min-w-0 items-start gap-2.5">
      <span className="flex h-5 items-center">
        <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
      </span>
      <span className="flex min-w-0 flex-col">
        <span className="flex items-center gap-2">
          <span className="max-w-72 truncate text-ui font-semibold" title={row.name}>
            {strategyTitle(row.name, row.key)}
          </span>
          {flags.slice(0, 2).map((flag) => (
            <Badge key={flag} tone="signal">
              {humanize(flag)}
            </Badge>
          ))}
          {flags.length > 2 && <span className="text-muted" title={flags.slice(2).map(humanize).join(", ")}>+{flags.length - 2}</span>}
        </span>
        <span className="text-muted">{row.key}</span>
      </span>
    </span>
  );
}

function Allocation({ row }: { row: StrategyRow }) {
  return <AllocationMeter target={effectiveOf(row) ?? row.target_pct} used={row.used_pct} detail={allocationLabel(row)} />;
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
    <span className="flex max-w-56 flex-col" title={formatStamp(decision.at)}>
      <span className="truncate">
        <span className="inline-block first-letter:uppercase">{decision.action}</span> {decision.symbol}
      </span>
      <span className="flex items-center gap-1.5 text-muted">
        {rejected && <StatusDot tone="fault" shape="alert" label="refused" />}
        <span className="truncate">{rejected ? `refused${failed.length > 0 ? `: ${failed.map(humanize).join(", ")}` : ""}` : `${decision.status}, ${formatShortStamp(decision.at)}`}</span>
      </span>
    </span>
  );
}

function NextRun({ at }: { at: string | null | undefined }) {
  const now = useNow();
  if (!at) return <span className="whitespace-nowrap text-muted" title="No scheduled job runs this strategy">not scheduled</span>;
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
  return <Sparkline values={values} width={88} height={24} label={`Cumulative return on the bucket, ${values.length} days, now ${signedPct(values[values.length - 1]!)}`} />;
}

const amount = (value: { amount: string | null } | null | undefined) => (value?.amount ? Number(value.amount) : undefined);

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-data text-muted">{label}</dt>
      <dd className="m-0 mt-0.5 text-data">{children}</dd>
    </div>
  );
}

/** What the row leaves out, under its arrow: the limits, the schedule and the calls. */
function Details({ row }: { row: StrategyRow }) {
  const method = strategyMethod(row.name);
  const calls = row.calls;
  const effective = effectiveOf(row);
  return (
    <div className="flex flex-col gap-3 py-1">
      {method && <p className="m-0 max-w-measure text-ui">{method}</p>}
      <dl className="m-0 grid grid-cols-2 gap-x-8 gap-y-3 sm:grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))]">
        <Fact label="Status">{statusLook(row.status).label}</Fact>
        {(row.flags ?? []).length > 0 && <Fact label="Flags">{(row.flags ?? []).map(humanize).join(", ")}</Fact>}
        <Fact label="Markets">{row.markets.join(", ")}</Fact>
        <Fact label="Target">
          {pct(row.target_pct)}
          {effective !== null && <span data-effective className="text-muted"> adjusted to {pct(effective, 1)}</span>}
        </Fact>
        <Fact label="Limits">
          {pct(row.min_pct)} to {pct(row.max_pct)}
        </Fact>
        <Fact label="Next run">
          <NextRun at={row.next_run} />
        </Fact>
        <Fact label="Last decision">
          <LastDecision row={row} />
        </Fact>
        <Fact label="Calls">{calls && calls.hit_rate !== null ? `${countOf(calls.hit_rate, calls.scored)} came true` : "none checked yet"}</Fact>
        {calls && (
          <Fact label={GLOSSARY.accuracy.name}>
            <Accuracy brier={calls.brier} scored={calls.scored} subject={strategyTitle(row.name, row.key)} />
          </Fact>
        )}
      </dl>
    </div>
  );
}

/** The table's scroll box is a container: beside the docked chat the trend and then the
 * position count leave the row instead of pushing the rest behind a scroll. */
const WIDE_ONLY = "hidden @min-[68rem]:table-cell";
const DECISION_ONLY = "hidden @min-[60rem]:table-cell";
const MID_ONLY = "hidden @min-[48rem]:table-cell";

const COLUMNS: Column<StrategyRow>[] = [
  { id: "strategy", header: "Strategy", primary: true, cell: (row) => <Name row={row} />, sortValue: (row) => strategyTitle(row.name, row.key) },
  { id: "allocation", header: "Invested", help: `${GLOSSARY.used.text} A full bar is all it may use: ${GLOSSARY.effective.text.toLowerCase()}`, primary: true, width: "w-48", cell: (row) => <Allocation row={row} />, sortValue: (row) => row.used_pct ?? undefined },
  { id: "day", header: "Today", live: true, align: "right", cell: (row) => (row.day_pnl ? <MoneyText value={row.day_pnl} signed /> : null), sortValue: (row) => amount(row.day_pnl) },
  { id: "pnl", header: "Total result", live: true, help: "Profit or loss since the strategy started, in money and as a share of the money it was assigned.", primary: true, align: "right", cell: (row) => <Total row={row} />, sortValue: (row) => amount(row.total_pnl) ?? row.return_on_bucket_pct ?? undefined },
  { id: "trend", header: "Last 30 days", cell: (row) => <Trend row={row} />, className: WIDE_ONLY },
  { id: "positions", header: "Positions", live: true, align: "right", cell: (row) => <Positions row={row} />, sortValue: (row) => row.positions_open ?? undefined, className: MID_ONLY },
  { id: "decision", header: "Last decision", cell: (row) => <LastDecision row={row} />, sortValue: (row) => row.last_decision?.at, className: DECISION_ONLY },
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
      expand={(row) => <Details row={row} />}
      expandLabel="strategy details"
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
