import type { ManualQuote, ManualWaiting } from "../../api/types";
import { formatAmount, formatDayClock, formatPrice } from "../../lib/format";

const units = new Intl.NumberFormat(undefined, { maximumFractionDigits: 8 });

/** Shares or coins, to the last place the account keeps: what is shown can be typed back. */
export function formatUnits(value: string | number): string {
  const number = Number(value);
  return Number.isFinite(number) ? units.format(number) : String(value);
}

/** "10 AAPL". */
export const lotWords = (quantity: string, symbol: string) => `${formatUnits(quantity)} ${symbol}`;

/** What a waiting order waits for. */
export function waitWords(row: Pick<ManualWaiting, "side" | "order_type" | "at" | "currency" | "market_open" | "opens_at">): string {
  if (row.order_type === "market" || !row.at?.amount) {
    if (row.market_open) return "at the next check, within a minute";
    return row.opens_at ? `when the market opens, ${formatDayClock(row.opens_at)}` : "when the market opens";
  }
  const price = formatPrice(Number(row.at.amount), row.currency);
  const falls = (row.order_type === "limit") === (row.side === "buy");
  return `if the price ${falls ? "falls" : "rises"} to ${price}`;
}

export type Side = "buy" | "sell";
export type Kind = "market" | "limit" | "stop";
export type Unit = "shares" | "money";

export interface Entry {
  side: Side;
  kind: Kind;
  unit: Unit;
  /** What was typed: shares, or money in the account's currency. */
  size: string;
  /** The limit or stop price as typed. */
  level: string;
}

export interface Reading {
  /** Null while the entry is incomplete. */
  order: { quantity: number; fee: number; total: number } | null;
  /** Why it cannot be sent as it stands. */
  problem: string | null;
  /** What will happen to it, when it is not simply traded now. */
  note: string | null;
}

const positive = (text: string): number | null => {
  const number = Number(text);
  return text.trim() !== "" && Number.isFinite(number) && number > 0 ? number : null;
};

/**
 * What an order would come to, and what stands in its way, before it is sent. The server
 * decides the real figures when it trades; this follows its rules (`execution/manual.py`) so the
 * screen does not promise something else: an order whose price is already there trades at the
 * live price, the others are sized at their own.
 */
export function read(quote: ManualQuote, entry: Entry): Reading {
  const none: Reading = { order: null, problem: null, note: null };
  const { side, kind, unit } = entry;
  const live = Number(quote.price.amount);
  const level = kind === "market" ? null : positive(entry.level);
  const falling = (kind === "limit") === (side === "buy"); // trades at or below its level
  const reached = level !== null && (falling ? live <= level : live >= level);
  if (kind === "stop" && reached) return { ...none, problem: `The price is already ${side === "sell" ? "at or below" : "at or above"} that. ${side === "sell" ? "Sell" : "Buy"} at the live price instead.` };
  if (kind === "market" && quote.stale) return { ...none, problem: `${quote.stale}. An order at your own price can wait for the next trade.` };
  const now = quote.market_open && !quote.stale && (kind === "market" || reached);
  const size = positive(entry.size);
  const price = now || kind === "market" ? live : level;
  const rate = quote.rate;
  const base = quote.free_cash.currency;
  const note = now
    ? kind === "limit"
      ? "The price is already there, so this trades now at the live price."
      : null
    : quote.market_open
      ? "This order waits for its price."
      : `The market is closed, so this order waits${quote.opens_at ? ` until at least ${formatDayClock(quote.opens_at)}` : ""}.`;
  if (size === null || price === null || !rate) return { ...none, note };

  const feeOf = (value: number) => (value > 0 ? quote.fee_fixed + (value * quote.fee_bps) / 10_000 : 0);
  const step = Number(quote.step);
  const sellable = Number(quote.sellable);
  let quantity = size;
  if (unit === "money") {
    const money = size / rate;
    // The nudge keeps 3 shares at exactly their price from reading as 2.9999.
    quantity = Math.max(0, Math.floor((side === "buy" ? (money - feeOf(money)) / price : money / price) / step + 1e-9) * step);
    if (quantity <= 0) return { ...none, note, problem: `That is less than the smallest order, about ${formatAmount((step * price + feeOf(step * price)) * rate, base, 2)}.` };
  }
  const value = quantity * price;
  const fee = feeOf(value);
  const order = { quantity, fee, total: (side === "buy" ? value + fee : value - fee) * rate };
  const steps = quantity / step;
  if (Math.abs(steps - Math.round(steps)) > 1e-6 * Math.max(1, steps / 1e6) && !(side === "sell" && entry.size.trim() === quote.sellable)) {
    return { order, note, problem: step === 1 ? "India trades whole shares only." : `${quote.symbol} trades in steps of ${formatUnits(step)}.` };
  }
  const free = Number(quote.free_cash.amount ?? Infinity);
  if (side === "buy" && order.total > free + 0.005) return { order, note, problem: `That is more than the ${formatAmount(free, base, 2)} you have free.` };
  if (side === "sell" && quantity > sellable * (1 + 1e-12)) return { order, note, problem: `You have ${formatUnits(quote.sellable)} to sell.` };
  return { order, note, problem: null };
}
