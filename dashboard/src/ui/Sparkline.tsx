import { scaleLinear } from "d3-scale";
import { line } from "d3-shape";

interface SparklineProps {
  values: readonly number[];
  /** What the line shows, for screen readers: "Equity, last 30 sessions". */
  label: string;
  width?: number;
  height?: number;
}

/**
 * A trend line without axes, on d3-scale and d3-shape. The stroke takes the direction of first
 * to last value; the colours are token utilities, so the line follows the theme.
 */
export function Sparkline({ values, label, width = 96, height = 24 }: SparklineProps) {
  if (values.length < 2) return null;
  const pad = 2;
  const x = scaleLinear([0, values.length - 1], [pad, width - pad]);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const y = scaleLinear(lo === hi ? [lo - 1, hi + 1] : [lo, hi], [height - pad, pad]);
  const path = line<number>((_, i) => x(i), (value) => y(value))([...values]) ?? "";
  const last = values[values.length - 1]!;
  const up = last >= values[0]!;
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
      <path d={path} fill="none" strokeWidth="1.5" strokeLinejoin="round" className={up ? "stroke-gain" : "stroke-loss"} />
      <circle cx={x(values.length - 1)} cy={y(last)} r="2" className={up ? "fill-gain" : "fill-loss"} />
    </svg>
  );
}
