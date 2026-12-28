import { cx } from "./cx";
import { Tooltip } from "./Tooltip";

/** What always saying 50% scores: the zero of the accuracy scale. */
export const COIN_FLIP = 0.25;

/** Brier as a share of the way from a coin flip (0) to perfect (100). Below 0 is worse. */
export const accuracyOf = (brier: number, reference = COIN_FLIP): number => (1 - brier / reference) * 100;

/** From here up a forecaster is called better than guessing. */
export const BETTER = 10;

/** With fewer scored calls than this a good or a bad record is mostly luck. */
export const FEW = 20;

export function accuracyWords(accuracy: number): string {
  if (accuracy >= 40) return "much better than guessing";
  if (accuracy >= BETTER) return "better than guessing";
  if (accuracy > -5) return "about the same as guessing";
  return "worse than guessing";
}

/** "21 of 30": a share as a count, which needs no explaining. */
export const countOf = (share: number, of: number): string => `${Math.round(share * of)} of ${of}`;

interface AccuracyProps {
  brier: number | null | undefined;
  reference?: number;
  /** How many calls it rests on: under FEW no verdict is given. */
  scored?: number;
  /** Simple rules to compare with, as ticks on the same bar. */
  baselines?: readonly { label: string; brier: number }[];
  /** Who it is about, for the accessible name. */
  subject: string;
}

/**
 * How good a forecaster's stated chances were, in words and a bar: the middle line is a coin
 * toss, to the right is better, to the left worse. The Brier score is for those who know it, in
 * the tooltip and the accessible name.
 */
export function Accuracy({ brier, reference = COIN_FLIP, scored, baselines = [], subject }: AccuracyProps) {
  if (typeof brier !== "number") return <span className="text-data text-muted">not scored yet</span>;
  const value = accuracyOf(brier, reference);
  const at = (score: number) => 50 + Math.max(-50, Math.min(50, score / 2));
  const words = scored !== undefined && scored < FEW ? "too few calls to tell" : accuracyWords(value);
  const exact = [`Brier score ${brier.toFixed(3)} (lower is better; always saying 50% scores ${reference.toFixed(2)})`, ...baselines.map((rule) => `${rule.label}: ${rule.brier.toFixed(3)}`)];
  return (
    <Tooltip content={exact.map((line) => <span key={line} className="block">{line}</span>)}>
      <span tabIndex={0} role="img" aria-label={`${subject}: ${words}. ${exact.join(". ")}`} className="block w-full max-w-52 min-w-28">
        <span className="block first-letter:uppercase">{words}</span>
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
