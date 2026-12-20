import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { explainError } from "../../api/errors";
import { allocationHistoryQuery, allocationsQuery } from "../../api/queries";
import type { AllocationChange, AllocationRow, AllocationsOut } from "../../api/types";
import { formatPct, formatStamp } from "../../lib/format";
import { canControl, useStrategyAction } from "../../shell/controls";
import { useMe } from "../../shell/MeContext";
import { AllocationBar, Button, EmptyState, ErrorState, Icon, MoneyText, Panel, SkeletonRows, StatusDot } from "../../ui";
import { statusLook } from "../strategies/strategyStatus";
import { BoundsDialog } from "./BoundsDialog";

const share = (value: number | null, digits = 0) => (value === null ? "none" : formatPct(value, digits));
const tilt = (points: number) => (Math.abs(points) < 0.005 ? "no tilt" : `tilt ${points > 0 ? "+" : "\u2212"}${Math.abs(points).toFixed(2)} pts`);

function Row({ row, scaleMax, owner, ranges }: { row: AllocationRow; scaleMax: number; owner: boolean; ranges: AllocationsOut["bounds_limits"] }) {
  const act = useStrategyAction();
  const [limits, setLimits] = useState(false);
  const [editing, setEditing] = useState(false);
  const a = row.allocation;
  const look = statusLook(row.status);
  const editable = owner && !a.locked;
  // Without the server's ranges the bounds cannot be checked here, so the change is not offered.
  return (
    <li className="flex flex-col gap-1.5 py-2.5">
      <div className="grid items-center gap-x-4 gap-y-1.5 lg:grid-cols-[minmax(0,15rem)_minmax(0,1fr)_minmax(0,24rem)]">
        <div className="flex min-w-0 items-center gap-2">
          <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
          <Link to="/strategies/$key" params={{ key: row.strategy }} className="truncate text-ui font-semibold underline decoration-line underline-offset-2 hover:decoration-text">
            {row.strategy}
          </Link>
          {a.locked && (
            <span className="inline-flex items-center gap-1 text-data text-muted">
              <Icon name="lock" size={12} /> owner-reserved
            </span>
          )}
        </div>
        <AllocationBar
          target={a.target_pct}
          min={a.min_pct}
          max={a.max_pct}
          effective={a.effective_pct}
          used={a.used_pct}
          scaleMax={scaleMax}
          label={`${row.strategy}: target ${a.target_pct}%, bounds ${share(a.min_pct)} to ${share(a.max_pct)}, ${tilt(a.tilt_pts)}, effective ${a.effective_pct.toFixed(1)}%, ${a.used_pct === null ? "share in use not available" : `${a.used_pct}% of equity in use`}`}
        />
        <p className="m-0 font-data text-data">
          {formatPct(a.target_pct, 1)} target <span className="text-muted">in {share(a.min_pct)} to {share(a.max_pct)},</span> {tilt(a.tilt_pts)}, {formatPct(a.effective_pct, 1)} effective
        </p>
      </div>
      <p className="m-0 font-data text-data text-muted lg:pl-[16rem]">
        Bucket <MoneyText value={a.bucket} className="text-text" />, in use <MoneyText value={a.used} className="text-text" />
        {typeof a.used_of_bucket_pct === "number" && ` (${formatPct(a.used_of_bucket_pct, 0)} of the bucket)`}
        {a.virtual && ". Not trading: on paper only, deploys nothing"}
        {a.rationale && `. ${a.rationale}`}
      </p>
      {editable && (
        <div className="flex flex-wrap items-center gap-2 lg:pl-[16rem]">
          <Button onClick={() => act({ kind: "target", key: row.strategy })}>Set target</Button>
          <Button variant="ghost" aria-expanded={limits} icon={limits ? "chevronDown" : "chevronRight"} onClick={() => setLimits((open) => !open)}>
            Bounds and limits
          </Button>
        </div>
      )}
      {editable && limits && (
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-control border border-line p-2 lg:ml-[16rem]">
          <p className="m-0 font-data text-data">
            Minimum {share(a.min_pct, 1)}, maximum {share(a.max_pct, 1)}, loss limit {share(a.loss_limit_pct, 1)}, profit limit {share(a.profit_limit_pct, 1)}
          </p>
          {ranges ? (
            <Button variant="danger" icon="warn" onClick={() => setEditing(true)}>
              Change bounds
            </Button>
          ) : (
            <span className="text-data text-muted">The API did not send the allowed ranges, so bounds cannot be changed here.</span>
          )}
        </div>
      )}
      {editing && ranges && <BoundsDialog row={row} limits={ranges} onClose={() => setEditing(false)} />}
    </li>
  );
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
  return parts.length > 0 ? parts.join(", ") : "same values, re-recorded";
}

function History() {
  const { data, error, isPending, refetch } = useQuery(allocationHistoryQuery);
  return (
    <Panel title="What changed and why" meta={data && data.length > 0 ? `${data.length} changes, newest first` : undefined}>
      {isPending && <SkeletonRows rows={4} label="Loading allocation history" />}
      {error && <ErrorState compact explanation={explainError(error, "Allocation history")} onRetry={() => void refetch()} />}
      {data && data.length === 0 && (
        <EmptyState compact title="No allocation has been recorded">
          Each target or bounds change is listed here with who made it and the reason given.
        </EmptyState>
      )}
      {data && data.length > 0 && (
        <ol className="m-0 max-h-[28rem] list-none divide-y divide-line overflow-auto p-0">
          {data.map((change, index) => {
            const previous = data.slice(index + 1).find((older) => older.strategy === change.strategy);
            return (
              <li key={change.id} className="flex flex-col gap-0.5 py-2">
                <p className="m-0 text-ui">
                  <span className="font-semibold">{change.strategy ?? "Owner reserve"}</span> <span className="font-data text-data">{whatChanged(change, previous)}</span>
                  {change.in_force && <span className="text-data text-muted"> (in force)</span>}
                </p>
                <p className="m-0 text-data text-muted">
                  {formatStamp(change.effective_from)} by {change.set_by ?? change.set_by_kind}
                  {change.rationale && `. ${change.rationale}`}
                </p>
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}

/** One bar per strategy: the bounds as locks, the owner's target, the allocator's tilt, what
 * is effective and what is in use (plan §6.3), then the history of changes. */
export function Allocation() {
  const me = useMe();
  const { data, error, isPending, refetch } = useQuery(allocationsQuery);
  const rows = data?.rows ?? [];
  const scaleMax = Math.max(10, ...rows.map((row) => Math.max(row.allocation.max_pct ?? 0, row.allocation.effective_pct, row.allocation.target_pct))) * 1.05;
  return (
    <div className="flex flex-col gap-gap">
      <Panel
        title="Allocation"
        meta={data ? `targets of trading strategies sum to ${formatPct(data.targets_sum_pct, 1)}; ${data.budget_pct === null ? "no budget" : formatPct(data.budget_pct, 1)} of equity is outside the reserve` : undefined}
      >
        {isPending && <SkeletonRows rows={6} label="Loading allocations" />}
        {error && <ErrorState compact explanation={explainError(error, "Allocations")} onRetry={() => void refetch()} />}
        {data && rows.length === 0 && (
          <EmptyState compact title="No strategy has an allocation">
            Create the first with <code>sova paper init</code>.
          </EmptyState>
        )}
        {rows.length > 0 && (
          <>
            <p className="m-0 mb-1 flex flex-wrap gap-x-5 gap-y-0.5 text-data text-muted">
              <span>Scale: percent of equity, 0 to {scaleMax.toFixed(0)}.</span>
              <span>Tall tick: owner target. Short ticks: minimum and maximum. Fill: in use. Lower segment: the allocator's tilt from target to effective.</span>
            </p>
            <ul aria-label="Allocations" className="m-0 list-none divide-y divide-line p-0">
              {rows.map((row) => (
                <Row key={row.strategy} row={row} scaleMax={scaleMax} owner={canControl(me)} ranges={data?.bounds_limits} />
              ))}
            </ul>
          </>
        )}
        {(data?.notes ?? []).map((note) => (
          <p key={note} className="m-0 mt-2 flex items-start gap-1.5 text-data text-muted">
            <Icon name="info" size={14} className="mt-px shrink-0 text-info" />
            {note}
          </p>
        ))}
      </Panel>
      <History />
    </div>
  );
}
