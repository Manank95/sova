import { useQuery } from "@tanstack/react-query";
import { callFacetsQuery, type LedgerFilters } from "../../api/intel";
import { useMe } from "../../shell/MeContext";
import { Button, SelectField } from "../../ui";
import { DebouncedField } from "../shared/DebouncedField";
import { facetOptions } from "../shared/facets";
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
  const active = Object.values(filters).some(Boolean);
  return (
    <div className="grid grid-cols-2 items-end gap-2 border-b border-line p-pad sm:flex sm:flex-wrap">
      <SelectField label="Status" value={filters.status ?? ""} onChange={set("status")} options={facetOptions(facets?.statuses, filters.status)} />
      <SelectField label="Direction" value={filters.direction ?? ""} onChange={set("direction")} options={facetOptions(facets?.directions, filters.direction)} />
      <div className="min-w-0 sm:max-w-64">
        <SelectField label="Agent" value={filters.agent ?? ""} onChange={set("agent")} options={facetOptions(facets?.agents, filters.agent)} />
      </div>
      <div className="min-w-0 sm:max-w-56">
        <SelectField label="Strategy" value={filters.strategy ?? ""} onChange={set("strategy")} options={facetOptions(facets?.strategies, filters.strategy)} />
      </div>
      <DebouncedField label="Symbol" value={filters.symbol ?? ""} onCommit={set("symbol")} placeholder="SPY" className="sm:w-28" />
      {me.sections.includes("themes") && (
        <div className="col-span-2 min-w-0 sm:w-64">
          <ThemePicker value={filters.theme} onChange={(theme) => onChange({ theme })} />
        </div>
      )}
      {active && (
        <Button variant="ghost" onClick={onClear}>
          Clear filters
        </Button>
      )}
    </div>
  );
}
