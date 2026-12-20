import type { Money } from "../api/types";
import { direction, formatAmount, signPrefix, type Direction } from "../lib/format";
import { cx } from "./cx";

const TONE: Record<Direction, string> = { up: "text-gain", down: "text-loss", flat: "text-muted" };

interface MoneyTextProps {
  value: Money;
  /** A change (P&L): shows ▲ + or ▼ − and tints it. An unsigned value is a level (equity). */
  signed?: boolean;
  digits?: number;
  className?: string;
}

/**
 * An amount in its own currency. A null amount means this viewer may not see amounts: it
 * renders a "hidden" mark, never a zero. Direction is always an arrow and a sign as well as a
 * colour.
 */
export function MoneyText({ value, signed = false, digits, className }: MoneyTextProps) {
  if (value.amount === null) {
    return (
      <span className={cx("text-muted", className)} title="Amounts are hidden for this viewer">
        <span aria-hidden="true">•••</span>
        <span className="sr-only">amount hidden</span>
      </span>
    );
  }
  const amount = Number(value.amount);
  if (!Number.isFinite(amount)) {
    return <span className={cx("text-muted", className)}>—</span>;
  }
  const text = formatAmount(amount, value.currency, digits);
  if (!signed) {
    return <span className={className}>{amount < 0 ? `\u2212${text}` : text}</span>;
  }
  const dir = direction(amount);
  return (
    <span className={cx("whitespace-nowrap", TONE[dir], className)}>
      {signPrefix(dir)}
      {text}
    </span>
  );
}
