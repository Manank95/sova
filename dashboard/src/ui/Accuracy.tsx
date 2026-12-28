import { cx } from "./cx";
import { Tooltip } from "./Tooltip";

/** What always saying 50% scores: the zero of the accuracy scale. */
export const COIN_FLIP = 0.25;

/** Brier as a share of the way from a coin flip (0) to perfect (100). Below 0 is worse. */
export const accuracyOf = (brier: number, reference = COIN_FLIP): number => (1 - brier / reference) * 100;

/** From here up a forecaster is called better than guessing. */
export const BETTER = 10;

export function accuracyWords(accuracy: number): string {
  if (accuracy >= 40) return "much better than guessing";
  if (accuracy >= BETTER) return "better than guessing";
  if (accuracy > -5) return "about the same as guessing";
  return "worse than guessing";
}

/** Points on the scale, never "%": beside "74% came true" it was read as a second hit rate. */
const points = (value: number) => {
  const whole = Math.round(value);
  return `${whole > 0 ? "+" : whole < 0 ? "\u2212" : ""}${Math.abs(whole)}`;
};

interface AccuracyProps {
  brier: number | null | undefined;
  reference?: number;
  /** Simple rules to compare with, as ticks on the same bar. */
  baselines?: readonly { label: string; brier: number }[];
  /** Who it is about, for the accessible name. */
  subject: string;
  /** Leave the words out where space is short: the bar and the figure remain. */
  compact?: boolean;
}

/**
 * How good a forecaster's probabilities were, readable without knowing the Brier score: the
 * middle line is a coin flip, a bar to the right is better, to the left worse. The Brier
 * score itself is in the tooltip and in the accessible name.
 */
export function Accuracy({ brier, reference = COIN_FLIP, baselines = [], subject, compact = false }: AccuracyProps) {
  if (typeof brier !== "number") return <span className="text-data text-muted">not scored yet</span>;
  const value = accuracyOf(brier, reference);
  const at = (score: number) => 50 + Math.max(-50, Math.min(50, score / 2));
  const words = accuracyWords(value);
  const exact = [`Brier score ${brier.toFixed(3)} (lower is better; always saying 50% scores ${reference.toFixed(2)})`, ...baselines.map((rule) => `${rule.label}: ${rule.brier.toFixed(3)}, or ${points(accuracyOf(rule.brier, reference))} here`)];
  return (
    <Tooltip content={exact.map((line) => <span key={line} className="block">{line}</span>)}>
      <span tabIndex={0} role="img" aria-label={`${subject}: ${points(value)} against a coin flip, ${words}. ${exact.join(". ")}`} className="block w-full max-w-52 min-w-28">
        <span className="flex items-baseline justify-between gap-2">
          <span className="font-data font-semibold">{points(value)}</span>
          {!compact && <span className="truncate text-meta text-muted">{words}</span>}
        </span>
        <span className="relative mt-1 block h-1.5 bg-line">
          <span className={cx("absolute inset-y-0", value < 0 ? "bg-loss" : "bg-accent")} style={value < 0 ? { right: "50%", width: `${50 - at(value)}%` } : { left: "50%", width: `${at(value) - 50}%` }} />
          <span className="absolute -inset-y-0.5 left-1/2 w-px bg-muted" />
          {baselines.map((rule) => (
            <span key={rule.label} data-role="baseline" className="absolute -inset-y-1 w-0.5 bg-text" style={{ left: `${at(accuracyOf(rule.brier, reference))}%` }} />
          ))}
        </span>
      </span>
    </Tooltip>
  );
}
