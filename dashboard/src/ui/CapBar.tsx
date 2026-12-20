interface CapBarProps {
  /** The filled length, in the same unit as `cap` and `scaleMax` (percent). */
  value: number;
  /** The limit, drawn as a tick. Null when no cap applies. */
  cap: number | null;
  /** The value at the right edge. */
  scaleMax: number;
  /** The value has passed the cap: the fill takes the fault colour (the row also says so). */
  over?: boolean;
  /** The same facts in words. */
  label: string;
}

/** A horizontal bar measured against a limit. Own SVG on token utilities; stretches. */
export function CapBar({ value, cap, scaleMax, over = false, label }: CapBarProps) {
  const x = (mark: number) => Math.min(100, Math.max(0, (mark / scaleMax) * 100));
  return (
    <svg viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label={label} className="block h-2.5 w-full min-w-24">
      <rect x="0" y="3" width="100" height="4" className="fill-raised" />
      {value > 0 && <rect x="0" y="3" width={Math.max(0.6, x(value))} height="4" className={over ? "fill-fault" : "fill-accent"} />}
      {cap !== null && <rect data-role="cap" x={x(cap) - 0.4} y="0" width="0.8" height="10" className="fill-text" />}
    </svg>
  );
}
