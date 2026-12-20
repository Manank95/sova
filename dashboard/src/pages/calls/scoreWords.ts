import type { BaselineStat, Me, ScoreboardBy, ScoreboardRow } from "../../api/types";

const signed = (value: number, digits = 3) => `${value > 0 ? "+" : value < 0 ? "\u2212" : ""}${Math.abs(value).toFixed(digits)}`;

/**
 * The row against one baseline, in words. Paired: the mean Brier difference on the calls both
 * scored, its 90% interval, and what the interval allows saying. Too few pairs: that, with
 * the count and no interval. Unpaired: just that word, because two means over different calls
 * are not a comparison.
 */
export function pairedText(baseline: BaselineStat): string {
  const paired = baseline.paired;
  // Fewer than ten shared calls: an interval over them would say nothing, so none is shown.
  if (baseline.comparison === "too_few") return `too few paired calls (${paired?.n ?? 0}) to compare`;
  if (baseline.comparison !== "paired" || !paired || paired.mean_diff === null) return "unpaired";
  const interval = paired.ci90 && paired.ci90.length === 2 ? ` (90% interval ${signed(paired.ci90[0]!)} to ${signed(paired.ci90[1]!)})` : "";
  // The API gives no verdict. One is stated only when the whole interval is on one side of
  // zero; otherwise the difference and its interval stand without a word of judgement.
  const verdict = !paired.ci90 || paired.ci90.length !== 2 ? "" : paired.ci90[1]! < 0 ? ", better than the baseline" : paired.ci90[0]! > 0 ? ", worse than the baseline" : "";
  return `difference ${signed(paired.mean_diff)}${interval} over ${paired.n} shared calls${verdict}`;
}

/** Why a row shows no followed-call P&L. */
/** The API's own note that followed-call P&L is withheld from this viewer under a plan delay. */
export function followedWithheld(notes: readonly string[] | undefined): boolean {
  return (notes ?? []).some((note) => /followed calls/i.test(note) && /delay/i.test(note));
}

export function notFollowedText(me: Me, by: ScoreboardBy, row: ScoreboardRow, withheld: boolean): string {
  if (!me.sections.includes("positions")) return "needs the positions section";
  // The API withholds the figure for every row and does not say which agents are followed,
  // so this cannot be narrowed to the followed ones.
  if (withheld && by === "agent" && !row.is_baseline) return "withheld under your plan's delay, if it is followed";
  if (by === "strategy") return "shown by agent only";
  return row.is_baseline ? "baselines are not traded" : "not followed";
}
