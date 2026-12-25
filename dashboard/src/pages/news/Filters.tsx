import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { eventFacetsQuery } from "../../api/intel";
import { NEWS_RANGES, type NewsSearch } from "../../router";
import { useMe } from "../../shell/MeContext";
import { RangeField, Segmented, SelectField } from "../../ui";
import { DebouncedField } from "../shared/DebouncedField";
import { facetOptions } from "../shared/facets";
import { FilterBar } from "../shared/FilterBar";
import { ThemePicker } from "../shared/ThemePicker";
import { IMPORTANT, outOf100 } from "./words";

const SCORED_OPTIONS = [
  { value: "triaged", label: "Scored" },
  { value: "waiting", label: "Not scored yet" },
  { value: "all", label: "Both" },
];
const RANGE_OPTIONS = [
  { value: "", label: "Any time" },
  { value: "24h", label: "Last 24 hours" },
  { value: "3d", label: "Last 3 days" },
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
];
const LEVEL_OPTIONS = [
  { value: "all", label: "All" },
  { value: "important", label: "Important only" },
];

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
  return <RangeField label="Least importance" value={draft} onChange={setDraft} min={0} max={1} step={0.05} format={(at) => (at === 0 ? "any" : `${outOf100(at)} and up`)} />;
}

interface FiltersProps {
  search: NewsSearch;
  onChange: (patch: Partial<NewsSearch>) => void;
  onClear: () => void;
}

/** The stream's filters; every one of them lives in the address. */
export function Filters({ search, onChange, onClear }: FiltersProps) {
  const me = useMe();
  const facets = useQuery(eventFacetsQuery).data;
  const set = (name: "symbol" | "country" | "source" | "type" | "q") => (value: string) => onChange({ [name]: value || undefined });
  // A level other than the two in view belongs to the slider, and is counted with it.
  const level = search.min === undefined ? "all" : search.min === IMPORTANT ? "important" : "";
  const behind = [level === "" && search.min, search.triage, search.theme, search.symbol, search.country, search.source, search.type].filter(Boolean).length;
  return (
    <FilterBar
      active={behind > 0 || Boolean(search.min || search.range || search.q)}
      onClear={onClear}
      moreActive={behind}
      more={
        <>
          <ImportanceSlider value={search.min ?? 0} onCommit={(min) => onChange({ min: min > 0 ? min : undefined })} />
          <DebouncedField label="Symbol" value={search.symbol ?? ""} onCommit={set("symbol")} placeholder="SPY" />
          {me.sections.includes("themes") && <ThemePicker value={search.theme} onChange={(theme) => onChange({ theme })} />}
          <SelectField label="Country" value={search.country ?? ""} onChange={set("country")} options={facetOptions(facets?.countries, search.country)} />
          <SelectField label="Source" value={search.source ?? ""} onChange={set("source")} options={facetOptions(facets?.sources, search.source)} />
          <SelectField label="Type" value={search.type ?? ""} onChange={set("type")} options={facetOptions(facets?.types, search.type)} />
          <SelectField label="Scoring" value={search.triage ?? "triaged"} onChange={(value) => onChange({ triage: value === "triaged" ? undefined : (value as NewsSearch["triage"]) })} options={SCORED_OPTIONS} />
          {facets && <p className="col-span-full m-0 text-data text-muted">Counts beside Country, Source and Type are events of the last {facets.window_days} days.</p>}
        </>
      }
    >
      <DebouncedField label="Search headlines and summaries" hideLabel type="search" placeholder="Search the news" value={search.q ?? ""} onCommit={set("q")} className="w-full sm:w-72" />
      <Segmented label="Importance" value={level} onChange={(value) => onChange({ min: value === "important" ? IMPORTANT : undefined })} options={LEVEL_OPTIONS} />
      <SelectField label="Found in" hideLabel value={search.range ?? ""} onChange={(value) => onChange({ range: (value || undefined) as NewsSearch["range"] })} options={RANGE_OPTIONS} className="min-w-34 flex-1 sm:w-40 sm:flex-none" />
    </FilterBar>
  );
}

const HOURS: Record<(typeof NEWS_RANGES)[number], number> = { "24h": 24, "3d": 72, "7d": 168, "30d": 720 };

/** The start of the range, on the hour: the same link gives the same request for an hour. */
export function sinceOf(range: NewsSearch["range"], now = Date.now()): string | undefined {
  if (!range) return undefined;
  const hour = 3_600_000;
  return new Date(Math.floor(now / hour) * hour - HOURS[range] * hour).toISOString();
}
