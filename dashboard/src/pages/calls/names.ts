import { useQuery } from "@tanstack/react-query";
import { callFacetsQuery } from "../../api/intel";
import type { CallFacets, ScoreboardBy, ScoreboardRow } from "../../api/types";

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** "Null: always up" is the ledger's label for a rule with no intelligence in it: "Always up". */
export const ruleName = (label: string): string => capital(label.replace(/^null:\s*/i, ""));

/** A strategy's label carries its whole recipe ("Daily picks (advisory): stored ..."): the
 * name is what comes before it. */
const strategyName = (label: string): string => label.split(/: | \(/)[0]!;

/** The name of a forecaster as people say it; its key when the lists do not know it. */
export function nameOf(facets: CallFacets | undefined, by: ScoreboardBy, key: string): string {
  if (by === "skill_version") return key;
  const label = facets?.[by === "agent" ? "agents" : "strategies"].find((facet) => facet.key === key)?.label;
  if (!label) return key;
  return by === "agent" ? label.replace(` (${key})`, "") : strategyName(label);
}

/** Names for the rows of one scoreboard. A simple rule is named after what it does. */
export function useRowNames(by: ScoreboardBy, rows: readonly ScoreboardRow[]): (row: ScoreboardRow) => string {
  const facets = useQuery(callFacetsQuery).data;
  const rules = new Map(rows.flatMap((row) => (row.baselines ?? []).map((rule) => [rule.key, ruleName(rule.label)] as const)));
  return (row) => rules.get(row.key) ?? nameOf(facets, by, row.key);
}
