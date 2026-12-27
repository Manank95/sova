import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { allocationHistoryQuery, allocationsQuery } from "../../api/queries";
import type { AllocationChange, AllocationRow, AllocationsOut } from "../../api/types";
import { formatPct, formatStamp } from "../../lib/format";
import { canControl, useStrategyAction } from "../../shell/controls";
import { useMe } from "../../shell/MeContext";
import { AllocationMeter, Button, DataTable, Disclosure, EmptyState, ErrorState, GLOSSARY, Icon, MoneyText, Panel, SkeletonRows, StackedBar, Stat, StatusDot, Term, type Column, type Part } from "../../ui";
import { strategyTitle } from "../strategies/strategyName";
import { statusLook } from "../strategies/strategyStatus";
import { BoundsDialog } from "./BoundsDialog";
import { capital, useStrategyName } from "./names";

const share = (value: number | null, digits = 0) => (value === null ? "none" : formatPct(value, digits));
/** Has money at work: trading, or paused while it still holds positions. */
const inUse = ({ allocation: a }: AllocationRow) => !a.virtual || (a.used_pct ?? 0) > 0;
const brief = (value: number) => formatPct(value, value % 1 === 0 ? 0 : 1);

function moved(points: number): string {
  if (Math.abs(points) < 0.005) return "The allocator has not moved it.";
  return `The allocator moved it ${points > 0 ? "up" : "down"} by ${Math.abs(points).toFixed(2)} points.`;
}

function columns(owner: boolean, onTarget: (strategy: string) => void): Column<AllocationRow>[] {
  const out: Column<AllocationRow>[] = [
    {
      id: "strategy",
      header: "Strategy",
      primary: true,
      width: "min-w-52",
      sortValue: (row) => row.name,
      cell: (row) => {
        const look = statusLook(row.status);
        return (
          <span className="flex min-w-0 items-start gap-2.5">
            <span className="mt-1.5 flex">
              <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
            </span>
            <span className="flex min-w-0 flex-col">
              <Link to="/strategies/$key" params={{ key: row.strategy }} title={row.name} className="font-ui text-ui font-semibold underline decoration-line underline-offset-4 hover:decoration-text">
                {strategyTitle(row.name, row.strategy)}
              </Link>
              <span className="text-muted">
                {row.strategy}
                {row.allocation.locked && ", reserved by the owner"}
              </span>
            </span>
          </span>
        );
      },
    },
    {
      id: "meter",
      header: "Invested, of what it may use",
      help: `A full bar is all the money this strategy may use now. ${GLOSSARY.effective.name}: ${GLOSSARY.effective.text}`,
      primary: true,
      width: "min-w-48",
      sortValue: (row) => row.allocation.used_pct ?? 0,
      cell: ({ allocation: a }) => (
        <AllocationMeter
          target={a.effective_pct}
          used={a.used_pct}
          detail={`${a.used_pct === null ? "The invested share is not available" : `${a.used_pct}% of the book invested`}, of ${a.effective_pct.toFixed(1)}% it may use. Owner's target ${a.target_pct}%, allowed range ${share(a.min_pct)} to ${share(a.max_pct)}.`}
        />
      ),
    },
    { id: "used", header: "Invested", help: GLOSSARY.used.text, align: "right", cell: (row) => <MoneyText value={row.allocation.used} /> },
    { id: "bucket", header: "May use", align: "right", cell: (row) => <MoneyText value={row.allocation.bucket} /> },
    { id: "target", header: "Target", help: GLOSSARY.target.text, primary: true, align: "right", sortValue: (row) => row.allocation.target_pct, cell: (row) => brief(row.allocation.target_pct) },
    {
      id: "range",
      header: "Allowed range",
      help: "The least and the most the target may be. The owner sets both.",
      align: "right",
      cell: ({ allocation: a }) => <span className="whitespace-nowrap">{a.min_pct === null && a.max_pct === null ? "not set" : `${share(a.min_pct)} to ${share(a.max_pct)}`}</span>,
    },
  ];
  if (owner) {
    out.push({
      id: "set",
      header: "Change",
      align: "right",
      blank: (row) => row.allocation.locked,
      cell: (row) => (row.allocation.locked ? <Icon name="lock" size={14} className="text-muted" /> : <Button onClick={() => onTarget(row.strategy)}>Set target</Button>),
    });
  }
  return out;
}

/** Why the target was adjusted, the stop limits, and (for the owner) the way to the bounds. */
function Detail({ row, owner, ranges, onBounds }: { row: AllocationRow; owner: boolean; ranges: AllocationsOut["bounds_limits"]; onBounds: () => void }) {
  const a = row.allocation;
  return (
    <div className="flex flex-col gap-4">
      <dl className="m-0 flex flex-wrap gap-x-12 gap-y-3">
        <Stat label="Adjusted target">{formatPct(a.effective_pct, 1)}</Stat>
        <Stat label="Minimum">{share(a.min_pct, 1)}</Stat>
        <Stat label="Maximum">{share(a.max_pct, 1)}</Stat>
        <Stat label="Stops after losing">{share(a.loss_limit_pct, 1)}</Stat>
        <Stat label="Stops after gaining">{share(a.profit_limit_pct, 1)}</Stat>
      </dl>
      <p className="m-0 max-w-[90ch] text-data text-muted">
        {moved(a.tilt_pts)}
        {a.rationale && ` Its reasons: ${a.rationale}.`}
        {a.virtual && (inUse(row) ? " This strategy is not trading, but it still holds positions." : " This strategy is not trading, so it uses no money.")}
      </p>
      {owner && !a.locked && (
        // Without the server's ranges the bounds cannot be checked here, so the change is not offered.
        <div>
          {ranges ? (
            <Button variant="danger" icon="warn" onClick={onBounds}>
              Change bounds
            </Button>
          ) : (
            <span className="text-data text-muted">The API did not send the allowed ranges, so bounds cannot be changed here.</span>
          )}
        </div>
      )}
    </div>
  );
}

/** The whole book on one bar: invested, promised to a strategy but not invested, outside every
 * target, and the reserve. Null when the server did not send every share it needs. */
function bookParts(data: AllocationsOut): Part[] | null {
  const live = data.rows.filter(inUse);
  if (data.budget_pct === null || live.length === 0 || live.some((row) => row.allocation.used_pct === null)) return null;
  const invested = live.reduce((sum, row) => sum + (row.allocation.used_pct ?? 0), 0);
  const waiting = live.reduce((sum, { allocation: a }) => sum + (a.virtual ? 0 : Math.max(0, a.effective_pct - (a.used_pct ?? 0))), 0);
  const reserve = Math.max(0, data.reserve_pct ?? 100 - data.budget_pct);
  const rest = 100 - invested - waiting - reserve;
  const part = (key: string, label: string, value: number, colour: string): Part => ({ key, label, value, figure: formatPct(value, 1), colour });
  return [
    part("invested", "Invested", invested, "var(--sv-accent)"),
    part("waiting", "Assigned to a strategy, not invested yet", waiting, "color-mix(in oklab, var(--sv-accent) 35%, var(--sv-surface))"),
    ...(rest > 0.1 ? [part("rest", "Not assigned", rest, "var(--sv-raised)")] : []),
    part("reserve", "Reserve", reserve, "var(--sv-line)"),
  ];
}

const FIELDS: readonly { name: "target_pct" | "min_pct" | "max_pct" | "loss_limit_pct" | "profit_limit_pct"; label: string }[] = [
  { name: "target_pct", label: "target" },
  { name: "min_pct", label: "minimum" },
  { name: "max_pct", label: "maximum" },
  { name: "loss_limit_pct", label: "loss limit" },
  { name: "profit_limit_pct", label: "profit limit" },
];

/** "target 5% → 10%" for each field that differs from the row this one replaced. */
function whatChanged(change: AllocationChange, previous: AllocationChange | undefined): string {
  if (!previous) return `first allocation: target ${share(change.target_pct, 1)}, bounds ${share(change.min_pct)} to ${share(change.max_pct)}`;
  const parts = FIELDS.filter((field) => change[field.name] !== previous[field.name]).map((field) => `${field.label} ${share(previous[field.name], 1)} → ${share(change[field.name], 1)}`);
  return parts.length > 0 ? parts.join(", ") : "same values, recorded again";
}

const PAGE = 10;

function History() {
  const nameOf = useStrategyName();
  const [limit, setLimit] = useState(PAGE);
  const { data, error, isPending, refetch } = useQuery(allocationHistoryQuery);
  if (isPending) return <SkeletonRows rows={4} label="Loading allocation history" />;
  if (error) return <ErrorState compact explanation={explainError(error, "Allocation history")} onRetry={() => void refetch()} />;
  if (data.length === 0) {
    return (
      <EmptyState compact title="No allocation has been recorded">
        Each target or bounds change is listed here with who made it and the reason given.
      </EmptyState>
    );
  }
  return (
    <>
      <ol aria-label="Allocation changes" className="m-0 list-none divide-y divide-line p-0">
        {data.slice(0, limit).map((change, index) => {
          const previous = data.slice(index + 1).find((older) => older.strategy === change.strategy);
          return (
            <li key={change.id} className="grid gap-x-6 gap-y-0.5 py-item first:pt-0 sm:grid-cols-[12rem_minmax(0,1fr)]">
              <time dateTime={change.effective_from} className="text-data text-muted">{formatStamp(change.effective_from)}</time>
              <span className="min-w-0">
                <span className="block text-ui">
                  <span className="font-semibold">{change.strategy ? nameOf(change.strategy) : "Owner reserve"}</span> {whatChanged(change, previous)}
                  {change.in_force && <span className="text-muted"> (in force)</span>}
                </span>
                <span className="block text-data text-muted">
                  by {change.set_by ?? change.set_by_kind}
                  {change.rationale && `. ${change.rationale}`}
                </span>
              </span>
            </li>
          );
        })}
      </ol>
      {data.length > limit && (
        <div className="mt-2 flex items-center gap-3 text-data text-muted">
          <Button onClick={() => setLimit((current) => current + PAGE)}>Show more</Button>
          {limit} of {data.length} changes shown
        </div>
      )}
    </>
  );
}

/** How the book is divided: one bar for all of it, one meter per strategy, and behind a click
 * the bounds, the allocator's reasons and the history of changes. */
export function Allocation() {
  const me = useMe();
  const owner = canControl(me);
  const act = useStrategyAction();
  const [editing, setEditing] = useState<string | null>(null);
  const { data, error, isPending, refetch } = useQuery(allocationsQuery);
  const rows = data?.rows ?? [];
  const live = rows.filter(inUse);
  const trading = live.filter((row) => !row.allocation.virtual).length;
  const idle = rows.filter((row) => !inUse(row));
  const parts = data ? bookParts(data) : null;
  const target = rows.find((row) => row.strategy === editing);

  const table = (label: string, shown: readonly AllocationRow[]) => (
    <DataTable
      label={label}
      columns={columns(owner, (strategy) => act({ kind: "target", key: strategy }))}
      rows={shown}
      rowKey={(row) => row.strategy}
      expandLabel="bounds and limits"
      expand={(row) => <Detail row={row} owner={owner} ranges={data?.bounds_limits} onBounds={() => setEditing(row.strategy)} />}
    />
  );

  return (
    <div className="flex animate-rise-in flex-col gap-gap">
      {isPending && (
        <Panel title="How the book is divided">
          <SkeletonRows rows={6} label="Loading allocations" />
        </Panel>
      )}
      {error && <ErrorState explanation={explainError(error, "Allocations")} onRetry={() => void refetch()} />}
      {data && rows.length === 0 && (
        <EmptyState title="No strategy has an allocation">
          Create the first with <code>sova paper init</code>.
        </EmptyState>
      )}
      {data && parts && (
        <Panel title="How the book is divided" hint="The full bar is everything the book is worth.">
          <StackedBar label={parts.map((part) => `${part.label} ${formatPct(part.value, 1)}`).join(", ")} parts={parts} total={100} />
          <div className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-data text-muted">
            <span>What the words mean:</span>
            <Term id="target" />
            <Term id="effective" />
            <Term id="used" />
            <Term id="reserve" />
          </div>
        </Panel>
      )}
      {live.length > 0 && (
        <Panel title="By strategy" meta={`${trading} with money to use${live.length > trading ? `, ${live.length - trading} paused with positions` : ""}`} hint="How much of its allowance each strategy has invested, as a share of the whole book." flush>
          {table("Allocations", live)}
        </Panel>
      )}
      {(data?.notes ?? []).map((note) => (
        <p key={note} className="m-0 flex items-start gap-1.5 text-data text-muted">
          <Icon name="info" size={14} className="mt-0.5 shrink-0 text-info" />
          {capital(note)}
        </p>
      ))}
      {idle.length > 0 && (
        <Disclosure boxed summary={`${idle.length} ${idle.length === 1 ? "strategy is" : "strategies are"} not trading and use no money`}>
          <div className="-m-pad">{table("Allocations of strategies that are not trading", idle)}</div>
        </Disclosure>
      )}
      <Disclosure boxed summary="What changed and why">
        <History />
      </Disclosure>
      {target && data?.bounds_limits && <BoundsDialog key={target.strategy} row={target} limits={data.bounds_limits} onClose={() => setEditing(null)} />}
    </div>
  );
}
