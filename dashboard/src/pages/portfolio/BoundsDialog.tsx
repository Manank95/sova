import { useState } from "react";
import { setBounds } from "../../api/mutate";
import type { AllocationRow, AllocationsOut, BoundsValues } from "../../api/types";
import { useControl } from "../../shell/controls";
import { GuardedDialog, TextField } from "../../ui";

const show = (value: number | null) => (value === null ? "not set" : `${value}%`);
/** A blank optional field clears the limit; anything else must be a number. */
const optional = (text: string): number | null | undefined => (text.trim() === "" ? null : Number.isFinite(Number(text)) ? Number(text) : undefined);

const LABELS: Record<keyof BoundsValues, string> = {
  min_pct: "Minimum",
  max_pct: "Maximum",
  loss_limit_pct: "Loss limit",
  profit_limit_pct: "Profit limit",
};

/**
 * The guarded change of one strategy's allocation bounds. It sends the four values this
 * screen showed as `expected`, so a stale screen cannot overwrite a newer change, and the
 * strategy key the owner typed.
 */
type Limits = NonNullable<AllocationsOut["bounds_limits"]>;
const within = (value: number, range: { min: number; max: number }) => value >= range.min && value <= range.max;

export function BoundsDialog({ row, limits, onClose }: { row: AllocationRow; limits: Limits; onClose: () => void }) {
  const control = useControl();
  const live: BoundsValues = {
    min_pct: row.allocation.min_pct,
    max_pct: row.allocation.max_pct,
    loss_limit_pct: row.allocation.loss_limit_pct,
    profit_limit_pct: row.allocation.profit_limit_pct,
  };
  // What the dialog showed when it opened. `expected` is this, never the refetched row: if the
  // row moves underneath, the server's 409 must still be able to fire.
  const [current] = useState(live);
  const [target] = useState(row.allocation.target_pct);
  const names = Object.keys(LABELS) as (keyof BoundsValues)[];
  const moved = names.filter((name) => live[name] !== current[name]);
  const text = (value: number | null) => (value === null ? "" : String(value));
  const [min, setMin] = useState(text(current.min_pct));
  const [max, setMax] = useState(text(current.max_pct));
  const [loss, setLoss] = useState(text(current.loss_limit_pct));
  const [profit, setProfit] = useState(text(current.profit_limit_pct));

  const next = { min_pct: optional(min), max_pct: optional(max), loss_limit_pct: optional(loss), profit_limit_pct: optional(profit) };
  const lo = next.min_pct;
  const hi = next.max_pct;
  // The allowed ranges are the server's (`bounds_limits`), not numbers kept here.
  const boundsOk = typeof lo === "number" && typeof hi === "number" && within(lo, limits.min_pct) && within(hi, limits.max_pct) && lo <= hi && target >= lo && target <= hi;
  const limitOk = (value: number | null | undefined, range: { min: number; max: number }) => value === null || (typeof value === "number" && within(value, range));
  const limitsOk = limitOk(next.loss_limit_pct, limits.loss_limit_pct) && limitOk(next.profit_limit_pct, limits.profit_limit_pct);
  const changed = names.filter((name) => next[name] !== undefined && next[name] !== current[name]);
  const ready = boundsOk && limitsOk && changed.length > 0;

  return (
    <GuardedDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Change the bounds of ${row.strategy}`}
      description={`The bounds decide how far the allocator and a target change may move ${row.strategy}; the loss and profit limits decide when its bucket stops. The target, ${target}%, must stay inside the new bounds.`}
      confirmLabel="Change bounds"
      typeToConfirm={row.strategy}
      ready={ready}
      stale={(moved.length > 0 || row.allocation.target_pct !== target) && `Now: ${names.map((name) => `${LABELS[name].toLowerCase()} ${show(live[name])}`).join(", ")}; target ${row.allocation.target_pct}%.`}
      onConfirm={(reason, attemptKey) =>
        control(
          setBounds(row.strategy, {
            min_pct: lo as number,
            max_pct: hi as number,
            loss_limit_pct: next.loss_limit_pct ?? null,
            profit_limit_pct: next.profit_limit_pct ?? null,
            expected: current,
            confirm: row.strategy,
            reason,
          }),
          attemptKey,
          `Changed the bounds of ${row.strategy}`,
        )
      }
    >
      <div className="grid grid-cols-2 gap-gap">
        <TextField label="Minimum, percent of equity" type="number" min={limits.min_pct.min} max={limits.min_pct.max} value={min} onChange={setMin} />
        <TextField label="Maximum, percent of equity" type="number" min={limits.max_pct.min} max={limits.max_pct.max} value={max} onChange={setMax} />
        <TextField label="Loss limit, percent of bucket" type="number" min={limits.loss_limit_pct.min} max={limits.loss_limit_pct.max} value={loss} onChange={setLoss} help="Blank means no limit." />
        <TextField label="Profit limit, percent of bucket" type="number" min={limits.profit_limit_pct.min} max={limits.profit_limit_pct.max} value={profit} onChange={setProfit} help="Blank means no limit." />
      </div>
      <div aria-label="What will change" className="rounded-control border border-line p-2 font-data text-data">
        {changed.length === 0 ? (
          <span className="text-muted">Nothing is changed yet.</span>
        ) : (
          changed.map((name) => (
            <p key={name} className="m-0">
              {LABELS[name]}: {show(current[name])} <span aria-hidden="true">→</span>
              <span className="sr-only"> changes to </span> {show(next[name] as number | null)}
            </p>
          ))
        )}
        {!boundsOk && <p className="m-0 mt-1 text-muted">The minimum must not exceed the maximum, the minimum within {limits.min_pct.min} to {limits.min_pct.max} and the maximum within {limits.max_pct.min} to {limits.max_pct.max}, with the target between them.</p>}
        {boundsOk && !limitsOk && <p className="m-0 mt-1 text-muted">A loss limit is {limits.loss_limit_pct.min} to {limits.loss_limit_pct.max}; a profit limit is {limits.profit_limit_pct.min} to {limits.profit_limit_pct.max}.</p>}
      </div>
    </GuardedDialog>
  );
}
