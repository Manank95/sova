import { Tooltip } from "./Tooltip";

interface AllocationMeterProps {
  /** Share of the book this strategy may use, after the allocator's adjustment. */
  target: number | null | undefined;
  used: number | null | undefined;
  /** The detail in words: limits, owner's target. */
  detail: string;
}

const show = (value: number) => `${value.toFixed(value < 10 && value % 1 !== 0 ? 1 : 0)}%`;

/** How much of its allowance a strategy has invested: a full bar is all of it. */
export function AllocationMeter({ target, used, detail }: AllocationMeterProps) {
  const limit = target ?? 0;
  const spent = used ?? 0;
  if (limit <= 0 && spent <= 0) return <span className="text-data text-muted">no money assigned</span>;
  const share = limit > 0 ? Math.min(100, (spent / limit) * 100) : 100;
  return (
    <Tooltip content={detail}>
      <span tabIndex={0} role="img" aria-label={detail} className="block w-full max-w-44 min-w-28">
        <span className="flex items-baseline justify-between gap-2 whitespace-nowrap">
          <span className="font-data">{typeof used === "number" ? show(used) : "not known"}</span>
          <span className="text-meta text-muted">of {show(limit)}</span>
        </span>
        <span className="mt-1 block h-1.5 bg-line">
          <span className={spent > limit ? "block h-full bg-signal" : "block h-full bg-accent"} style={{ width: `${share}%` }} />
        </span>
      </span>
    </Tooltip>
  );
}
