import type { BaselineStat, Me, ScoreboardBy, ScoreboardRow } from "../../api/types";

const signed = (value: number, digits = 3) => `${value > 0 ? "+" : value < 0 ? "\u2212" : ""}${Math.abs(value).toFixed(digits)}`;

export type Verdict = "ahead" | "behind" | null;

/** Which side of zero the whole 90% interval lies on. The API gives no verdict, and an
 * interval that spans zero gets none here either. */
export function verdictOf(baseline: BaselineStat): Verdict {
  const range = baseline.comparison === "paired" ? baseline.paired?.ci90 : null;
  if (!range || range.length !== 2) return null;
  return range[1]! < 0 ? "ahead" : range[0]! > 0 ? "behind" : null;
}

/** The row against one simple rule in a few words. No winner is named that the calls so far do
 * not show; the figures are in the tooltip and the opened row. */
export function againstText(baseline: BaselineStat): string {
  if (baseline.comparison === "too_few") return `only ${baseline.paired?.n ?? 0} shared calls so far`;
  if (baseline.comparison !== "paired" || typeof baseline.paired?.mean_diff !== "number") return "scored on other calls";
  const verdict = verdictOf(baseline);
  return verdict ? `clearly ${verdict === "ahead" ? "better" : "worse"}` : "too close to call";
}

/**
 * The same comparison in the ledger's own figures, for the detail. Paired: the mean Brier
 * difference on the calls both scored, its 90% interval, and what the interval allows saying.
 * Too few pairs: that, with the count and no interval. Unpaired: just that, because two means
 * over different calls are not a comparison.
 */
export function pairedText(baseline: BaselineStat): string {
  const paired = baseline.paired;
  // Fewer than ten shared calls: an interval over them would say nothing, so none is shown.
  if (baseline.comparison === "too_few") return `too few paired calls (${paired?.n ?? 0}) to compare`;
  if (baseline.comparison !== "paired" || !paired || paired.mean_diff === null) return "unpaired";
  const interval = paired.ci90 && paired.ci90.length === 2 ? ` (90% interval ${signed(paired.ci90[0]!)} to ${signed(paired.ci90[1]!)})` : "";
  const verdict = verdictOf(baseline);
  return `difference ${signed(paired.mean_diff)}${interval} over ${paired.n} shared calls${verdict ? `, ${verdict === "ahead" ? "better" : "worse"} than the rule` : ""}`;
}

/** The API's evidence line without the project's own ledger number ("ledger B52"). */
export const evidenceText = (text: string): string => text.replace(/\s*\(ledger [A-Z]\d+\)/, "").replace(/\(ledger [A-Z]\d+; /, "(");

/** The API's own note that followed-call P&L is withheld from this viewer under a plan delay. */
export function followedWithheld(notes: readonly string[] | undefined): boolean {
  return (notes ?? []).some(isWithheldNote);
}

export const isWithheldNote = (note: string): boolean => /followed calls/i.test(note) && /delay/i.test(note);

/** Why a row shows no result for followed calls. */
export function notFollowedText(me: Me, by: ScoreboardBy, row: ScoreboardRow, withheld: boolean): string {
  if (!me.sections.includes("positions")) return "needs the positions section";
  // The API withholds the figure for every row and does not say which agents are followed,
  // so this cannot be narrowed to the followed ones.
  if (withheld && by === "agent" && !row.is_baseline) return "withheld under your plan's delay, if it is followed";
  if (by !== "agent") return "shown by agent only";
  return row.is_baseline ? "a rule is not traded" : "not followed";
}
