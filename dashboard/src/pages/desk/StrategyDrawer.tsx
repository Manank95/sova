import type { ReactNode } from "react";
import type { StrategyRow } from "../../api/types";
import { formatPct, formatStamp, humanize } from "../../lib/format";
import { Badge, Drawer, MoneyText, Pct, RangeBar, StatusDot } from "../../ui";
import { statusLook } from "./strategyStatus";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line py-1.5 last:border-b-0">
      <dt className="shrink-0 text-muted">{label}</dt>
      <dd className="m-0 min-w-0 text-right font-data">{children}</dd>
    </div>
  );
}

const share = (value: number | null | undefined, digits = 0) => (typeof value === "number" ? formatPct(value, digits) : "—");

interface StrategyDrawerProps {
  /** The row to show; null closes the drawer. */
  row: StrategyRow | null;
  onClose: () => void;
}

/** What the board knows about one strategy. The full strategy page replaces this in M1. */
export function StrategyDrawer({ row, onClose }: StrategyDrawerProps) {
  if (!row) return null;
  const look = statusLook(row.status);
  const decision = row.last_decision;
  const failed = decision?.failed_checks ?? [];
  const flags = row.flags ?? [];
  return (
    <Drawer open onOpenChange={(open) => !open && onClose()} title={row.key} description={row.name}>
      <dl className="m-0 text-ui">
        <Field label="Status">
          <span className="inline-flex items-center gap-1.5">
            <StatusDot tone={look.tone} shape={look.shape} label={look.label} />
            {look.label}
          </span>
        </Field>
        <Field label="Family">{humanize(row.family)}</Field>
        <Field label="Markets">{row.markets.join(", ")}</Field>
        <Field label="Allocation target">
          {share(row.target_pct)} <span className="text-muted">within {share(row.min_pct)} to {share(row.max_pct)}</span>
        </Field>
        <Field label="In use">
          <span className="flex items-center justify-end gap-2">
            <span className="w-28">
              <RangeBar value={row.used_pct} target={row.target_pct} min={row.min_pct} max={row.max_pct} scaleMax={100} label={`${share(row.used_pct, 1)} of equity in use`} />
            </span>
            {share(row.used_pct, 1)} of equity
          </span>
        </Field>
        <Field label="Exposure">
          <MoneyText value={row.exposure} />
        </Field>
        <Field label="Total P&L">
          <MoneyText value={row.total_pnl} signed />
        </Field>
        <Field label="Return on bucket">
          <Pct value={row.return_on_bucket_pct} signed />
        </Field>
        {row.positions_open !== null && <Field label="Open positions">{row.positions_open}</Field>}
        {row.pending_orders !== null && <Field label="Pending orders">{row.pending_orders}</Field>}
        <Field label="Last decision">
          {decision ? (
            <>
              <span className="uppercase">{decision.action}</span> {decision.symbol} {decision.status}
              <span className="block text-muted">{formatStamp(decision.at)}</span>
              {failed.length > 0 && <span className="block">Failed checks: {failed.map(humanize).join(", ")}</span>}
            </>
          ) : (
            "none yet"
          )}
        </Field>
        <Field label="Calls">
          {row.calls ? (
            <>
              {row.calls.scored} scored by {row.calls.agent}
              <span className="block text-muted">
                hit rate {row.calls.hit_rate === null ? "—" : formatPct(row.calls.hit_rate * 100, 0)}, Brier{" "}
                {row.calls.brier === null ? "—" : row.calls.brier.toFixed(3)}
              </span>
            </>
          ) : (
            "this strategy makes no scored calls"
          )}
        </Field>
        <Field label="Flags">
          {flags.length > 0 ? (
            <span className="flex flex-wrap justify-end gap-1">
              {flags.map((flag) => (
                <Badge key={flag} tone="signal">
                  {humanize(flag)}
                </Badge>
              ))}
            </span>
          ) : (
            "none"
          )}
        </Field>
      </dl>
      <p className="mt-4 mb-0 text-data text-muted">
        Positions, decisions with their risk checks, performance against the benchmark and the pause and flatten controls arrive
        with the strategy page in milestone M1.
      </p>
    </Drawer>
  );
}
