interface AllocationBarProps {
  target: number;
  min: number | null;
  max: number | null;
  /** Target plus the allocator's tilt. */
  effective: number;
  /** Share of equity in use. */
  used: number | null;
  /** The value at the right edge, shared by every bar in a list so they compare. */
  scaleMax: number;
  /** The same facts in words. */
  label: string;
}

/**
 * One strategy's allocation on a percent-of-equity scale: the allowed band with a lock tick at
 * each bound, the owner's target as a tall tick, the tilt as a segment from target to
 * effective, and what is in use as the fill. Own SVG on token utilities; stretches.
 */
export function AllocationBar({ target, min, max, effective, used, scaleMax, label }: AllocationBarProps) {
  const x = (mark: number) => Math.min(100, Math.max(0, (mark / scaleMax) * 100));
  const from = Math.min(x(target), x(effective));
  const tilt = Math.abs(x(effective) - x(target));
  return (
    <svg viewBox="0 0 100 14" preserveAspectRatio="none" role="img" aria-label={label} className="block h-3.5 w-full min-w-32">
      <rect x="0" y="6.5" width="100" height="1" className="fill-line" />
      {min !== null && max !== null && max > min && <rect x={x(min)} y="4" width={x(max) - x(min)} height="6" className="fill-raised" />}
      {used !== null && used > 0 && <rect x="0" y="5" width={Math.max(0.6, x(used))} height="4" className="fill-accent" />}
      {tilt > 0.2 && <rect data-role="tilt" x={from} y="11" width={tilt} height="2" className={effective >= target ? "fill-gain" : "fill-loss"} />}
      {min !== null && <rect data-role="lock" x={x(min)} y="2" width="0.7" height="10" className="fill-muted" />}
      {max !== null && <rect data-role="lock" x={x(max) - 0.7} y="2" width="0.7" height="10" className="fill-muted" />}
      <rect data-role="target" x={x(target) - 0.5} y="0" width="1" height="14" className="fill-text" />
    </svg>
  );
}
