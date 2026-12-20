import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { eventFacetsQuery } from "../../api/intel";
import { NEWS_RANGES, type NewsSearch } from "../../router";
import { useMe } from "../../shell/MeContext";
import { Button, RangeField, Segmented, SelectField } from "../../ui";
import { DebouncedField } from "../shared/DebouncedField";
import { facetOptions } from "../shared/facets";
import { ThemePicker } from "../shared/ThemePicker";

const TRIAGE_OPTIONS = [
  { value: "triaged", label: "Triaged" },
  { value: "waiting", label: "Waiting for triage" },
  { value: "all", label: "Both" },
] as const;
const RANGE_OPTIONS = [
  { value: "any", label: "Any time" },
  { value: "24h", label: "24 hours" },
  { value: "3d", label: "3 days" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
] as const;

/** The slider writes to the address when it has rested, not on every step of a drag. */
function ImportanceSlider({ value, onCommit }: { value: number; onCommit: (value: number) => void }) {
  const [draft, setDraft] = useState(value);
  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    setSeen(value);
    setDraft(value);
  }
  const commit = useRef(onCommit);
  commit.current = onCommit;
  useEffect(() => {
    if (draft === value) return;
    const timer = setTimeout(() => commit.current(draft), 300);
    return () => clearTimeout(timer);
  }, [draft, value]);
  return <RangeField label="Importance" value={draft} onChange={setDraft} min={0} max={1} step={0.05} format={(at) => (at === 0 ? "any" : `${at.toFixed(2)} and up`)} />;
}

interface FiltersProps {
  search: NewsSearch;
  onChange: (patch: Partial<NewsSearch>) => void;
}

/** The stream's filters; every one of them lives in the address. */
export function Filters({ search, onChange }: FiltersProps) {
  const me = useMe();
  const facets = useQuery(eventFacetsQuery).data;
  const set = (name: "symbol" | "country" | "source" | "type" | "q") => (value: string) => onChange({ [name]: value || undefined });
  const active = Boolean(search.min || search.range || search.theme || search.symbol || search.country || search.source || search.type || search.q || search.triage);
  return (
    <div className="flex flex-col gap-2 border-b border-line p-pad">
      <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
        <Segmented label="Triage" value={search.triage ?? "triaged"} onChange={(value) => onChange({ triage: value === "triaged" ? undefined : value })} options={TRIAGE_OPTIONS} />
        <Segmented label="Found in the last" value={search.range ?? "any"} onChange={(value) => onChange({ range: value === "any" ? undefined : value })} options={RANGE_OPTIONS} />
        <DebouncedField label="Search headlines and summaries" type="search" value={search.q ?? ""} onCommit={set("q")} className="w-full sm:w-72" />
      </div>
      <div className="grid grid-cols-2 items-end gap-2 sm:flex sm:flex-wrap sm:gap-x-4">
        <div className="col-span-2 sm:w-52">
          <ImportanceSlider value={search.min ?? 0} onCommit={(min) => onChange({ min: min > 0 ? min : undefined })} />
        </div>
        {me.sections.includes("themes") && (
          <div className="col-span-2 min-w-0 sm:w-64">
            <ThemePicker value={search.theme} onChange={(theme) => onChange({ theme })} />
          </div>
        )}
        <DebouncedField label="Symbol" value={search.symbol ?? ""} onCommit={set("symbol")} placeholder="SPY" className="sm:w-28" />
        <div className="min-w-0 sm:max-w-36">
          <SelectField label="Country" value={search.country ?? ""} onChange={set("country")} options={facetOptions(facets?.countries, search.country)} />
        </div>
        <div className="min-w-0 sm:max-w-56">
          <SelectField label="Source" value={search.source ?? ""} onChange={set("source")} options={facetOptions(facets?.sources, search.source)} />
        </div>
        <div className="min-w-0 sm:max-w-48">
          <SelectField label="Type" value={search.type ?? ""} onChange={set("type")} options={facetOptions(facets?.types, search.type)} />
        </div>
        {active && (
          <Button variant="ghost" onClick={() => onChange({ min: undefined, range: undefined, theme: undefined, symbol: undefined, country: undefined, source: undefined, type: undefined, q: undefined, triage: undefined })}>
            Clear filters
          </Button>
        )}
      </div>
      {/* The line keeps its height before the counts arrive, so the list below does not jump. */}
      <p className="m-0 min-h-[1.3em] text-data text-muted">{facets ? `Counts beside Country, Source and Type are events of the last ${facets.window_days} days.` : ""}</p>
    </div>
  );
}

const HOURS: Record<(typeof NEWS_RANGES)[number], number> = { "24h": 24, "3d": 72, "7d": 168, "30d": 720 };

/** The start of the range, on the hour: the same link gives the same request for an hour. */
export function sinceOf(range: NewsSearch["range"], now = Date.now()): string | undefined {
  if (!range) return undefined;
  const hour = 3_600_000;
  return new Date(Math.floor(now / hour) * hour - HOURS[range] * hour).toISOString();
}
