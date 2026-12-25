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

/**
 * The row against one simple rule in a few words, in points of the accuracy scale (a Brier
 * difference as a share of the coin flip's score; up is good). Without a clear winner the
 * range is stated and nothing is concluded from it.
 */
export function againstText(baseline: BaselineStat, reference: number): string {
  const paired = baseline.paired;
  if (baseline.comparison === "too_few") return `only ${paired?.n ?? 0} shared calls so far`;
  if (baseline.comparison !== "paired" || !paired || paired.mean_diff === null) return "scored on other calls";
  const points = (diff: number) => Math.round((-diff / reference) * 100);
  const place = (value: number) => `${Math.abs(value)} ${value < 0 ? "behind" : "ahead"}`;
  const verdict = verdictOf(baseline);
  if (verdict) return `${Math.abs(points(paired.mean_diff))} points ${verdict}`;
  if (!paired.ci90 || paired.ci90.length !== 2) return `${place(points(paired.mean_diff))} on average`;
  return `from ${place(points(paired.ci90[1]!))} to ${place(points(paired.ci90[0]!))}`;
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
