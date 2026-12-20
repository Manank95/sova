interface RangeBarProps {
  /** The filled length: how much is used. */
  value: number | null | undefined;
  /** A tick: the target. */
  target?: number | null;
  /** The allowed band, drawn behind the fill. */
  min?: number | null;
  max?: number | null;
  /** The value at the right edge; defaults to just past the largest mark. */
  scaleMax?: number;
  /** The same facts in words, for screen readers. */
  label: string;
}

/**
 * A horizontal bar with an allowed band and a target tick: an allocation target inside its
 * min-max bounds with the share in use. Own SVG; colours are token utilities, which resolve
 * to the CSS variables at paint time, so the mark follows the theme with no re-render.
 * Stretches to its container.
 */
export function RangeBar({ value, target, min, max, scaleMax, label }: RangeBarProps) {
  const marks = [value, target, min, max].filter((mark): mark is number => typeof mark === "number");
  const top = scaleMax ?? Math.max(1, ...marks) * 1.1;
  const x = (mark: number) => Math.min(100, Math.max(0, (mark / top) * 100));
  const bandFrom = typeof min === "number" ? x(min) : 0;
  const bandTo = typeof max === "number" ? x(max) : 0;
  return (
    <svg viewBox="0 0 100 8" preserveAspectRatio="none" role="img" aria-label={label} className="block h-2 w-full min-w-16">
      <rect x="0" y="3.5" width="100" height="1" className="fill-line" />
      {bandTo > bandFrom && <rect x={bandFrom} y="1.5" width={bandTo - bandFrom} height="5" className="fill-line" />}
      {typeof value === "number" && value > 0 && <rect x="0" y="2.5" width={Math.max(1, x(value))} height="3" className="fill-accent" />}
      {typeof target === "number" && <rect x={x(target) - 0.75} y="0" width="1.5" height="8" className="fill-text" />}
    </svg>
  );
}
