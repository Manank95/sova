export interface ChainStep {
  /** The day the step is about, "2026-12-21", when the analyst opened with one. */
  day: string | null;
  text: string;
}

const DATED = /^(\d{4}-\d{2}-\d{2})\s*(\([^)]{1,24}\))?\s*:\s*(\S[\s\S]*)$/;

/** The analyst's own headings for a step's age: the day already says it. */
const AGE = /^\((?:history|this week|last week|today|yesterday|new)\)$/i;

/** Splits "2026-12-21 (unconfirmed): the EU opens a probe" into its day and its text, which
 * keeps a remark that says more than its age. A step in any other form is left as written. */
export function readStep(step: string): ChainStep {
  const match = DATED.exec(step);
  return match ? { day: match[1]!, text: match[2] && !AGE.test(match[2]) ? `${match[3]!} ${match[2]}` : match[3]! } : { day: null, text: step };
}
