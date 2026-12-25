import type { ReactNode } from "react";
import { cx } from "./cx";

export type Tone = "neutral" | "signal" | "gain" | "loss" | "info" | "fault";

const FILL: Record<Tone, string> = {
  neutral: "fill-muted",
  signal: "fill-signal",
  gain: "fill-gain",
  loss: "fill-loss",
  info: "fill-info",
  fault: "fill-fault",
};
const STROKE: Record<Tone, string> = {
  neutral: "stroke-muted",
  signal: "stroke-signal",
  gain: "stroke-gain",
  loss: "stroke-loss",
  info: "stroke-info",
  fault: "stroke-fault",
};

export type DotShape = "on" | "idle" | "partial" | "alert";

interface StatusDotProps {
  tone: Tone;
  /** The shape repeats what the colour says: filled = on, ring = idle, half = partial, square = alert. */
  shape?: DotShape;
  /** Read by screen readers and shown on hover. */
  label: string;
  pulse?: boolean;
}

export function StatusDot({ tone, shape = "on", label, pulse = false }: StatusDotProps) {
  return (
    <span className="inline-flex shrink-0 items-center" title={label}>
      <svg
        width="10"
        height="10"
        viewBox="0 0 10 10"
        aria-hidden="true"
        className={cx(pulse && "animate-heartbeat")}
      >
        {shape === "on" && <circle cx="5" cy="5" r="4" className={FILL[tone]} />}
        {shape === "idle" && (
          <circle cx="5" cy="5" r="3.25" fill="none" strokeWidth="1.5" className={STROKE[tone]} />
        )}
        {shape === "partial" && (
          <>
            <circle cx="5" cy="5" r="3.25" fill="none" strokeWidth="1.5" className={STROKE[tone]} />
            <path d="M5 1a4 4 0 0 0 0 8z" className={FILL[tone]} />
          </>
        )}
        {shape === "alert" && <rect x="1.5" y="1.5" width="7" height="7" className={FILL[tone]} />}
      </svg>
      <span className="sr-only">{label}</span>
    </span>
  );
}

interface BadgeProps {
  /** `signal` is a filled amber badge and means "look here"; use it for nothing else. */
  tone?: Tone;
  children: ReactNode;
  title?: string;
}

const TAG = "inline-flex h-[1.375rem] shrink-0 items-center gap-1.5 rounded-cell px-tag text-meta leading-none whitespace-nowrap";

/** A short label, its text centred on the box. The text stays in the text colour; the tone is
 * carried by a mark beside it. */
export function Badge({ tone = "neutral", children, title }: BadgeProps) {
  if (tone === "signal") {
    return (
      <span title={title} className={cx(TAG, "bg-signal font-semibold text-signal-ink")}>
        {children}
      </span>
    );
  }
  return (
    <span title={title} className={cx(TAG, "border border-line bg-raised text-text")}>
      {tone !== "neutral" && (
        <svg width="6" height="6" viewBox="0 0 6 6" aria-hidden="true" className="shrink-0">
          <circle cx="3" cy="3" r="3" className={FILL[tone]} />
        </svg>
      )}
      {children}
    </span>
  );
}

/** A count beside a label (tabs, the rail): centred digits, wide enough for one to stay square. */
export function Count({ value, signal = false, label }: { value: number; signal?: boolean; label?: string }) {
  return (
    <span aria-label={label} className={cx("inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-cell px-1 text-meta leading-none font-semibold", signal ? "bg-signal text-signal-ink" : "bg-raised text-muted")}>
      {value}
    </span>
  );
}
