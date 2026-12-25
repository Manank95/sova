import type { ReactNode } from "react";
import { cx } from "./cx";

/** The categorical hues, in their fixed order. A seventh series is "other", in grey. */
const CAT = ["var(--sv-cat-1)", "var(--sv-cat-2)", "var(--sv-cat-3)", "var(--sv-cat-4)", "var(--sv-cat-5)", "var(--sv-cat-6)"];
export const catColour = (index: number): string => CAT[index] ?? "var(--sv-muted)";

export interface BarItem {
  key: string;
  label: ReactNode;
  /** The length. */
  value: number;
  /** The figure written at the end of the row. */
  figure: ReactNode;
  /** A limit, as a tick on the same scale. */
  limit?: number | null;
  /** Past its limit: takes the fault colour (say so in words as well). */
  over?: boolean;
  note?: ReactNode;
}

interface BarListProps {
  label: string;
  items: readonly BarItem[];
  /** The value of a full bar; the largest value or limit by default. */
  max?: number;
  /** Values either side of zero grow left and right from the middle, in loss and gain. */
  diverging?: boolean;
}

/** A ranked list with a bar per row: name and figure on one line, the bar beneath them. */
export function BarList({ label, items, max, diverging = false }: BarListProps) {
  const top = max ?? Math.max(1e-9, ...items.flatMap((item) => [Math.abs(item.value), item.limit ?? 0]));
  const share = (value: number) => Math.min(100, (Math.abs(value) / top) * 100);
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col gap-3.5 p-0">
      {items.map((item) => (
        <li key={item.key} className="min-w-0">
          <div className="flex items-baseline justify-between gap-3 text-data">
            <span className="min-w-0 truncate">{item.label}</span>
            <span className="shrink-0 font-data">{item.figure}</span>
          </div>
          <div aria-hidden="true" className="relative mt-1.5 h-1.5 bg-line">
            {diverging ? (
              <>
                <span className={cx("absolute inset-y-0 transition-[width] duration-300 ease-out", item.value < 0 ? "right-1/2 bg-loss" : "left-1/2 bg-gain")} style={{ width: `${share(item.value) / 2}%` }} />
                <span className="absolute -inset-y-0.5 left-1/2 w-px bg-muted" />
              </>
            ) : (
              <span className={cx("absolute inset-y-0 left-0 transition-[width] duration-300 ease-out", item.over ? "bg-fault" : "bg-accent")} style={{ width: `${share(item.value)}%` }} />
            )}
            {typeof item.limit === "number" && <span className="absolute -inset-y-1 w-0.5 bg-text" style={{ left: `calc(${share(item.limit)}% - 2px)` }} />}
          </div>
          {item.note && <div className="mt-1 text-data text-muted">{item.note}</div>}
        </li>
      ))}
    </ul>
  );
}

export interface Part {
  key: string;
  label: string;
  value: number;
  figure: ReactNode;
  /** A token colour; the categorical order by default. */
  colour?: string;
}

/** A whole split into parts: one bar and its key. */
export function StackedBar({ label, parts, total, legend = true }: { label: string; parts: readonly Part[]; total?: number; legend?: boolean }) {
  const whole = total ?? parts.reduce((sum, part) => sum + part.value, 0);
  return (
    <div>
      <div role="img" aria-label={label} className="flex h-3 w-full gap-px bg-raised">
        {parts.map((part, index) => part.value > 0 && <span key={part.key} className="h-full min-w-0.5" style={{ width: `${(part.value / (whole || 1)) * 100}%`, background: part.colour ?? catColour(index) }} />)}
      </div>
      {legend && <Legend parts={parts} />}
    </div>
  );
}

export function Legend({ parts, column = false }: { parts: readonly Part[]; column?: boolean }) {
  return (
    <ul className={cx("m-0 flex list-none p-0 text-data", column ? "flex-col gap-2" : "mt-3 flex-wrap gap-x-5 gap-y-1.5")}>
      {parts.map((part, index) => (
        <li key={part.key} className={cx("flex items-center gap-2", column && "w-full")}>
          <span aria-hidden="true" className="size-2 shrink-0" style={{ background: part.colour ?? catColour(index) }} />
          <span className="min-w-0 truncate text-muted">{part.label}</span>
          <span className={cx("font-data", column && "ml-auto")}>{part.figure}</span>
        </li>
      ))}
    </ul>
  );
}

/** A whole split into a few parts, with its total in the middle. For up to six parts. */
export function Donut({ label, parts, total, size = 148, children }: { label: string; parts: readonly Part[]; total?: number; size?: number; children?: ReactNode }) {
  const whole = (total ?? parts.reduce((sum, part) => sum + part.value, 0)) || 1;
  const width = 14;
  const r = (size - width) / 2;
  const round = 2 * Math.PI * r;
  let from = 0;
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={width} className="stroke-raised" />
        {parts.map((part, index) => {
          const length = (part.value / whole) * round;
          const at = from;
          from += length;
          return length > 0 ? <circle key={part.key} cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={width} strokeDasharray={`${Math.max(1, length - 2)} ${round}`} strokeDashoffset={-at} style={{ stroke: part.colour ?? catColour(index) }} /> : null;
        })}
      </svg>
      {children && <div className="absolute inset-0 flex flex-col items-center justify-center text-center">{children}</div>}
    </div>
  );
}
