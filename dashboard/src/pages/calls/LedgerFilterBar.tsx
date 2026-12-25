import { useQuery } from "@tanstack/react-query";
import { callFacetsQuery, type LedgerFilters } from "../../api/intel";
import { useMe } from "../../shell/MeContext";
import { SelectField } from "../../ui";
import { DebouncedField } from "../shared/DebouncedField";
import { facetOptions } from "../shared/facets";
import { FilterBar } from "../shared/FilterBar";
import { ThemePicker } from "../shared/ThemePicker";

interface LedgerFilterBarProps {
  filters: LedgerFilters;
  onChange: (patch: Partial<LedgerFilters>) => void;
  onClear: () => void;
}

/** The ledger's filters. Each writes to the address, so a filtered ledger is a link. */
export function LedgerFilterBar({ filters, onChange, onClear }: LedgerFilterBarProps) {
  const me = useMe();
  const set = (name: keyof LedgerFilters) => (value: string) => onChange({ [name]: value || undefined });
  const facets = useQuery(callFacetsQuery).data;
  return (
    <FilterBar
      active={Object.values(filters).some(Boolean)}
      onClear={onClear}
      moreActive={[filters.agent, filters.strategy, filters.theme].filter(Boolean).length}
      more={
        <>
          <SelectField label="Made by" value={filters.agent ?? ""} onChange={set("agent")} options={facetOptions(facets?.agents, filters.agent)} />
          <SelectField label="Strategy" value={filters.strategy ?? ""} onChange={set("strategy")} options={facetOptions(facets?.strategies, filters.strategy)} />
          {me.sections.includes("themes") && <ThemePicker value={filters.theme} onChange={(theme) => onChange({ theme })} />}
        </>
      }
    >
      <DebouncedField label="Symbol" hideLabel type="search" value={filters.symbol ?? ""} onCommit={set("symbol")} placeholder="Symbol, such as SPY" className="w-full sm:w-52" />
      <SelectField label="Status" hideLabel value={filters.status ?? ""} onChange={set("status")} options={facetOptions(facets?.statuses, filters.status, "Any status")} className="min-w-34 flex-1 sm:w-40 sm:flex-none" />
      <SelectField label="Direction" hideLabel value={filters.direction ?? ""} onChange={set("direction")} options={facetOptions(facets?.directions, filters.direction, "Any direction")} className="min-w-34 flex-1 sm:w-40 sm:flex-none" />
    </FilterBar>
  );
}
