import { direction, formatPct, signPrefix, type Direction } from "../lib/format";
import { cx } from "./cx";

const TONE: Record<Direction, string> = { up: "text-gain", down: "text-loss", flat: "text-muted" };

interface PctProps {
  /** Percent units (0.31 is 0.31%). Null renders a dash: the server had no value. */
  value: number | null | undefined;
  /** A change: shows ▲ + or ▼ − and tints it. Unsigned is a share (deployed 21%). */
  signed?: boolean;
  digits?: number;
  className?: string;
}

export function Pct({ value, signed = false, digits, className }: PctProps) {
  if (value === null || value === undefined) {
    return (
      <span className={cx("text-muted", className)}>
        <span aria-hidden="true">—</span>
        <span className="sr-only">no value</span>
      </span>
    );
  }
  if (!signed) return <span className={className}>{formatPct(value, digits ?? 0)}</span>;
  const dir = direction(value);
  return (
    <span className={cx("whitespace-nowrap", TONE[dir], className)}>
      {signPrefix(dir)}
      {formatPct(value, digits)}
    </span>
  );
}
