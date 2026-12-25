import type { Facet } from "../../api/types";

export interface Option {
  value: string;
  label: string;
}

/**
 * Select options from a facet list: "Any", then each value with how many rows carry it. A
 * value the address names but the list lacks (an old link, a list still loading) stays
 * selectable, so the control always shows what the request sends. A control without a visible
 * label says what "any" means in the option itself: "All markets".
 */
export function facetOptions(facets: readonly Facet[] | undefined, current: string | undefined, any = "Any"): Option[] {
  const options: Option[] = [{ value: "", label: any }, ...(facets ?? []).map((facet) => ({ value: facet.key, label: `${facet.label} (${facet.n})` }))];
  if (current && !options.some((option) => option.value === current)) options.push({ value: current, label: current });
  return options;
}
