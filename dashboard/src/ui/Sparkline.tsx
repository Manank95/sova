interface SparklineProps {
  values: readonly number[];
  /** What the line shows, for screen readers: "Equity, last 30 sessions". */
  label: string;
  width?: number;
  height?: number;
}

const STROKE = { gain: "stroke-gain", loss: "stroke-loss", flat: "stroke-muted" };
const DOT = { gain: "fill-gain", loss: "fill-loss", flat: "fill-muted" };

/**
 * A trend line without axes. Two linear maps and a polyline, written out so the strategy board
 * does not pull a scale library into the first load. The stroke takes the direction of first
 * to last value, grey when they are equal; the colours are token utilities, so the line follows the theme.
 */
export function Sparkline({ values, label, width = 96, height = 24 }: SparklineProps) {
  if (values.length < 2) return null;
  const pad = 2;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 2;
  const base = hi === lo ? lo - 1 : lo;
  const x = (index: number) => pad + (index / (values.length - 1)) * (width - 2 * pad);
  const y = (value: number) => height - pad - ((value - base) / span) * (height - 2 * pad);
  const path = values.map((value, index) => `${index === 0 ? "M" : "L"}${x(index).toFixed(2)},${y(value).toFixed(2)}`).join("");
  const last = values[values.length - 1]!;
  const tone = last > values[0]! ? "gain" : last < values[0]! ? "loss" : "flat";
  return (
    <svg width={width} height={height} className="h-auto max-w-full" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
      <path d={path} fill="none" strokeWidth="1.5" strokeLinejoin="round" className={STROKE[tone]} />
      <circle cx={x(values.length - 1)} cy={y(last)} r="2" className={DOT[tone]} />
    </svg>
  );
}
